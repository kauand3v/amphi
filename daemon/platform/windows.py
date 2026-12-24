"""Windows containment through a single process handle that is verified before use.

psutil opens a fresh handle for every call, so checking identity with psutil and
then calling ``psutil.Process.suspend()`` leaves a window in which the PID can be
recycled. This controller closes that window:

1. ``OpenProcess`` returns a handle. While a handle is open, Windows keeps the
   process object alive, so its PID cannot be reused by another process.
2. The creation time (``GetProcessTimes``) and image path
   (``QueryFullProcessImageNameW``) are read **from that handle** and compared
   with the identity the operator selected.
3. The user SID of the process token, also read from that handle, must equal
   the effective user SID of the caller. Otherwise, or if either SID cannot be
   read, the action is refused, even if Windows granted the handle.
4. The protection policy is re-checked with that data.
5. ``NtSuspendProcess`` / ``NtResumeProcess`` / ``TerminateProcess`` act on the
   same handle, which is then closed.

The ownership check does not replace the operating system's: ``OpenProcess``
still has to grant the access. It is needed because Windows can grant it to
other users, for example through a shared logon session SID (see
:mod:`daemon.platform.win_security`). Being an administrator does not bypass it.

``NtSuspendProcess`` and ``NtResumeProcess`` are undocumented but long-standing
ntdll exports (psutil uses them too).
"""

from __future__ import annotations

import dataclasses
import ntpath
import sys
from typing import Any

import psutil

from daemon.platform.base import (
    AccessDeniedError,
    AuthorizationError,
    ContainmentError,
    ProcessIdentity,
    ProtectedProcessError,
    ProtectionPolicy,
    assert_actionable,
    read_identity,
    reject_protected_pid,
    require_same_process,
    same_create_time,
)
from daemon.platform.win_security import SERVICE_ACCOUNT_SIDS

PROCESS_TERMINATE = 0x0001
PROCESS_SUSPEND_RESUME = 0x0800
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87
STATUS_ACCESS_DENIED = 0xC0000022
EPOCH_AS_FILETIME = 116_444_736_000_000_000
HUNDREDS_OF_NS_PER_SECOND = 10_000_000

_ACCESS = {
    "suspend": PROCESS_SUSPEND_RESUME | PROCESS_QUERY_LIMITED_INFORMATION,
    "resume": PROCESS_SUSPEND_RESUME | PROCESS_QUERY_LIMITED_INFORMATION,
    "kill": PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION,
}


def filetime_to_epoch(value: int) -> float:
    return (value - EPOCH_AS_FILETIME) / HUNDREDS_OF_NS_PER_SECOND


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    from daemon.platform.win_security import effective_user_sid, process_user_sid

    def authorized_owner_sid(handle: int, pid: int) -> str:
        """Owner SID of an open process, or raise unless the caller is that owner."""
        try:
            owner = process_user_sid(handle)
        except OSError as exc:
            raise AuthorizationError(
                f"access denied for process {pid}: its owner cannot be determined ({exc})"
            ) from exc
        if owner in SERVICE_ACCOUNT_SIDS:
            raise ProtectedProcessError(
                f"refusing to act on PID {pid}: it runs as a Windows service account ({owner})"
            )
        try:
            actor = effective_user_sid()
        except OSError as exc:
            raise AuthorizationError(
                f"access denied for process {pid}: the calling user cannot be determined ({exc})",
                target_owner_sid=owner,
            ) from exc
        if owner != actor:
            raise AuthorizationError(
                f"access denied for process {pid}: it belongs to another user ({owner})",
                target_owner_sid=owner,
            )
        return owner

    class _Win32:
        def __init__(self) -> None:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            ntdll = ctypes.WinDLL("ntdll")

            self.open_process = kernel32.OpenProcess
            self.open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            self.open_process.restype = wintypes.HANDLE

            self.close_handle = kernel32.CloseHandle
            self.close_handle.argtypes = [wintypes.HANDLE]
            self.close_handle.restype = wintypes.BOOL

            ft = ctypes.POINTER(wintypes.FILETIME)
            self.get_process_times = kernel32.GetProcessTimes
            self.get_process_times.argtypes = [wintypes.HANDLE, ft, ft, ft, ft]
            self.get_process_times.restype = wintypes.BOOL

            self.query_image_name = kernel32.QueryFullProcessImageNameW
            self.query_image_name.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]
            self.query_image_name.restype = wintypes.BOOL

            self.get_exit_code = kernel32.GetExitCodeProcess
            self.get_exit_code.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            self.get_exit_code.restype = wintypes.BOOL

            self.terminate_process = kernel32.TerminateProcess
            self.terminate_process.argtypes = [wintypes.HANDLE, wintypes.UINT]
            self.terminate_process.restype = wintypes.BOOL

            self.nt_suspend = ntdll.NtSuspendProcess
            self.nt_suspend.argtypes = [wintypes.HANDLE]
            self.nt_suspend.restype = wintypes.LONG

            self.nt_resume = ntdll.NtResumeProcess
            self.nt_resume.argtypes = [wintypes.HANDLE]
            self.nt_resume.restype = wintypes.LONG

        def open(self, pid: int, access: int) -> int:
            handle = self.open_process(access, False, pid)
            if not handle:
                error = ctypes.get_last_error()
                if error == ERROR_ACCESS_DENIED:
                    raise AccessDeniedError(f"access denied opening process {pid}")
                if error == ERROR_INVALID_PARAMETER:
                    raise ContainmentError(f"process {pid} does not exist")
                raise ContainmentError(f"cannot open process {pid}: {ctypes.WinError(error)}")
            return int(handle)

        def close(self, handle: int) -> None:
            self.close_handle(handle)

        def creation_time(self, handle: int) -> float:
            created = wintypes.FILETIME()
            exited = wintypes.FILETIME()
            kernel = wintypes.FILETIME()
            user = wintypes.FILETIME()
            ok = self.get_process_times(
                handle,
                ctypes.byref(created),
                ctypes.byref(exited),
                ctypes.byref(kernel),
                ctypes.byref(user),
            )
            if not ok:
                raise ContainmentError(f"cannot read process times: {ctypes.WinError()}")
            raw = (created.dwHighDateTime << 32) | created.dwLowDateTime
            return filetime_to_epoch(raw)

        def image_path(self, handle: int) -> str | None:
            size = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not self.query_image_name(handle, 0, buffer, ctypes.byref(size)):
                return None
            return buffer.value

        def is_running(self, handle: int) -> bool:
            code = wintypes.DWORD()
            if not self.get_exit_code(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE

        def authorized_owner_sid(self, handle: int, pid: int) -> str:
            return authorized_owner_sid(handle, pid)

        def act(self, handle: int, action: str, pid: int) -> None:
            if action == "kill":
                if not self.terminate_process(handle, 1):
                    error = ctypes.get_last_error()
                    if error == ERROR_ACCESS_DENIED:
                        raise AccessDeniedError(f"access denied terminating process {pid}")
                    raise ContainmentError(f"TerminateProcess failed: {ctypes.WinError(error)}")
                return
            call = self.nt_suspend if action == "suspend" else self.nt_resume
            status = call(handle) & 0xFFFFFFFF
            if status == STATUS_ACCESS_DENIED:
                raise AccessDeniedError(f"access denied for process {pid}")
            if status & 0x80000000:
                raise ContainmentError(
                    f"{action} failed for process {pid}: NTSTATUS {status:#010x}"
                )


class WindowsController:
    policy: ProtectionPolicy
    _api: Any  # _Win32, which only exists on Windows

    def __init__(self, policy: ProtectionPolicy) -> None:
        self.policy = policy
        if sys.platform == "win32":
            self._api = _Win32()
        else:
            raise ContainmentError("WindowsController is only available on Windows")

    def read(self, pid: int) -> ProcessIdentity:
        reject_protected_pid(pid)
        handle = self._api.open(pid, PROCESS_QUERY_LIMITED_INFORMATION)
        try:
            if not self._api.is_running(handle):
                raise ContainmentError(f"process {pid} does not exist")
            owner = self._api.authorized_owner_sid(handle, pid)
            # The open handle keeps the PID bound to the process just authorized.
            return dataclasses.replace(read_identity(pid, self.policy), owner_sid=owner)
        finally:
            self._api.close(handle)

    def suspend(self, identity: ProcessIdentity) -> None:
        self._act(identity, "suspend")

    def resume(self, identity: ProcessIdentity) -> None:
        self._act(identity, "resume")

    def terminate(self, identity: ProcessIdentity) -> None:
        self._act(identity, "kill")

    def _act(self, identity: ProcessIdentity, action: str) -> None:
        # Pre-check through psutil: owner, name and policy (fails fast, no handle yet).
        try:
            proc = psutil.Process(identity.pid)
        except psutil.NoSuchProcess as exc:
            raise ContainmentError(f"process {identity.pid} does not exist") from exc
        except psutil.AccessDenied as exc:
            raise AccessDeniedError(f"access denied for process {identity.pid}") from exc
        current = require_same_process(proc, identity, self.policy)

        handle = self._api.open(identity.pid, _ACCESS[action])
        try:
            # From here on the PID is pinned to this process object.
            if not self._api.is_running(handle):
                raise ContainmentError(f"process {identity.pid} exited before the action")
            created = self._api.creation_time(handle)
            if not same_create_time(created, identity.create_time):
                raise ContainmentError(
                    f"process identity for PID {identity.pid} changed; "
                    "refusing action to avoid PID reuse"
                )
            image = self._api.image_path(handle)
            if image is None or ntpath.basename(image).lower() != identity.name.lower():
                raise ContainmentError(
                    f"executable of PID {identity.pid} does not match {identity.name}; refusing"
                )
            owner = self._api.authorized_owner_sid(handle, identity.pid)
            verified = ProcessIdentity(
                pid=identity.pid,
                name=identity.name,
                create_time=created,
                exe=image,
                username=current.username,
                ppid=current.ppid,
                owner_sid=owner,
            )
            assert_actionable(verified, self.policy)
            self._api.act(handle, action, identity.pid)
        finally:
            self._api.close(handle)
