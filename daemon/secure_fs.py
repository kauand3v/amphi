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
    * An existing directory is never re-ACLed (it may be shared), but it is
      refused unless its owner is the current user, ``SYSTEM`` or
      ``Administrators`` and every allow ACE in its DACL is for one of those
      principals (or ``OWNER RIGHTS`` / inherit-only ``CREATOR OWNER``). Files
      inherit the directory's DACL, so a directory that grants anyone else
      access would expose the files; POSIX modes have no such inheritance.
    * An existing file is checked the same way through its open handle.
    * A path that is a symlink or junction is refused.

Every failure raises :class:`InsecurePathError` or ``OSError``; nothing is ignored.
"""

from __future__ import annotations

import functools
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
WINDOWS_OWNER_RIGHTS_SID = "S-1-3-4"
WINDOWS_CREATOR_OWNER_SID = "S-1-3-0"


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
        check_windows_acl(path)
    else:
        # mkdir's mode is filtered by the umask; set it explicitly.
        os.chmod(path, PRIVATE_DIR_MODE)


def _check_existing_dir(path: Path) -> None:
    if sys.platform == "win32":
        if _is_reparse_point(path):
            raise InsecurePathError(f"refusing to use {path}: it is a junction or link")
        check_windows_acl(path)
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
        fd = os.open(path, flags, PRIVATE_FILE_MODE)
        try:
            check_windows_acl(path, fd=fd)
        except BaseException:
            os.close(fd)
            raise
        return fd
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


@functools.lru_cache(maxsize=1)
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


def check_windows_acl(path: str | os.PathLike[str], *, fd: int | None = None) -> None:
    """Refuse ``path`` unless only the user, SYSTEM and Administrators can access it.

    With ``fd`` the security descriptor is read from that open handle, so the
    object checked is the object that will be used.
    """
    owner, aces = _read_windows_security(path, fd)
    trusted = {current_user_sid(), WINDOWS_SYSTEM_SID, WINDOWS_ADMINISTRATORS_SID}
    if owner not in trusted:
        raise InsecurePathError(
            f"refusing to use {path}: owned by {owner}, not by the current user, "
            "SYSTEM or Administrators"
        )
    if aces is None:
        raise InsecurePathError(
            f"refusing to use {path}: it has no DACL, so everyone has full access"
        )
    allowed = trusted | {WINDOWS_OWNER_RIGHTS_SID}
    extra: list[str] = []
    for ace_type, flags, mask, sid in aces:
        if ace_type == _ACCESS_DENIED_ACE_TYPE or mask == 0:
            continue  # deny ACEs only remove access
        if ace_type != _ACCESS_ALLOWED_ACE_TYPE:
            extra.append(f"ACE type {ace_type}")
        elif sid == WINDOWS_CREATOR_OWNER_SID and flags & _INHERIT_ONLY_ACE:
            continue  # replaced by the creating user on new children
        elif sid not in allowed:
            extra.append(sid)
    if extra:
        raise InsecurePathError(
            f"refusing to use {path}: its ACL also grants access to {', '.join(extra)}; "
            "files inside would inherit that access. Remove the directory so Amphi can "
            "create it privately, or restrict it to your user, SYSTEM and Administrators"
        )


_ACCESS_ALLOWED_ACE_TYPE = 0
_ACCESS_DENIED_ACE_TYPE = 1
_INHERIT_ONLY_ACE = 0x08


def _read_windows_security(
    path: str | os.PathLike[str], fd: int | None
) -> tuple[str, list[tuple[int, int, int, str]] | None]:
    """(owner SID, [(ace type, ace flags, mask, SID)] or None for a NULL DACL)."""
    if sys.platform != "win32":
        raise InsecurePathError("Windows ACLs can only be read on Windows")
    import ctypes
    import msvcrt
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    se_file_object = 1
    info = 0x1 | 0x4  # OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
    owner = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    out = [ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(descriptor)]
    pointers = [ctypes.c_void_p] * 5
    if fd is not None:
        get = advapi32.GetSecurityInfo
        get.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, *pointers]
        get.restype = wintypes.DWORD
        error = get(msvcrt.get_osfhandle(fd), se_file_object, info, *out)
    else:
        get = advapi32.GetNamedSecurityInfoW
        get.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, *pointers]
        get.restype = wintypes.DWORD
        error = get(os.fspath(path), se_file_object, info, *out)
    if error:
        raise InsecurePathError(f"cannot read the ACL of {path}: {ctypes.WinError(error)}")

    convert = advapi32.ConvertSidToStringSidW
    convert.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    convert.restype = wintypes.BOOL
    local_free = kernel32.LocalFree
    local_free.argtypes = [ctypes.c_void_p]
    local_free.restype = ctypes.c_void_p
    get_ace = advapi32.GetAce
    get_ace.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    get_ace.restype = wintypes.BOOL

    def sid_string(sid: int | None) -> str:
        text = wintypes.LPWSTR()
        if not sid or not convert(sid, ctypes.byref(text)):
            raise InsecurePathError(f"cannot read a SID in the ACL of {path}")
        try:
            return str(text.value)
        finally:
            local_free(ctypes.cast(text, ctypes.c_void_p))

    try:
        owner_sid = sid_string(owner.value)
        if not dacl.value:
            return owner_sid, None
        # ACL header: BYTE revision, BYTE pad, WORD size, WORD ace count, WORD pad.
        count = ctypes.c_uint16.from_address(dacl.value + 4).value
        aces = []
        for index in range(count):
            ace = ctypes.c_void_p()
            if not get_ace(dacl.value, index, ctypes.byref(ace)) or not ace.value:
                raise InsecurePathError(f"cannot read ACE {index} in the ACL of {path}")
            ace_type = ctypes.c_uint8.from_address(ace.value).value
            flags = ctypes.c_uint8.from_address(ace.value + 1).value
            mask = ctypes.c_uint32.from_address(ace.value + 4).value
            # ACCESS_ALLOWED_ACE and ACCESS_DENIED_ACE: header, mask, then the SID.
            sid = sid_string(ace.value + 8) if ace_type in (0, 1) else ""
            aces.append((ace_type, flags, mask, sid))
        return owner_sid, aces
    finally:
        local_free(descriptor)
