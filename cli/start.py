"""Start and stop the detached monitoring daemon."""

from __future__ import annotations

import os
import signal
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psutil

from daemon.config import AmphiConfig, load_config
from daemon.platform.launch import LaunchedProcess, TerminationError
from daemon.secure_fs import open_private_file
from daemon.state import (
    clear_leftover_metadata,
    clear_stop_request,
    ensure_private_dir,
    request_stop,
    running_metadata,
    same_process,
    stale_metadata,
)

CLEANUP_TIMEOUT_SECONDS = 10.0


class DaemonControlError(RuntimeError):
    """The daemon could not be started or stopped."""


def start_daemon(config_path: Path, *, timeout: float = 15.0) -> tuple[int, float]:
    """Start ``python -m daemon.run`` and wait until its PID metadata is visible.

    If this raises, for whatever reason, the processes that it started have been ended.
    The one exception is a :class:`DaemonControlError` that says that they could not be,
    and names them.
    """
    config = load_config(config_path)
    existing = running_metadata(config.daemon.state_dir)
    if existing is not None:
        raise DaemonControlError(f"Amphi daemon is already running as PID {existing['pid']}")
    state_dir = config.daemon.state_dir
    ensure_private_dir(state_dir)
    clear_leftover_metadata(state_dir)  # of a daemon that crashed or was killed
    clear_stop_request(state_dir)
    error_log = state_dir / "daemon.err.log"
    _rotate_if_large(error_log, config.logging.max_bytes)
    command = [sys.executable, "-m", "daemon.run", "--config", str(config.source_path)]
    launched: LaunchedProcess | None = None
    with _signals_held_back() as received:
        try:
            # Private (0600, no symlink following on POSIX) like every other state file.
            with os.fdopen(open_private_file(error_log, os.O_WRONLY | os.O_APPEND), "ab") as err:
                already_written = os.fstat(err.fileno()).st_size  # by earlier daemons
                # ``-m`` puts the working directory first on the module search path. The
                # caller's may be writable by someone else, whose ``daemon`` or ``yaml.py``
                # would then run with the caller's rights. The state directory was just
                # checked to be private.
                launched = LaunchedProcess(command, cwd=str(state_dir), output=err)
            deadline = time.monotonic() + timeout
            while True:
                if received:
                    raise _interruption(received[0])
                exit_code = launched.exit_code()
                if exit_code is not None:
                    detail = _tail(error_log, already_written)
                    raise DaemonControlError(
                        "daemon exited during startup: "
                        f"{detail or _silent_exit(exit_code, error_log)}"
                    )
                metadata = running_metadata(state_dir)
                if metadata is not None and _started_by(int(metadata["pid"]), launched.pid):
                    return int(metadata["pid"]), float(metadata["create_time"])
                if time.monotonic() >= deadline:
                    raise DaemonControlError(
                        "timed out waiting for the daemon to publish its PID metadata"
                    )
                time.sleep(0.1)
        except BaseException as exc:
            if launched is not None:
                _undo(launched, state_dir, exc)
            raise
        finally:
            if launched is not None:
                launched.release()


def _undo(launched: LaunchedProcess, state_dir: Path, cause: BaseException) -> None:
    """End what a failed start launched. Returns only if nothing of it is running.

    Force is safe here, because a daemon that was never reported as started has no work to
    lose, and the operating system releases its lock. Asking it to stop is not: the stop
    request is not addressed to one daemon. One that is not yet listening ignores it, and
    another one, started at the same time, would obey it.
    """
    try:
        launched.terminate(CLEANUP_TIMEOUT_SECONDS)
    except (TerminationError, OSError, psutil.Error) as exc:
        raise DaemonControlError(
            f"the start failed ({_describe(cause)}), and the daemon that it launched as "
            f"PID {launched.pid} could not be ended and may still be running: {exc}"
        ) from cause
    try:
        clear_leftover_metadata(state_dir)
    except OSError as exc:
        raise DaemonControlError(
            f"the start failed ({_describe(cause)}); its daemon was ended, but the PID "
            f"metadata could not be cleared: {exc}"
        ) from cause


def _describe(cause: BaseException) -> str:
    return str(cause) if isinstance(cause, Exception) else "it was interrupted"


@contextmanager
def _signals_held_back() -> Iterator[list[int]]:
    """Collect the signals that would end this command, instead of acting on them.

    An exception raised by a signal handler while the daemon is being created would lose
    track of it. Signals that are ignored, or that the calling program handles itself, are
    left as they are.
    """
    received: list[int] = []
    previous: dict[int, Any] = {}
    if threading.current_thread() is threading.main_thread():  # Python's rule for signal()
        for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
            signum = getattr(signal, name, None)
            if signum is None:
                continue
            handler = signal.getsignal(signum)
            if handler in (signal.SIG_DFL, signal.default_int_handler):
                previous[signum] = handler
                signal.signal(signum, lambda number, _frame: received.append(number))
    try:
        yield received
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _interruption(signum: int) -> BaseException:
    return KeyboardInterrupt() if signum == signal.SIGINT else SystemExit(128 + signum)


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
