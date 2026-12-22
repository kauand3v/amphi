"""Lifecycle and containment robustness with real processes.

Added for the native Windows validation. The platform-neutral tests run on
Linux too. Every process that is killed, suspended or denied here is a daemon
or child started by the test itself.
"""

from __future__ import annotations

import concurrent.futures
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psutil
import pytest

from cli.isolate import isolate_process
from cli.start import DaemonControlError, describe_status, start_daemon, stop_daemon
from daemon.config import load_config
from daemon.platform.base import (
    AccessDeniedError,
    ProtectedProcessError,
    ProtectionPolicy,
    read_identity,
)
from daemon.state import (
    METADATA_NAME,
    STOP_NAME,
    DaemonLock,
    read_metadata,
    running_metadata,
    write_metadata,
)
from tests.conftest import base_config, is_suspended, wait_until, write_config

pytestmark = pytest.mark.slow

WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only API")


def daemon_processes(config_path: Path) -> list[psutil.Process]:
    """Daemon processes for this config, without a venv launcher parent."""
    matches: dict[int, psutil.Process] = {}
    for proc in psutil.process_iter(["cmdline"]):
        cmdline = proc.info.get("cmdline") or []
        if "daemon.run" in cmdline and str(config_path) in cmdline:
            matches[proc.pid] = proc
    roots = []
    for proc in matches.values():
        try:
            children = {child.pid for child in proc.children()}
        except psutil.Error:
            continue
        # A Windows venv launcher's only job is its child interpreter.
        if not children & matches.keys():
            roots.append(proc)
    return roots


def no_daemon_left(config_path: Path) -> bool:
    return not daemon_processes(config_path)


@pytest.fixture
def config_path(tmp_path: Path) -> Iterator[Path]:
    path = write_config(tmp_path, base_config())
    yield path
    stop_daemon(path)
    for proc in daemon_processes(path):  # only daemons this test started
        proc.kill()


def test_hard_killed_daemon_does_not_block_restart(config_path: Path) -> None:
    config = load_config(config_path)
    state = config.daemon.state_dir
    pid, _ = start_daemon(config_path)
    proc = psutil.Process(pid)
    proc.kill()  # TerminateProcess on Windows, SIGKILL on POSIX: no cleanup runs
    proc.wait(timeout=10)
    assert wait_until(lambda: no_daemon_left(config_path))

    assert (state / METADATA_NAME).exists(), "a killed daemon cannot remove its metadata"
    assert running_metadata(state) is None
    assert any("stale" in line for line in describe_status(config))
    # The OS released the lock with the process.
    lock = DaemonLock(state / "amphi.lock")
    lock.acquire()
    lock.release()

    pid2, _ = start_daemon(config_path)
    assert pid2 != pid
    data = read_metadata(state)
    assert data is not None and data["pid"] == pid2
    assert stop_daemon(config_path) == "stopped"
    assert wait_until(lambda: no_daemon_left(config_path))


def test_concurrent_start_attempts_produce_one_daemon(config_path: Path) -> None:
    config = load_config(config_path)
    attempts = 4
    with concurrent.futures.ThreadPoolExecutor(attempts) as pool:
        futures = [pool.submit(start_daemon, config_path, timeout=30) for _ in range(attempts)]
    started, errors = [], []
    for future in futures:
        try:
            started.append(future.result())
        except DaemonControlError as exc:
            errors.append(str(exc))
    assert len(started) == 1, (started, errors)
    assert len(errors) == attempts - 1
    for message in errors:
        assert "already running" in message or "lock" in message, message

    assert wait_until(lambda: len(daemon_processes(config_path)) == 1)
    running = running_metadata(config.daemon.state_dir)
    assert running is not None and running["pid"] == started[0][0]
    assert stop_daemon(config_path) == "stopped"
    assert wait_until(lambda: no_daemon_left(config_path))


def test_failed_startup_leaves_nothing_that_blocks_next_start(config_path: Path) -> None:
    config = load_config(config_path)
    held = DaemonLock(config.daemon.state_dir / "amphi.lock")
    held.acquire()
    try:
        with pytest.raises(DaemonControlError, match="lock"):
            start_daemon(config_path, timeout=20)
    finally:
        held.release()
    assert wait_until(lambda: no_daemon_left(config_path))
    assert read_metadata(config.daemon.state_dir) is None

    pid, _ = start_daemon(config_path)
    assert running_metadata(config.daemon.state_dir)["pid"] == pid  # type: ignore[index]
    assert stop_daemon(config_path) == "stopped"


def test_stop_cleans_up_metadata_and_stop_request(config_path: Path) -> None:
    config = load_config(config_path)
    state = config.daemon.state_dir
    start_daemon(config_path)
    assert stop_daemon(config_path) == "stopped"
    assert wait_until(lambda: no_daemon_left(config_path))
    remaining = {p.name for p in state.iterdir()}
    assert METADATA_NAME not in remaining
    assert STOP_NAME not in remaining
    assert remaining <= {"amphi.lock", "daemon.err.log"}, remaining


def test_recycled_pid_in_metadata_is_never_touched(spawn_child, config_path: Path) -> None:
    """Metadata naming a live unrelated process (PID reuse) is stale, not running."""
    config = load_config(config_path)
    child = spawn_child()
    real = psutil.Process(child.pid).create_time()
    write_metadata(
        config.daemon.state_dir, pid=child.pid, create_time=real - 60, config_path=config_path
    )
    assert running_metadata(config.daemon.state_dir) is None
    assert stop_daemon(config_path) == "stopped"
    assert child.poll() is None and not is_suspended(child.pid)

    pid, _ = start_daemon(config_path)
    assert pid != child.pid
    assert stop_daemon(config_path) == "stopped"
    assert child.poll() is None and not is_suspended(child.pid)


@pytest.mark.parametrize("dirname", ["dir with spaces", "ação ü ñ 测试"])
def test_cli_lifecycle_with_spaces_and_non_ascii_paths(tmp_path: Path, dirname: str) -> None:
    base = tmp_path / dirname
    base.mkdir()
    path = write_config(base, base_config())
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}

    def amphi(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "cli.main", *args, "--config", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=60,
        )

    try:
        started = amphi("start")
        assert started.returncode == 0, started.stdout + started.stderr
        assert amphi("start").returncode == 2
        status = amphi("status")
        assert status.returncode == 0 and "daemon: running" in status.stdout
        assert str(base) in status.stdout
        assert amphi("stop").returncode == 0
        assert "daemon: stopped" in amphi("status").stdout
    finally:
        stop_daemon(path)
    assert wait_until(lambda: no_daemon_left(path))


# --- Windows: real OS access checks ---------------------------------------------

# SIDs that Amphi's private DACL grants access to (current user added at runtime).
TRUSTED_BY_PRIVATE_DACL = {"S-1-5-18", "S-1-5-32-544", "S-1-3-4"}


def thread_token_facts() -> dict[str, object]:
    """Identity of the token the current thread runs with (impersonated or not).

    Returns the user SID and whether it is deny-only, the SIDs of enabled
    groups that are not deny-only, the held and enabled privileges, and whether the
    token is elevated. Read with GetTokenInformation, by SID, so it does not
    depend on the display language.
    """
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentThread.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.OpenThreadToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.BOOL,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
    advapi32.LookupPrivilegeNameW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]

    class SidAndAttributes(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    class Luid(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class LuidAndAttributes(ctypes.Structure):
        _fields_ = [("Luid", Luid), ("Attributes", wintypes.DWORD)]

    se_group_enabled = 0x4
    se_group_use_for_deny_only = 0x10
    se_privilege_enabled = 0x2
    token_query = 0x8
    error_no_token = 1008

    def sid_string(sid: int | None) -> str:
        text = ctypes.c_wchar_p()
        if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return str(text.value)
        finally:
            kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))

    def info(token: wintypes.HANDLE, klass: int) -> ctypes.Array[ctypes.c_char]:
        needed = wintypes.DWORD()
        advapi32.GetTokenInformation(token, klass, None, 0, ctypes.byref(needed))
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, klass, buffer, needed, ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        return buffer

    token = wintypes.HANDLE()
    impersonating = True
    if not advapi32.OpenThreadToken(kernel32.GetCurrentThread(), token_query, True, token):
        error = ctypes.get_last_error()
        if error != error_no_token:
            raise ctypes.WinError(error)
        impersonating = False
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), token_query, token):
            raise ctypes.WinError(ctypes.get_last_error())
    try:
        user = SidAndAttributes.from_buffer(info(token, 1))  # TokenUser
        groups_buffer = info(token, 2)  # TokenGroups
        count = wintypes.DWORD.from_buffer(groups_buffer).value
        offset = ctypes.sizeof(ctypes.c_void_p)  # GroupCount is padded to pointer size
        groups = (SidAndAttributes * count).from_buffer(groups_buffer, offset)
        enabled_groups = {
            sid_string(group.Sid)
            for group in groups
            if group.Attributes & se_group_enabled
            and not group.Attributes & se_group_use_for_deny_only
        }
        privileges_buffer = info(token, 3)  # TokenPrivileges
        privilege_count = wintypes.DWORD.from_buffer(privileges_buffer).value
        privileges = (LuidAndAttributes * privilege_count).from_buffer(
            privileges_buffer, ctypes.sizeof(wintypes.DWORD)
        )
        held_privileges = set()
        enabled_privileges = set()
        for privilege in privileges:
            size = wintypes.DWORD(64)
            name = ctypes.create_unicode_buffer(size.value)
            if not advapi32.LookupPrivilegeNameW(
                None, ctypes.byref(privilege.Luid), name, ctypes.byref(size)
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            held_privileges.add(name.value)
            if privilege.Attributes & se_privilege_enabled:
                enabled_privileges.add(name.value)
        elevated = bool(wintypes.DWORD.from_buffer(info(token, 20)).value)  # TokenElevation
        return {
            "impersonating": impersonating,
            "user": sid_string(user.Sid),
            "user_deny_only": bool(user.Attributes & se_group_use_for_deny_only),
            "enabled_groups": enabled_groups,
            "held_privileges": held_privileges,
            "enabled_privileges": enabled_privileges,
            "elevated": elevated,
        }
    finally:
        kernel32.CloseHandle(token)


def assert_not_trusted_by_private_dacl(facts: dict[str, object], user_sid: str) -> None:
    """The impersonated token must hold none of the principals the private DACL trusts.

    ``user_sid`` is resolved by the caller before impersonating: resolving it
    under the restricted token can fail (it may start a subprocess).
    """
    assert facts["impersonating"], facts
    assert facts["user"] == user_sid, facts
    assert facts["user_deny_only"], facts
    enabled_groups = facts["enabled_groups"]
    assert isinstance(enabled_groups, set)
    assert not enabled_groups & (TRUSTED_BY_PRIVATE_DACL | {user_sid}), facts
    # Only SeChangeNotifyPrivilege survives DISABLE_MAX_PRIVILEGE; it grants no
    # file access. Held privileges are checked, not just enabled ones: a held
    # SeBackup/SeRestore/SeDebug/SeTakeOwnership could be enabled at any time.
    assert facts["held_privileges"] <= {"SeChangeNotifyPrivilege"}, facts


@contextmanager
def impersonate_without_user_sid() -> Iterator[None]:
    """Impersonate a restricted copy of this token whose user SID is deny-only.

    The OS then evaluates file DACLs as it would for another standard user of
    this machine: groups such as Everyone, Users and Authenticated Users stay
    enabled; the current user's SID and the Administrators group no longer
    grant anything. This is a real
    access check, but not a second account.
    """
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]

    class SidAndAttributes(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    advapi32.CreateRestrictedToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(SidAndAttributes),
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.ImpersonateLoggedOnUser.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    token = wintypes.HANDLE()
    # TOKEN_ASSIGN_PRIMARY | TOKEN_DUPLICATE | TOKEN_IMPERSONATE | TOKEN_QUERY
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x1 | 0x2 | 0x4 | 0x8, token):
        raise ctypes.WinError(ctypes.get_last_error())
    needed = wintypes.DWORD()
    advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))  # TokenUser
    buffer = ctypes.create_string_buffer(needed.value)
    if not advapi32.GetTokenInformation(token, 1, buffer, needed, ctypes.byref(needed)):
        raise ctypes.WinError(ctypes.get_last_error())
    user = SidAndAttributes.from_buffer(buffer)
    # Administrators is deny-only too. On an elevated token (GitHub's Windows
    # runners: they hold SeDebugPrivilege, which only an elevated administrator
    # token has) the group is enabled, and the private DACL grants it full
    # access by design, so the impersonated principal would not be "another
    # standard user" and the denial under test could not happen.
    administrators = ctypes.c_void_p()
    advapi32.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    if not advapi32.ConvertStringSidToSidW("S-1-5-32-544", ctypes.byref(administrators)):
        raise ctypes.WinError(ctypes.get_last_error())
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    disable = (SidAndAttributes * 2)(
        SidAndAttributes(user.Sid, 0), SidAndAttributes(administrators.value, 0)
    )
    restricted = wintypes.HANDLE()
    disable_max_privilege = 0x1
    try:
        if not advapi32.CreateRestrictedToken(
            token, disable_max_privilege, 2, disable, 0, None, 0, None, ctypes.byref(restricted)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.LocalFree(administrators)
    from daemon.secure_fs import current_user_sid

    user_sid = current_user_sid()
    try:
        if not advapi32.ImpersonateLoggedOnUser(restricted):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            # Verify the identity actually in effect, not the one intended: an
            # unchecked mistake here would make every denial below meaningless.
            assert_not_trusted_by_private_dacl(thread_token_facts(), user_sid)
            yield
        finally:
            if not advapi32.RevertToSelf():
                raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(restricted)
        kernel32.CloseHandle(token)


@WINDOWS_ONLY
def test_restricted_principal_holds_no_principal_trusted_by_the_private_dacl() -> None:
    """Regression: on an elevated token (GitHub's Windows runners) Administrators
    was still enabled in the impersonated token, and the private DACL grants it
    full access by design, so the cross-principal test could not see a denial.
    The process token is reported in the message so CI logs show the elevation.
    """
    from daemon.secure_fs import current_user_sid

    process = thread_token_facts()
    assert not process["impersonating"]
    with impersonate_without_user_sid():
        impersonated = thread_token_facts()
    assert_not_trusted_by_private_dacl(impersonated, current_user_sid())
    assert thread_token_facts()["impersonating"] is False, "impersonation was not reverted"
    # The guard is not vacuous: this process's own token is trusted and fails it.
    with pytest.raises(AssertionError):
        assert_not_trusted_by_private_dacl({**process, "impersonating": True}, current_user_sid())
    privileges = process["enabled_privileges"]
    print(f"process token: elevated={process['elevated']}, privileges={privileges}")


@WINDOWS_ONLY
def test_state_files_are_denied_to_a_principal_without_the_user_sid(
    tmp_path: Path, config_path: Path
) -> None:
    config = load_config(config_path)
    state = config.daemon.state_dir
    # Control: a directory that grants Users read access stays readable, which
    # proves the impersonated principal can read files it is allowed to read.
    shared = tmp_path / "shared"
    shared.mkdir()
    subprocess.run(
        ["icacls", str(shared), "/grant", "*S-1-5-32-545:(OI)(CI)RX"],
        check=True,
        capture_output=True,
    )
    (shared / "readable.txt").write_text("ok", encoding="utf-8")

    pid, _ = start_daemon(config_path)
    protected = [
        state / "daemon.json",
        state / "amphi.lock",
        state / "daemon.err.log",
        config.logging.file,
    ]
    assert all(path.exists() for path in protected)
    outcomes: dict[str, str] = {}
    with impersonate_without_user_sid():
        outcomes["control"] = (shared / "readable.txt").read_text(encoding="utf-8")
        for path in protected:
            for mode in (os.O_RDONLY, os.O_WRONLY | os.O_APPEND):
                try:
                    os.close(os.open(path, mode))
                    outcomes[f"{path.name}:{mode}"] = "opened"
                except PermissionError:
                    outcomes[f"{path.name}:{mode}"] = "denied"
        for label, action in (
            ("list state dir", lambda: os.listdir(state)),
            ("create in state dir", lambda: os.close(os.open(state / "planted", os.O_CREAT))),
            ("delete metadata", lambda: os.remove(state / "daemon.json")),
            ("read via CLI code", lambda: read_metadata(state)),
        ):
            try:
                action()
                outcomes[label] = "allowed"
            except PermissionError:
                outcomes[label] = "denied"
    assert outcomes.pop("control") == "ok"
    assert set(outcomes.values()) == {"denied"}, outcomes
    # The owner still operates the daemon normally.
    running = running_metadata(state)
    assert running is not None and running["pid"] == pid
    assert stop_daemon(config_path) == "stopped"


def _deny_actions_on(pid: int) -> None:
    """Replace a test child's process DACL: the user keeps query rights only."""
    import ctypes
    from ctypes import wintypes

    from daemon.secure_fs import current_user_sid

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    ]
    advapi32.GetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL),
    ]
    advapi32.SetSecurityInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    advapi32.SetSecurityInfo.restype = wintypes.DWORD
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    write_dac = 0x00040000
    handle = kernel32.OpenProcess(write_dac, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    descriptor = ctypes.c_void_p()
    # PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE | READ_CONTROL, nothing else.
    sddl = f"D:P(A;;0x121000;;;{current_user_sid()})"
    try:
        if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(descriptor), None
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        present, defaulted = wintypes.BOOL(), wintypes.BOOL()
        dacl = ctypes.c_void_p()
        if not advapi32.GetSecurityDescriptorDacl(
            descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        se_kernel_object = 6
        info = 0x4 | 0x80000000  # DACL | PROTECTED_DACL
        error = advapi32.SetSecurityInfo(handle, se_kernel_object, info, None, None, dacl, None)
        if error:
            raise ctypes.WinError(error)
    finally:
        kernel32.LocalFree(descriptor)
        kernel32.CloseHandle(handle)


@contextmanager
def se_debug_privilege_disabled() -> Iterator[None]:
    """Disable SeDebugPrivilege in this process's token, then restore it exactly.

    psutil enables SeDebugPrivilege on import when the token holds it (elevated
    administrators, e.g. GitHub Actions Windows runners). With it enabled,
    OpenProcess ignores the target's DACL, so the OS denial this test needs
    cannot happen. Without the privilege in the token this does nothing.
    """
    import ctypes
    from ctypes import wintypes

    class Luid(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class LuidAndAttributes(ctypes.Structure):
        _fields_ = [("Luid", Luid), ("Attributes", wintypes.DWORD)]

    class TokenPrivileges(ctypes.Structure):
        _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", LuidAndAttributes * 1)]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.LookupPrivilegeValueW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.POINTER(Luid),
    ]
    advapi32.AdjustTokenPrivileges.argtypes = [
        wintypes.HANDLE,
        wintypes.BOOL,
        ctypes.POINTER(TokenPrivileges),
        wintypes.DWORD,
        ctypes.POINTER(TokenPrivileges),
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.AdjustTokenPrivileges.restype = wintypes.BOOL
    error_not_all_assigned = 1300

    token = wintypes.HANDLE()
    # TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x20 | 0x8, token):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        luid = Luid()
        if not advapi32.LookupPrivilegeValueW(None, "SeDebugPrivilege", ctypes.byref(luid)):
            raise ctypes.WinError(ctypes.get_last_error())
        disable = TokenPrivileges(1, (LuidAndAttributes * 1)(LuidAndAttributes(luid, 0)))
        previous = TokenPrivileges()
        size = wintypes.DWORD()
        ctypes.set_last_error(0)
        ok = advapi32.AdjustTokenPrivileges(
            token, False, disable, ctypes.sizeof(previous), previous, ctypes.byref(size)
        )
        error = ctypes.get_last_error()
        if not ok:
            raise ctypes.WinError(error)
        held = error != error_not_all_assigned
        try:
            yield
        finally:
            # Restore the privilege's original state (enabled or not), only if held.
            if held and previous.PrivilegeCount:
                if not advapi32.AdjustTokenPrivileges(token, False, previous, 0, None, None):
                    raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(token)


@WINDOWS_ONLY
@pytest.mark.parametrize("action", ["suspend", "kill"])
def test_real_os_access_denied_is_reported_and_audited(
    spawn_child, config_path: Path, action: str
) -> None:
    """The OS itself refuses the handle; Amphi reports and audits it, nothing happens."""
    import json

    child = spawn_child()
    _deny_actions_on(child.pid)
    config = load_config(config_path)
    with se_debug_privilege_disabled():
        with pytest.raises(AccessDeniedError, match="access denied"):
            isolate_process(child.pid, action, config=config, reason="test")
    assert child.poll() is None
    assert not is_suspended(child.pid)
    lines = config.logging.audit_path.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[-1])
    assert record["event"] == "containment_access_denied"
    assert record["result"] == "access_denied"
    assert record["target_pid"] == child.pid


@WINDOWS_ONLY
def test_real_system_processes_are_refused_without_acting() -> None:
    """Read-only: identity checks refuse SYSTEM and unreadable processes.

    ``read_identity`` only queries; no handle with suspend or terminate rights
    is opened, so no host process is affected.
    """
    checked = 0
    for proc in psutil.process_iter():
        if proc.pid <= 4:
            continue
        try:
            owner = proc.username()
        except psutil.AccessDenied:
            owner = None
        except psutil.Error:
            continue
        if owner is not None and not owner.upper().startswith("NT AUTHORITY\\"):
            continue
        try:
            read_identity(proc.pid, ProtectionPolicy.build())
        except (ProtectedProcessError, AccessDeniedError):
            checked += 1
            continue
        except psutil.NoSuchProcess:
            continue
        except Exception as exc:  # pragma: no cover - reported below
            if "does not exist" in str(exc):
                continue
            raise
        pytest.fail(f"service or unreadable process {proc.pid} ({owner}) was not refused")
    assert checked > 0
