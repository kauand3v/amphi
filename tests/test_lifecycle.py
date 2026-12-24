"""End-to-end daemon lifecycle with a real detached daemon process."""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path

import pytest

from cli.start import DaemonControlError, describe_status, start_daemon, stop_daemon
from daemon.config import load_config
from daemon.state import DaemonLock, read_metadata, running_metadata, write_metadata

pytestmark = pytest.mark.slow


def _events(log: Path) -> list[dict[str, object]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]


def test_start_duplicate_status_stop_restart(config_file: Path) -> None:
    config = load_config(config_file)
    pid, create_time = start_daemon(config_file)
    try:
        running = running_metadata(config.daemon.state_dir)
        assert running is not None and running["pid"] == pid
        assert running["create_time"] == pytest.approx(create_time)

        with pytest.raises(DaemonControlError, match="already running"):
            start_daemon(config_file)

        status = describe_status(config)
        assert "daemon: running" in status
        assert f"daemon_pid: {pid}" in status
    finally:
        assert stop_daemon(config_file) == "stopped"

    assert read_metadata(config.daemon.state_dir) is None
    assert "daemon: stopped" in describe_status(config)
    # The OS lock was released.
    lock = DaemonLock(config.daemon.state_dir / "amphi.lock")
    lock.acquire()
    lock.release()

    events = _events(config.logging.file)
    names = [e["event"] for e in events]
    assert "daemon_started" in names and "daemon_stopped" in names
    assert all(e["schema_version"] == "amphi.event.v0" for e in events)
    assert {e["stream"] for e in events if e["event"].startswith("daemon_")} == {"lifecycle"}

    # Restart works after a clean stop.
    pid2, _ = start_daemon(config_file)
    assert pid2 != pid or running_metadata(config.daemon.state_dir) is not None
    assert stop_daemon(config_file) == "stopped"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no POSIX signals to send")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGINT"])
def test_a_termination_signal_is_a_clean_stop(config_file: Path, name: str) -> None:
    """What systemd, a shutdown or Ctrl+C sends must not leave state behind."""
    config = load_config(config_file)
    pid, _ = start_daemon(config_file)
    try:
        os.kill(pid, getattr(signal, name))
        deadline = time.monotonic() + 10
        while running_metadata(config.daemon.state_dir) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert running_metadata(config.daemon.state_dir) is None
        assert read_metadata(config.daemon.state_dir) is None
    finally:
        stop_daemon(config_file)
    names = [e["event"] for e in _events(config.logging.file)]  # a busy host also logs alerts
    assert (names[0], names[-1]) == ("daemon_started", "daemon_stopped")
    assert "daemon_failed" not in names
    assert not (config.daemon.state_dir / "stop.request").exists()


def test_stop_when_not_running(config_file: Path) -> None:
    assert stop_daemon(config_file) == "stopped"


def test_stale_metadata_is_reported_and_cleared_on_start(config_file: Path) -> None:
    config = load_config(config_file)
    write_metadata(config.daemon.state_dir, pid=999_999, create_time=1.0, config_path=config_file)
    assert any("stale" in line for line in describe_status(config))
    pid, _ = start_daemon(config_file)
    try:
        data = read_metadata(config.daemon.state_dir)
        assert data is not None and data["pid"] == pid
    finally:
        stop_daemon(config_file)


def test_start_reports_daemon_startup_failure(tmp_path: Path) -> None:
    """A daemon that cannot take the lock exits, and start reports it."""
    from tests.conftest import base_config, write_config

    config_path = write_config(tmp_path, base_config())
    config = load_config(config_path)
    held = DaemonLock(config.daemon.state_dir / "amphi.lock")
    held.acquire()
    try:
        with pytest.raises(DaemonControlError, match="lock"):
            start_daemon(config_path, timeout=20)
    finally:
        held.release()
