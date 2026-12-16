"""Start and stop the detached monitoring daemon."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from daemon.config import AmphiConfig, load_config
from daemon.state import request_stop, running_metadata, same_process


class DaemonControlError(RuntimeError):
    """The daemon could not be started or stopped."""


def start_daemon(config_path: Path, *, timeout: float = 15.0) -> tuple[int, float]:
    """Start ``python -m daemon.run`` and wait until its PID metadata is visible."""
    config = load_config(config_path)
    existing = running_metadata(config.daemon.state_dir)
    if existing is not None:
        raise DaemonControlError(
            f"Amphi daemon is already running as PID {existing['pid']}"
        )
    config.daemon.state_dir.mkdir(parents=True, exist_ok=True)
    error_log = config.daemon.state_dir / "daemon.err.log"
    command = [sys.executable, "-m", "daemon.run", "--config", str(config.source_path)]
    env = os.environ.copy()
    root = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    popen_kwargs: dict[str, object] = {
        "stdin": subprocess.DEVNULL,
        "close_fds": True,
        "env": env,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )
    else:
        popen_kwargs["start_new_session"] = True
    with error_log.open("ab") as err:
        process = subprocess.Popen(command, stdout=err, stderr=err, **popen_kwargs)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            detail = _tail(error_log)
            raise DaemonControlError(f"daemon exited during startup: {detail}".rstrip())
        metadata = running_metadata(config.daemon.state_dir)
        if metadata is not None and int(metadata["pid"]) == process.pid:
            return process.pid, float(metadata["create_time"])
        time.sleep(0.1)
    process_still_alive = process.poll() is None
    if process_still_alive:
        request_stop(config.daemon.state_dir)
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
        raise DaemonControlError(
            f"stop requested, but PID {pid} is still the same process"
        )
    return "stopped"


def describe_status(config: AmphiConfig) -> list[str]:
    running = running_metadata(config.daemon.state_dir)
    lines = [
        f"config: {config.source_path}",
        f"daemon: {'running' if running else 'stopped'}",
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
            f"monitored_processes: {', '.join(monitor.monitored_processes) or '(all visible processes)'}",
            f"exclude_processes: {', '.join(monitor.exclude_processes) or '(none)'}",
            f"alert_cooldown_seconds: {monitor.alert_cooldown_seconds:g}",
            f"state_dir: {config.daemon.state_dir}",
            f"log_file: {config.logging.file}",
            f"log_level: {config.logging.level}",
        ]
    )
    return lines


def _or_disabled(value: float | None) -> str:
    return "disabled" if value is None else f"{value:g}"


def _tail(path: Path) -> str:
    try:
        data = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return data[-500:]

