"""Daemon lock, PID metadata, and cross-platform stop requests.

PID metadata stores the process creation time so a later process that reuses
the same PID is not treated as the Amphi daemon.
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any, TypeVar

import psutil

from daemon.secure_fs import ensure_private_dir, open_private_file

METADATA_NAME = "daemon.json"
LOCK_NAME = "amphi.lock"
STOP_NAME = "stop.request"
CREATE_TIME_TOLERANCE_SECONDS = 0.05


class DaemonLockError(RuntimeError):
    """The daemon lock is already held."""


def _write_private_text(target: Path, text: str) -> None:
    """Write ``text`` to ``target`` atomically without following a planted symlink.

    A uniquely named temporary file is created in the same directory with
    O_EXCL (``mkstemp``), then renamed over ``target``. ``os.replace`` swaps the
    directory entry, so an existing symlink at ``target`` is replaced, not followed.
    """
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=target.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        _retry_windows_sharing(lambda: os.replace(temporary, target))
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


_T = TypeVar("_T")
WINDOWS_SHARING_RETRY_SECONDS = 2.0


def _retry_windows_sharing(operation: Callable[[], _T]) -> _T:
    """Run ``operation``, retrying briefly on Windows if it raises PermissionError.

    On Windows, opening a file while another process renames a file over it
    (``os.replace``), or renaming over a file another process has open, fails
    with "access denied" for a moment. Reproduced on Windows 11 with one thread
    writing metadata and another reading it. A real ACL denial persists, so it
    is still raised once the retry window has passed.
    """
    if sys.platform != "win32":
        return operation()
    deadline = time.monotonic() + WINDOWS_SHARING_RETRY_SECONDS
    while True:
        try:
            return operation()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


@dataclass
class DaemonLock:
    path: Path
    _handle: IO[bytes] | None = None

    def acquire(self) -> None:
        ensure_private_dir(self.path.parent)
        # 0600, no symlink following, existing insecure file tightened (POSIX).
        handle = os.fdopen(open_private_file(self.path, os.O_RDWR), "r+b")
        try:
            if handle.seek(0, os.SEEK_END) == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise DaemonLockError("another Amphi daemon already holds the lock") from exc
        self._handle = handle

    def release(self) -> None:
        handle = self._handle
        if handle is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
            self._handle = None


def metadata_path(state_dir: Path) -> Path:
    return state_dir / METADATA_NAME


def stop_path(state_dir: Path) -> Path:
    return state_dir / STOP_NAME


def write_metadata(state_dir: Path, *, pid: int, create_time: float, config_path: Path) -> Path:
    ensure_private_dir(state_dir)
    payload = {
        "pid": pid,
        "create_time": create_time,
        "config_path": str(config_path),
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    target = metadata_path(state_dir)
    _write_private_text(target, json.dumps(payload, separators=(",", ":")))
    return target


def read_metadata(state_dir: Path) -> dict[str, Any] | None:
    """Return the daemon metadata, or None if absent or corrupt.

    Permission errors propagate: "cannot read" must not be reported as "stopped".
    """
    path = metadata_path(state_dir)
    try:
        data = json.loads(_retry_windows_sharing(lambda: path.read_text(encoding="utf-8")))
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return None
    except (json.JSONDecodeError, UnicodeError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        pid = int(data["pid"])
        create_time = float(data["create_time"])
    except (KeyError, TypeError, ValueError):
        return None
    data["pid"] = pid
    data["create_time"] = create_time
    return data


def clear_metadata(state_dir: Path) -> None:
    path = metadata_path(state_dir)
    try:
        _retry_windows_sharing(path.unlink)
    except FileNotFoundError:
        return


def clear_leftover_metadata(state_dir: Path) -> None:
    """Remove the metadata of a daemon that is gone, and what it was still writing.

    Done while holding the daemon lock, which proves that no daemon is running. If the
    lock is taken, the files belong to the daemon that holds it and are left alone, even
    if they are damaged. Without the lock, a daemon that starts at the same moment could
    lose its metadata, and ``amphi stop`` would not find it.
    """
    unfinished = METADATA_NAME + ".*.tmp"  # see _write_private_text
    if not metadata_path(state_dir).exists() and not any(state_dir.glob(unfinished)):
        return
    lock = DaemonLock(state_dir / LOCK_NAME)
    try:
        lock.acquire()
    except DaemonLockError:
        return
    try:
        clear_metadata(state_dir)
        for path in state_dir.glob(unfinished):
            path.unlink(missing_ok=True)
    finally:
        lock.release()


def same_process(pid: int, create_time: float) -> bool:
    """Return whether ``pid`` still identifies the process started at ``create_time``."""
    if pid <= 0:
        return False
    try:
        proc = psutil.Process(pid)
        actual = float(proc.create_time())
        if not math.isclose(
            actual, create_time, rel_tol=0.0, abs_tol=CREATE_TIME_TOLERANCE_SECONDS
        ):
            return False
        # An exited but not yet reaped child (zombie) is not a running daemon.
        return bool(proc.status() != psutil.STATUS_ZOMBIE)
    except (psutil.Error, OSError, ValueError):
        return False


def running_metadata(state_dir: Path) -> dict[str, Any] | None:
    data = read_metadata(state_dir)
    if data is None:
        return None
    if not same_process(int(data["pid"]), float(data["create_time"])):
        return None
    return data


def stale_metadata(state_dir: Path) -> dict[str, Any] | None:
    """Return metadata left by a daemon that is no longer running, if any."""
    data = read_metadata(state_dir)
    if data is None or same_process(int(data["pid"]), float(data["create_time"])):
        return None
    return data


def request_stop(state_dir: Path) -> None:
    ensure_private_dir(state_dir)
    _write_private_text(stop_path(state_dir), "stop\n")


def stop_requested(state_dir: Path) -> bool:
    return stop_path(state_dir).is_file()


def clear_stop_request(state_dir: Path) -> None:
    try:
        stop_path(state_dir).unlink()
    except FileNotFoundError:
        return
