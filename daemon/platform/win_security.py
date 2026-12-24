"""Windows user SIDs read from tokens, and a private DACL for Amphi's own processes.

Why the daemon needs its own DACL: a process created without an explicit
security descriptor gets the default DACL of its creator's token. Windows puts
the logon session SID in that default DACL with generic read and execute. For a
process object that maps to 0x121411, which includes ``PROCESS_TERMINATE`` (but
not ``PROCESS_SUSPEND_RESUME``). Every token that holds the same logon session
SID, whoever its user is, can therefore terminate the process.

:func:`private_process_creation` replaces the default DACL of this process's
token while the daemon is launched. The new process, its threads and the
processes it creates (in a virtual environment ``python.exe`` is a launcher that
starts the real interpreter) are then created with the private DACL: there is no
moment at which they exist without it. A security descriptor passed to
``CreateProcess`` would protect only the launcher, and Python's ``subprocess``
does not support one.

The private DACL grants full access to the current user, ``SYSTEM`` and
``Administrators`` only, the same principals as Amphi's private files. It cannot
stop a caller that holds ``SeDebugPrivilege`` (administrators do): Windows skips
the DACL for them.
"""

from __future__ import annotations

import sys

SERVICE_ACCOUNT_SIDS = frozenset(
    {
        "S-1-5-18",  # LocalSystem
        "S-1-5-19",  # LocalService
        "S-1-5-20",  # NetworkService
    }
)

if sys.platform == "win32":
    import ctypes
    import threading
    from collections.abc import Iterator
    from contextlib import contextmanager
    from ctypes import wintypes

    _TOKEN_QUERY = 0x0008
    _TOKEN_ADJUST_DEFAULT = 0x0080
    _TOKEN_USER_CLASS = 1
    _TOKEN_DEFAULT_DACL_CLASS = 6
    _ERROR_NO_TOKEN = 1008
    _SE_KERNEL_OBJECT = 6
    _DACL_SECURITY_INFORMATION = 0x00000004
    _PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
    _SDDL_REVISION_1 = 1

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    _kernel32.GetCurrentProcess.argtypes = []
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.GetCurrentThread.argtypes = []
    _kernel32.GetCurrentThread.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p
    _advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    _advapi32.OpenProcessToken.restype = wintypes.BOOL
    _advapi32.OpenThreadToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.BOOL,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    _advapi32.OpenThreadToken.restype = wintypes.BOOL
    _advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _advapi32.GetTokenInformation.restype = wintypes.BOOL
    _advapi32.SetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _advapi32.SetTokenInformation.restype = wintypes.BOOL
    _advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    _advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    ]
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    _advapi32.GetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL),
    ]
    _advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
    _advapi32.SetSecurityInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    _advapi32.SetSecurityInfo.restype = wintypes.DWORD

    # The default DACL belongs to the whole process, so concurrent launches take turns.
    _default_dacl_lock = threading.Lock()

    def _last_error() -> OSError:
        return ctypes.WinError(ctypes.get_last_error())

    def _token_information(
        token: wintypes.HANDLE, information_class: int
    ) -> ctypes.Array[ctypes.c_char]:
        """The returned buffer starts with a pointer into itself for both classes used here."""
        size = wintypes.DWORD()
        _advapi32.GetTokenInformation(token, information_class, None, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(max(size.value, ctypes.sizeof(ctypes.c_void_p)))
        if not _advapi32.GetTokenInformation(
            token, information_class, buffer, len(buffer), ctypes.byref(size)
        ):
            raise _last_error()
        return buffer

    def _token_user_sid(token: wintypes.HANDLE) -> str:
        buffer = _token_information(token, _TOKEN_USER_CLASS)
        text = wintypes.LPWSTR()
        if not _advapi32.ConvertSidToStringSidW(
            ctypes.c_void_p.from_buffer(buffer), ctypes.byref(text)
        ):
            raise _last_error()
        try:
            return str(text.value)
        finally:
            _kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))

    @contextmanager
    def _process_token(process: int, access: int) -> Iterator[wintypes.HANDLE]:
        token = wintypes.HANDLE()
        if not _advapi32.OpenProcessToken(process, access, ctypes.byref(token)):
            raise _last_error()
        try:
            yield token
        finally:
            _kernel32.CloseHandle(token)

    def process_user_sid(process: int) -> str:
        """User SID of the primary token of an open process handle.

        The handle needs ``PROCESS_QUERY_LIMITED_INFORMATION``. Raises ``OSError``
        when the token cannot be read; callers must treat that as "not authorized".
        """
        with _process_token(process, _TOKEN_QUERY) as token:
            return _token_user_sid(token)

    def effective_user_sid() -> str:
        """User SID that Windows uses for this thread's access checks.

        That is the impersonation token when the thread has one, otherwise the
        process's primary token. Any other failure is raised, not worked around.
        """
        token = wintypes.HANDLE()
        if _advapi32.OpenThreadToken(
            _kernel32.GetCurrentThread(), _TOKEN_QUERY, True, ctypes.byref(token)
        ):
            try:
                return _token_user_sid(token)
            finally:
                _kernel32.CloseHandle(token)
        if ctypes.get_last_error() != _ERROR_NO_TOKEN:
            raise _last_error()
        return process_user_sid(_kernel32.GetCurrentProcess())

    @contextmanager
    def _private_acl() -> Iterator[ctypes.c_void_p]:
        """Full access for this process's user, SYSTEM and Administrators; nobody else."""
        user = process_user_sid(_kernel32.GetCurrentProcess())
        sddl = f"D:(A;;GA;;;{user})(A;;GA;;;SY)(A;;GA;;;BA)"
        descriptor = ctypes.c_void_p()
        if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, _SDDL_REVISION_1, ctypes.byref(descriptor), None
        ):
            raise _last_error()
        try:
            present, defaulted = wintypes.BOOL(), wintypes.BOOL()
            acl = ctypes.c_void_p()
            if not _advapi32.GetSecurityDescriptorDacl(
                descriptor, ctypes.byref(present), ctypes.byref(acl), ctypes.byref(defaulted)
            ):
                raise _last_error()
            if not present.value or not acl.value:  # a NULL DACL would grant everyone access
                raise OSError("could not build the private process DACL")
            yield acl
        finally:
            _kernel32.LocalFree(descriptor)

    def _set_default_dacl(token: wintypes.HANDLE, acl: ctypes.c_void_p) -> None:
        # TOKEN_DEFAULT_DACL is a structure with a single member: the ACL pointer.
        if not _advapi32.SetTokenInformation(
            token, _TOKEN_DEFAULT_DACL_CLASS, ctypes.byref(acl), ctypes.sizeof(acl)
        ):
            raise _last_error()

    @contextmanager
    def private_process_creation() -> Iterator[None]:
        """Processes created inside this block get the private DACL at creation.

        Raises ``OSError`` before the block runs if the DACL cannot be applied, so
        nothing is launched without it. The previous default DACL is restored.
        """
        access = _TOKEN_QUERY | _TOKEN_ADJUST_DEFAULT
        with (
            _default_dacl_lock,
            _process_token(_kernel32.GetCurrentProcess(), access) as token,
            _private_acl() as acl,
        ):
            previous = _token_information(token, _TOKEN_DEFAULT_DACL_CLASS)
            _set_default_dacl(token, acl)
            try:
                yield
            finally:
                _set_default_dacl(token, ctypes.c_void_p.from_buffer(previous))

    def protect_current_process() -> None:
        """Apply the private DACL to this process and to whatever it creates later.

        For a daemon started without the CLI (``python -m daemon.run``). It is
        applied after creation, so unlike :func:`private_process_creation` it
        leaves a short window during startup.
        """
        process = _kernel32.GetCurrentProcess()
        access = _TOKEN_QUERY | _TOKEN_ADJUST_DEFAULT
        with _process_token(process, access) as token, _private_acl() as acl:
            _set_default_dacl(token, acl)
            error = _advapi32.SetSecurityInfo(
                process,
                _SE_KERNEL_OBJECT,
                _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
                None,
                None,
                acl,
                None,
            )
            if error:
                raise ctypes.WinError(error)
