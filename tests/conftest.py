"""Shared fixtures. Destructive tests only ever target processes spawned here."""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import psutil
import pytest
import yaml

from daemon.platform.base import same_create_time

REPO_ROOT = Path(__file__).resolve().parents[1]

# On Windows a venv's python.exe is a launcher that runs the real interpreter as a
# child. Dedicated test processes use the base interpreter so the PID we hold is
# the process that actually runs.
CHILD_PYTHON = getattr(sys, "_base_executable", sys.executable) or sys.executable


def write_config(directory: Path, data: object) -> Path:
    path = directory / "amphi.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def base_config(**monitor: object) -> dict[str, object]:
    settings: dict[str, object] = {
        "interval_seconds": 0.5,
        "cpu_percent_threshold": 85,
        "memory_percent_threshold": 80,
        "alert_cooldown_seconds": 30,
    }
    settings.update(monitor)
    return {
        "monitor": settings,
        "daemon": {"state_dir": "state"},
        "logging": {
            "file": "logs/amphi.jsonl",
            "audit_file": "logs/audit.jsonl",
            "level": "INFO",
            "max_bytes": 1024 * 1024,
            "backup_count": 2,
        },
    }


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    return write_config(tmp_path, base_config())


@pytest.fixture
def spawn_child() -> Iterator[Callable[..., subprocess.Popen[bytes]]]:
    """Start dedicated sleeping child processes and always clean them up."""
    children: list[subprocess.Popen[bytes]] = []

    def _spawn(*extra_args: str) -> subprocess.Popen[bytes]:
        proc = subprocess.Popen(
            [CHILD_PYTHON, "-c", "import time; time.sleep(120)", *extra_args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        children.append(proc)
        # Wait until the process is visible with a stable identity. On Linux its command
        # line is still empty for some milliseconds after Popen returns.
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                if psutil.Process(proc.pid).cmdline():
                    break
            except psutil.Error:
                pass
            time.sleep(0.005)
        return proc

    yield _spawn
    for proc in children:
        if proc.poll() is None:
            try:
                psutil.Process(proc.pid).resume()
            except psutil.Error:
                pass
            proc.kill()
        proc.wait(timeout=10)


def is_suspended(pid: int) -> bool:
    proc = psutil.Process(pid)
    if sys.platform == "win32":
        # psutil reports "stopped" on Windows when every thread is suspended.
        return proc.status() == psutil.STATUS_STOPPED
    return proc.status() in (psutil.STATUS_STOPPED, psutil.STATUS_TRACING_STOP)


def still_running(pid: int, create_time: float) -> bool:
    """Whether this process has not ended yet, as the operating system itself sees it.

    ``psutil.pid_exists`` does not tell on Windows. It looks at the list of PIDs, which for a
    moment still has the PID of a process that has ended. A handle does not have that delay.
    """
    try:
        proc = psutil.Process(pid)
        if not same_create_time(proc.create_time(), create_time):
            return False  # its PID belongs to another process now
        if sys.platform != "win32":
            return proc.status() not in (psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD)
    except psutil.NoSuchProcess:
        return False
    import _winapi

    synchronize, no_such_process = 0x00100000, 87
    try:
        handle = _winapi.OpenProcess(synchronize, False, pid)
    except OSError as exc:
        if exc.winerror == no_such_process:
            return False
        raise
    try:
        return _winapi.WaitForSingleObject(handle, 0) != _winapi.WAIT_OBJECT_0
    finally:
        _winapi.CloseHandle(handle)


def wait_until(predicate: Callable[[], bool], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()
