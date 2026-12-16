"""Lock and PID-metadata behaviour, without starting a daemon."""

from __future__ import annotations

import json
import os
from pathlib import Path

import psutil
import pytest

from daemon.state import (
    DaemonLock,
    DaemonLockError,
    clear_metadata,
    clear_stop_request,
    read_metadata,
    request_stop,
    running_metadata,
    same_process,
    stale_metadata,
    stop_requested,
    write_metadata,
)


def test_lock_is_exclusive_and_released(tmp_path: Path) -> None:
    first = DaemonLock(tmp_path / "amphi.lock")
    first.acquire()
    second = DaemonLock(tmp_path / "amphi.lock")
    with pytest.raises(DaemonLockError):
        second.acquire()
    first.release()
    second.acquire()
    second.release()


def test_metadata_roundtrip_identifies_current_process(tmp_path: Path) -> None:
    me = psutil.Process()
    write_metadata(tmp_path, pid=me.pid, create_time=me.create_time(), config_path=tmp_path / "c")
    data = running_metadata(tmp_path)
    assert data is not None and data["pid"] == os.getpid()
    assert stale_metadata(tmp_path) is None
    clear_metadata(tmp_path)
    assert read_metadata(tmp_path) is None


def test_metadata_with_wrong_create_time_is_stale(tmp_path: Path) -> None:
    """Simulates PID reuse: same PID, different process start time."""
    me = psutil.Process()
    write_metadata(tmp_path, pid=me.pid, create_time=me.create_time() - 1000, config_path=tmp_path)
    assert running_metadata(tmp_path) is None
    assert stale_metadata(tmp_path) is not None


def test_same_process_rejects_bad_pids() -> None:
    assert not same_process(0, 0.0)
    assert not same_process(-5, 0.0)


@pytest.mark.parametrize("content", ["not json", "[]", '{"pid": "x", "create_time": 1}', "{}"])
def test_corrupt_metadata_is_ignored(tmp_path: Path, content: str) -> None:
    (tmp_path / "daemon.json").write_text(content, encoding="utf-8")
    assert read_metadata(tmp_path) is None


def test_metadata_write_replaces_planted_symlink(tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    try:
        (tmp_path / "daemon.json").symlink_to(victim)
    except (OSError, NotImplementedError):
        pytest.skip(
            "creating symlinks needs SeCreateSymbolicLinkPrivilege (admin or Developer Mode) "
            "on Windows, which this user does not have"
        )
    write_metadata(tmp_path, pid=1234, create_time=1.0, config_path=tmp_path)
    assert victim.read_text(encoding="utf-8") == "keep"
    assert json.loads((tmp_path / "daemon.json").read_text(encoding="utf-8"))["pid"] == 1234


def test_stop_request_roundtrip(tmp_path: Path) -> None:
    assert not stop_requested(tmp_path)
    request_stop(tmp_path)
    assert stop_requested(tmp_path)
    clear_stop_request(tmp_path)
    assert not stop_requested(tmp_path)


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_state_dir_is_private_on_posix(tmp_path: Path) -> None:
    state = tmp_path / "state"
    request_stop(state)
    assert (state.stat().st_mode & 0o777) == 0o700


@pytest.mark.skipif(os.name == "nt", reason="zombies are a POSIX concept")
def test_unreaped_exited_child_is_not_running() -> None:
    """A stopped daemon left as a zombie must not count as running."""
    import subprocess
    import sys
    import time

    child = subprocess.Popen([sys.executable, "-c", "pass"])
    created = psutil.Process(child.pid).create_time()
    deadline = time.monotonic() + 10
    while psutil.Process(child.pid).status() != psutil.STATUS_ZOMBIE:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    try:
        assert not same_process(child.pid, created)
    finally:
        child.wait()


def test_metadata_reads_and_replacements_do_not_race(tmp_path: Path) -> None:
    """On Windows, reading while os.replace swaps the file failed with access denied.

    Reproduced on Windows 11 before the fix: in 5 s, 564 reads and 238
    replacements raised PermissionError.
    """
    import threading
    import time

    write_metadata(tmp_path, pid=os.getpid(), create_time=1.0, config_path=tmp_path)
    stop_at = time.monotonic() + 2.0
    errors: list[BaseException] = []

    def writer() -> None:
        while time.monotonic() < stop_at:
            try:
                write_metadata(tmp_path, pid=os.getpid(), create_time=1.0, config_path=tmp_path)
            except BaseException as exc:  # recorded and asserted below
                errors.append(exc)

    def reader() -> None:
        while time.monotonic() < stop_at:
            try:
                assert read_metadata(tmp_path) is not None
            except BaseException as exc:  # recorded and asserted below
                errors.append(exc)

    threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
