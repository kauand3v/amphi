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
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any

import psutil

METADATA_NAME = "daemon.json"
LOCK_NAME = "amphi.lock"
STOP_NAME = "stop.request"
CREATE_TIME_TOLERANCE_SECONDS = 0.05


class DaemonLockError(RuntimeError):
    """The daemon lock is already held."""


def ensure_private_dir(path: Path) -> None:
    """Create ``path`` (and parents). On POSIX a newly created leaf is owner-only (0700).

    An existing directory keeps its permissions: Amphi does not chmod paths it
    did not create.
    """
    existed = path.is_dir()
    path.mkdir(parents=True, exist_ok=True)
    if os.name != "nt" and not existed:
        os.chmod(path, 0o700)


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
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


@dataclass
class DaemonLock:
    path: Path
    _handle: IO[bytes] | None = None

    def acquire(self) -> None:
        ensure_private_dir(self.path.parent)
        handle = open(self.path, "a+b")  # noqa: SIM115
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
    path = metadata_path(state_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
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
        path.unlink()
    except FileNotFoundError:
        return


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
