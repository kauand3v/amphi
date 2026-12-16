"""Least-privilege creation of Amphi's state and log files.

POSIX
    * Directories Amphi creates are ``0700``; files are created ``0600`` at
      ``open()`` time (no window where the umask applies).
    * Files are opened with ``O_NOFOLLOW``: a symlink planted at a state or log
      path is refused, never followed.
    * An existing file must be a regular file owned by the current user. If it
      is readable or writable by group/others it is tightened to ``0600``.
    * An existing directory is never chmod-ed (it may be shared, e.g.
      ``/var/log``), but it is refused if it is a symlink, is owned by another
      non-root user, or is writable by group/others.

Windows
    * Directories Amphi creates get an explicit DACL with inheritance removed:
      full control for the current user, ``SYSTEM`` and ``Administrators`` only
      (the same principals as a user profile folder). Files created inside
      inherit that DACL.
    * Existing directories keep their ACL.
    * A path that is a symlink or junction is refused.

Every failure raises :class:`InsecurePathError` or ``OSError``; nothing is ignored.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

PRIVATE_DIR_MODE = 0o700
PRIVATE_FILE_MODE = 0o600
WINDOWS_SYSTEM_SID = "S-1-5-18"
WINDOWS_ADMINISTRATORS_SID = "S-1-5-32-544"


class InsecurePathError(OSError):
    """A state or log path is unsafe to use."""


def ensure_private_dir(path: Path) -> None:
    """Create ``path`` as a private directory, or verify an existing one is safe."""
    if path.is_symlink():
        raise InsecurePathError(f"refusing to use {path}: it is a symbolic link")
    if path.is_dir():
        _check_existing_dir(path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.mkdir(mode=PRIVATE_DIR_MODE)
    except FileExistsError:
        # Created concurrently (e.g. CLI and daemon). Verify it instead.
        _check_existing_dir(path)
        return
    if sys.platform == "win32":
        restrict_windows_dir(path)
    else:
        # mkdir's mode is filtered by the umask; set it explicitly.
        os.chmod(path, PRIVATE_DIR_MODE)


def _check_existing_dir(path: Path) -> None:
    if sys.platform == "win32":
        if _is_reparse_point(path):
            raise InsecurePathError(f"refusing to use {path}: it is a junction or link")
        return
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        raise InsecurePathError(f"refusing to use {path}: it is a symbolic link")
    if not stat.S_ISDIR(info.st_mode):
        raise InsecurePathError(f"refusing to use {path}: not a directory")
    euid = os.geteuid()
    if info.st_uid not in (euid, 0):
        raise InsecurePathError(
            f"refusing to use {path}: owned by uid {info.st_uid}, not by uid {euid} or root"
        )
    if info.st_mode & 0o022:
        raise InsecurePathError(
            f"refusing to use {path}: writable by group or others "
            f"(mode {stat.S_IMODE(info.st_mode):o}); use a private directory"
        )


def open_private_file(path: str | os.PathLike[str], flags: int) -> int:
    """``os.open`` a state or log file privately. Returns the file descriptor.

    ``O_CREAT`` is always added. See the module docstring for the guarantees.
    """
    flags |= os.O_CREAT | getattr(os, "O_CLOEXEC", 0)
    if sys.platform == "win32":
        flags |= getattr(os, "O_NOINHERIT", 0) | getattr(os, "O_BINARY", 0)
        if os.path.islink(path) or (os.path.exists(path) and _is_reparse_point(Path(path))):
            raise InsecurePathError(f"refusing to open {path}: it is a link")
        return os.open(path, flags, PRIVATE_FILE_MODE)
    try:
        fd = os.open(path, flags | os.O_NOFOLLOW, PRIVATE_FILE_MODE)
    except OSError as exc:
        if os.path.islink(path):
            raise InsecurePathError(f"refusing to open {path}: it is a symbolic link") from exc
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InsecurePathError(f"refusing to open {path}: not a regular file")
        if info.st_uid != os.geteuid():
            raise InsecurePathError(
                f"refusing to open {path}: owned by uid {info.st_uid}, not uid {os.geteuid()}"
            )
        if stat.S_IMODE(info.st_mode) & 0o077:
            os.fchmod(fd, PRIVATE_FILE_MODE)
    except BaseException:
        os.close(fd)
        raise
    return fd


def private_opener(path: str, flags: int) -> int:
    """``opener=`` for :func:`open`, so text streams get the same guarantees."""
    return open_private_file(path, flags)


def _is_reparse_point(path: Path) -> bool:
    attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _icacls() -> str:
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    candidate = os.path.join(system_root, "System32", "icacls.exe")
    if os.path.isfile(candidate):
        return candidate
    found = shutil.which("icacls")
    if found is None:
        raise InsecurePathError("icacls.exe not found; cannot restrict directory permissions")
    return found


def current_user_sid() -> str:
    """SID of the current Windows user, read with ``whoami /user``."""
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    whoami = os.path.join(system_root, "System32", "whoami.exe")
    result = subprocess.run(
        [whoami, "/user", "/fo", "csv", "/nh"],
        check=True,
        capture_output=True,
        text=True,
    )
    sid = result.stdout.strip().rsplit(",", 1)[-1].strip().strip('"')
    if not sid.startswith("S-1-"):
        raise InsecurePathError(f"cannot determine the current user's SID: {result.stdout!r}")
    return sid


def restrict_windows_dir(path: Path) -> None:
    """Replace ``path``'s DACL with: current user, SYSTEM, Administrators (inherited)."""
    grants = []
    for sid in (current_user_sid(), WINDOWS_SYSTEM_SID, WINDOWS_ADMINISTRATORS_SID):
        grants += ["/grant:r", f"*{sid}:(OI)(CI)F"]
    result = subprocess.run(
        [_icacls(), str(path), "/inheritance:r", *grants],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise InsecurePathError(
            f"could not restrict permissions on {path}: {result.stdout.strip()} "
            f"{result.stderr.strip()}"
        )
