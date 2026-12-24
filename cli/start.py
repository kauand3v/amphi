"""Start and stop the detached monitoring daemon."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

from daemon.config import AmphiConfig, load_config
from daemon.secure_fs import open_private_file
from daemon.state import (
    clear_metadata,
    clear_stop_request,
    ensure_private_dir,
    request_stop,
    running_metadata,
    same_process,
    stale_metadata,
)


class DaemonControlError(RuntimeError):
    """The daemon could not be started or stopped."""


def start_daemon(config_path: Path, *, timeout: float = 15.0) -> tuple[int, float]:
    """Start ``python -m daemon.run`` and wait until its PID metadata is visible."""
    config = load_config(config_path)
    existing = running_metadata(config.daemon.state_dir)
    if existing is not None:
        raise DaemonControlError(f"Amphi daemon is already running as PID {existing['pid']}")
    state_dir = config.daemon.state_dir
    ensure_private_dir(state_dir)
    if stale_metadata(state_dir) is not None:
        # Left by a daemon that crashed or was killed; its PID is not running.
        clear_metadata(state_dir)
    clear_stop_request(state_dir)
    error_log = state_dir / "daemon.err.log"
    _rotate_if_large(error_log, config.logging.max_bytes)
    command = [sys.executable, "-m", "daemon.run", "--config", str(config.source_path)]
    # ``-m`` puts the working directory first on the module search path. The caller's
    # may be writable by someone else, whose ``daemon`` or ``yaml.py`` would then run
    # with the caller's rights. The state directory was just checked to be private.
    cwd = str(state_dir)
    # Private (0600, no symlink following on POSIX) like every other state file.
    with os.fdopen(open_private_file(error_log, os.O_WRONLY | os.O_APPEND), "ab") as err:
        already_written = os.fstat(err.fileno()).st_size  # by earlier daemons
        if sys.platform == "win32":
            from daemon.platform.win_security import private_process_creation

            with private_process_creation():  # nobody else may open the daemon process
                process = subprocess.Popen(
                    command,
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    stdout=err,
                    stderr=err,
                    close_fds=True,
                    creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                )
        else:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=err,
                stderr=err,
                close_fds=True,
                start_new_session=True,
            )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        exit_code = process.poll()
        if exit_code is not None:
            detail = _tail(error_log, already_written)
            raise DaemonControlError(
                f"daemon exited during startup: {detail or _silent_exit(exit_code, error_log)}"
            )
        metadata = running_metadata(state_dir)
        if metadata is not None and _started_by(int(metadata["pid"]), process.pid):
            return int(metadata["pid"]), float(metadata["create_time"])
        time.sleep(0.1)
    process_still_alive = process.poll() is None
    if process_still_alive:
        request_stop(state_dir)
    raise DaemonControlError("timed out waiting for the daemon to publish its PID metadata")


def stop_daemon(config_path: Path, *, timeout: float = 15.0) -> str:
    """Ask a live daemon to exit. A recycled PID is not signalled."""
    config = load_config(config_path)
    metadata = running_metadata(config.daemon.state_dir)
    if metadata is None:
        return "stopped"
    pid = int(metadata["pid"])
    create_time = float(metadata["create_time"])
    if not same_process(pid, create_time):
        return "stopped"
    request_stop(config.daemon.state_dir)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not same_process(pid, create_time):
            return "stopped"
        time.sleep(0.1)
    if same_process(pid, create_time):
        raise DaemonControlError(f"stop requested, but PID {pid} is still the same process")
    return "stopped"


def describe_status(config: AmphiConfig) -> list[str]:
    running = running_metadata(config.daemon.state_dir)
    daemon_state = "running" if running else "stopped"
    if running is None and stale_metadata(config.daemon.state_dir) is not None:
        daemon_state = "stopped (stale PID metadata present; it is cleared on next start)"
    lines = [
        f"config: {config.source_path}",
        f"daemon: {daemon_state}",
    ]
    if running:
        lines.append(f"daemon_pid: {running['pid']}")
        lines.append(f"daemon_create_time: {running['create_time']}")
        lines.append(f"daemon_started_at: {running.get('started_at')}")
    monitor = config.monitor
    lines.extend(
        [
            f"interval_seconds: {monitor.interval_seconds:g}",
            f"cpu_percent_threshold: {_or_disabled(monitor.cpu_percent_threshold)}",
            f"memory_percent_threshold: {_or_disabled(monitor.memory_percent_threshold)}",
            "monitored_processes: "
            + (", ".join(monitor.monitored_processes) or "(all visible processes)"),
            f"exclude_processes: {', '.join(monitor.exclude_processes) or '(none)'}",
            f"alert_cooldown_seconds: {monitor.alert_cooldown_seconds:g}",
            f"state_dir: {config.daemon.state_dir}",
            f"log_file: {config.logging.file}",
            f"audit_file: {config.logging.audit_path}",
            f"log_level: {config.logging.level}",
        ]
    )
    return lines


def _or_disabled(value: float | None) -> str:
    return "disabled" if value is None else f"{value:g}"


def _started_by(daemon_pid: int, launched_pid: int) -> bool:
    """True if the daemon is the launched process or one of its descendants.

    On Windows, a virtual environment's ``python.exe`` is a launcher that runs
    the real interpreter as a child process, so the daemon PID can differ from
    the PID returned by ``Popen``.
    """
    if daemon_pid == launched_pid:
        return True
    try:
        return any(parent.pid == launched_pid for parent in psutil.Process(daemon_pid).parents())
    except psutil.Error:
        return False


def _rotate_if_large(path: Path, max_bytes: int) -> None:
    """Keep one previous daemon stderr log once the current one exceeds ``max_bytes``."""
    try:
        if path.stat().st_size > max_bytes:
            os.replace(path, path.with_name(path.name + ".1"))
    except FileNotFoundError:
        return


def _tail(path: Path, start: int) -> str:
    """The end of what was written to ``path`` after byte ``start``."""
    try:
        with path.open("rb") as handle:
            handle.seek(start)
            data = handle.read()
    except OSError as exc:
        return f"its error log could not be read: {exc}"
    return data.decode("utf-8", errors="replace")[-500:].strip()


def _silent_exit(exit_code: int, error_log: Path) -> str:
    # Windows reports crashes as NTSTATUS values, which are only recognizable in hex.
    code = f"{exit_code:#x}" if exit_code > 0xFFFF else str(exit_code)
    return f"exit code {code}, and it wrote nothing to {error_log}"
