"""Windows per-user boundary: SID authorization and the daemon's process DACL.

Two different layers are tested separately:

* Amphi's own ownership check (``AuthorizationError``), which must hold even
  when Windows would allow the action;
* the DACL on the daemon's process object, which must hold against a caller
  that does not use Amphi at all (``Stop-Process``).

The real two-account run is ``scripts/windows_cross_user_check.ps1``. Every
process acted on here is started by the test itself.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import psutil
import pytest

if sys.platform != "win32":
    pytest.skip("Windows-only API", allow_module_level=True)

import ctypes
from ctypes import wintypes

import daemon.platform.win_security as win_security
import daemon.platform.windows as windows
from cli.isolate import isolate_process
from cli.start import start_daemon, stop_daemon
from daemon.config import load_config
from daemon.platform import get_controller
from daemon.platform.base import (
    AccessDeniedError,
    AuthorizationError,
    ProtectedProcessError,
    ProtectionPolicy,
)
from daemon.platform.win_security import (
    effective_user_sid,
    private_process_creation,
    process_user_sid,
)
from tests.conftest import CHILD_PYTHON, is_suspended
from tests.test_runtime_robustness import impersonate_without_user_sid, set_process_dacl

SYSTEM_SID = "S-1-5-18"
ADMINISTRATORS_SID = "S-1-5-32-544"
OTHER_USER_SID = "S-1-5-21-1-2-3-1001"
FULL_ACCESS = 0x1FFFFF
TERMINATE, SUSPEND_RESUME, WRITE_DAC = 0x0001, 0x0800, 0x40000
VM_WRITE, CREATE_THREAD = 0x0020, 0x0002

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetCurrentThread.restype = wintypes.HANDLE
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
advapi32.ImpersonateAnonymousToken.argtypes = [wintypes.HANDLE]


def process_aces(pid: int) -> dict[str, int]:
    """{SID: access mask} of a process object's DACL. Every ACE must be an allow ACE."""
    script = (
        "$s = Add-Type -PassThru -Name N -Namespace AmphiTest -MemberDefinition '"
        '[DllImport("kernel32.dll", SetLastError=true)] public static extern IntPtr '
        "OpenProcess(uint a, bool i, int p);"
        '[DllImport("advapi32.dll", SetLastError=true)] public static extern bool '
        "GetKernelObjectSecurity(IntPtr h, int i, byte[] b, int n, out int r);';"
        f"$h = $s::OpenProcess(0x20000, $false, {pid});"
        "if ($h -eq [IntPtr]::Zero) { throw 'OpenProcess(READ_CONTROL) failed' };"
        "$n = 0; [void]$s::GetKernelObjectSecurity($h, 4, $null, 0, [ref]$n);"
        "$b = New-Object byte[] $n;"
        "if (-not $s::GetKernelObjectSecurity($h, 4, $b, $n, [ref]$n)) { throw 'read failed' };"
        "$d = New-Object Security.AccessControl.RawSecurityDescriptor($b, 0);"
        "if ($null -eq $d.DiscretionaryAcl) { throw 'NULL DACL' };"
        "$d.DiscretionaryAcl | ForEach-Object { "
        '"$($_.AceType) $($_.SecurityIdentifier.Value) $($_.AccessMask)" }'
    )
    from tests.test_permissions import windows_powershell

    aces: dict[str, int] = {}
    for line in windows_powershell(script).splitlines():
        kind, sid, mask = line.split()
        assert kind == "AccessAllowed", line
        aces[sid] = aces.get(sid, 0) | (int(mask) & 0xFFFFFFFF)
    return aces


def expected_aces() -> dict[str, int]:
    return dict.fromkeys((effective_user_sid(), SYSTEM_SID, ADMINISTRATORS_SID), FULL_ACCESS)


def can_open(pid: int, access: int) -> bool:
    handle = kernel32.OpenProcess(access, False, pid)
    if handle:
        kernel32.CloseHandle(handle)
        return True
    error = ctypes.get_last_error()
    assert error == 5, f"OpenProcess failed for another reason: {ctypes.WinError(error)}"
    return False


def logon_sid() -> str | None:
    # "whoami /groups" leaves this SID out.
    result = subprocess.run(["whoami", "/logonid"], capture_output=True, text=True)
    sid = result.stdout.strip()
    return sid if result.returncode == 0 and sid.startswith("S-1-5-5-") else None


def audit_records(config_file: Path) -> list[dict[str, object]]:
    path = load_config(config_file).logging.audit_path
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


@pytest.fixture
def windows_default_dacl() -> Iterator[None]:
    """Give this process the default DACL that Windows gives an interactive logon.

    Without this the tests below could pass by accident: Git Bash replaces the
    default DACL with one that has no logon session entry, and pytest inherits it.
    """
    broad = logon_sid() or "WD"  # Everyone, if this token has no logon session SID
    sddl = f"D:(A;;GA;;;{effective_user_sid()})(A;;GA;;;SY)(A;;GRGX;;;{broad})"
    descriptor, acl = ctypes.c_void_p(), ctypes.c_void_p()
    flag = wintypes.BOOL()
    api = win_security._advapi32
    assert api.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, 1, ctypes.byref(descriptor), None
    )
    assert api.GetSecurityDescriptorDacl(
        descriptor, ctypes.byref(flag), ctypes.byref(acl), ctypes.byref(flag)
    )
    # TOKEN_QUERY | TOKEN_ADJUST_DEFAULT; information class 6 is TokenDefaultDacl
    with win_security._process_token(kernel32.GetCurrentProcess(), 0x88) as token:
        previous = win_security._token_information(token, 6)
        win_security._set_default_dacl(token, acl)
        try:
            yield
        finally:
            win_security._set_default_dacl(token, ctypes.c_void_p.from_buffer(previous))
            win_security._kernel32.LocalFree(descriptor)


# --- identities come from tokens ---------------------------------------------------


def test_sids_come_from_the_tokens(spawn_child) -> None:
    from daemon.secure_fs import current_user_sid

    assert effective_user_sid() == current_user_sid()  # whoami: an independent source
    child = spawn_child()
    handle = kernel32.OpenProcess(0x1000, False, child.pid)
    try:
        assert process_user_sid(handle) == current_user_sid()
    finally:
        kernel32.CloseHandle(handle)


def test_effective_sid_follows_thread_impersonation() -> None:
    """The actor is whoever Windows checks: the thread token when impersonating."""
    before = effective_user_sid()
    assert advapi32.ImpersonateAnonymousToken(kernel32.GetCurrentThread())
    try:
        impersonated = effective_user_sid()
    finally:
        assert advapi32.RevertToSelf()
    assert impersonated == "S-1-5-7"  # ANONYMOUS LOGON
    assert effective_user_sid() == before


# --- Amphi's ownership policy ---------------------------------------------------------


@pytest.mark.parametrize("action", ["suspend", "resume", "kill"])
@pytest.mark.parametrize("dry_run", [False, True])
def test_other_users_process_is_denied_and_audited(
    spawn_child, config_file: Path, monkeypatch: pytest.MonkeyPatch, action: str, dry_run: bool
) -> None:
    """Windows would allow this (same account); only Amphi's SID check refuses it."""
    child = spawn_child()
    owner = effective_user_sid()
    monkeypatch.setattr(windows, "effective_user_sid", lambda: OTHER_USER_SID)
    with pytest.raises(AuthorizationError, match="belongs to another user"):
        isolate_process(
            child.pid, action, config=load_config(config_file), reason="t", dry_run=dry_run
        )
    assert child.poll() is None
    assert not is_suspended(child.pid)
    record = audit_records(config_file)[-1]
    assert record["event"] == "containment_access_denied"
    assert record["result"] == "access_denied"
    assert record["denied_by"] == "amphi"
    assert record["requested_action"] == action
    assert record["target_pid"] == child.pid
    assert record["target_owner_sid"] == owner


@pytest.mark.parametrize("unknown", ["actor", "target"])
def test_undetermined_sid_fails_closed(
    spawn_child, config_file: Path, monkeypatch: pytest.MonkeyPatch, unknown: str
) -> None:
    def fail(*_args: object) -> str:
        raise OSError("token unavailable")

    child = spawn_child()
    name = "effective_user_sid" if unknown == "actor" else "process_user_sid"
    monkeypatch.setattr(windows, name, fail)
    with pytest.raises(AuthorizationError, match="cannot be determined"):
        isolate_process(child.pid, "kill", config=load_config(config_file), reason="t")
    assert child.poll() is None
    assert audit_records(config_file)[-1]["event"] == "containment_access_denied"


@pytest.mark.parametrize("action", ["suspend", "resume", "terminate"])
def test_owner_is_checked_again_on_the_handle_used_for_the_action(
    spawn_child, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    """An identity approved earlier does not authorize the action by itself."""
    child = spawn_child()
    ctl = get_controller(ProtectionPolicy.build())
    identity = ctl.read(child.pid)
    checked: list[int] = []
    used: list[int] = []

    def other_owner(handle: int) -> str:
        checked.append(handle)
        return OTHER_USER_SID

    monkeypatch.setattr(windows, "process_user_sid", other_owner)
    monkeypatch.setattr(ctl._api, "act", lambda handle, *_: used.append(handle))
    with pytest.raises(AuthorizationError):
        getattr(ctl, action)(identity)
    assert len(checked) == 1 and used == []
    monkeypatch.setattr(windows, "process_user_sid", lambda h: checked.append(h) or identity_sid)
    identity_sid = effective_user_sid()
    getattr(ctl, action)(identity)
    assert used == checked[1:], "the owner must be read from the handle that acts"


@pytest.mark.parametrize("sid", ["S-1-5-18", "S-1-5-19", "S-1-5-20"])
def test_service_accounts_are_protected_by_sid(
    spawn_child, monkeypatch: pytest.MonkeyPatch, sid: str
) -> None:
    """Account names are localized ("AUTORIDADE NT\\SISTEMA"); SIDs are not."""
    child = spawn_child()
    monkeypatch.setattr(windows, "process_user_sid", lambda _handle: sid)
    monkeypatch.setattr(windows, "effective_user_sid", lambda: sid)
    with pytest.raises(ProtectedProcessError, match="service account"):
        get_controller(ProtectionPolicy.build()).read(child.pid)


def test_os_denial_is_reported_as_an_os_denial(spawn_child, config_file: Path) -> None:
    from tests.test_runtime_robustness import se_debug_privilege_disabled

    child = spawn_child()
    set_process_dacl(child.pid, f"D:P(A;;0x121000;;;{effective_user_sid()})")
    with se_debug_privilege_disabled(), pytest.raises(AccessDeniedError) as caught:
        isolate_process(child.pid, "kill", config=load_config(config_file), reason="t")
    assert not isinstance(caught.value, AuthorizationError)
    assert audit_records(config_file)[-1]["denied_by"] == "operating_system"


# --- the daemon's process object ---------------------------------------------------------


@pytest.mark.slow
@pytest.mark.usefixtures("windows_default_dacl")
def test_daemon_and_launcher_dacl_grant_only_user_system_administrators(
    config_file: Path,
) -> None:
    pid, _ = start_daemon(config_file)
    try:
        # In a venv the launched python.exe runs the real interpreter as its child.
        tree = [psutil.Process(pid)]
        parent = tree[0].parent()
        if parent is not None and "daemon.run" in parent.cmdline():
            tree.append(parent)
        for proc in tree:
            assert process_aces(proc.pid) == expected_aces(), proc
    finally:
        assert stop_daemon(config_file) == "stopped"


@pytest.mark.slow
@pytest.mark.usefixtures("windows_default_dacl")
def test_daemon_run_directly_protects_itself(config_file: Path) -> None:
    from daemon.state import running_metadata
    from tests.conftest import wait_until

    state = load_config(config_file).daemon.state_dir
    proc = subprocess.Popen([CHILD_PYTHON, "-c", ""])  # warm the interpreter cache
    proc.wait(timeout=30)
    proc = subprocess.Popen(
        [sys.executable, "-m", "daemon.run", "--config", str(config_file)],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        assert wait_until(lambda: running_metadata(state) is not None, timeout=30)
        metadata = running_metadata(state)
        assert metadata is not None
        assert process_aces(int(metadata["pid"])) == expected_aces()
    finally:
        stop_daemon(config_file)
        proc.wait(timeout=30)


@pytest.mark.usefixtures("windows_default_dacl")
def test_dacl_is_in_place_before_the_child_runs() -> None:
    """Applied at creation: a process that has not executed anything already has it."""
    create_suspended = 0x4
    with private_process_creation():
        proc = subprocess.Popen(
            [CHILD_PYTHON, "-c", "import time; time.sleep(60)"], creationflags=create_suspended
        )
    try:
        assert process_aces(proc.pid) == expected_aces()
    finally:
        proc.kill()
        proc.wait(timeout=10)


@pytest.mark.usefixtures("windows_default_dacl")
def test_default_dacl_is_restored_even_with_concurrent_launches(spawn_child) -> None:
    before = process_aces(spawn_child().pid)
    assert before != expected_aces(), "control: the default DACL is broader"
    barrier = threading.Barrier(4)
    launched: list[subprocess.Popen[bytes]] = []

    def launch() -> None:
        barrier.wait(timeout=10)
        with private_process_creation():
            launched.append(subprocess.Popen([CHILD_PYTHON, "-c", "import time; time.sleep(60)"]))

    threads = [threading.Thread(target=launch) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    try:
        assert len(launched) == 4
        for proc in launched:
            assert process_aces(proc.pid) == expected_aces()
    finally:
        for proc in launched:
            proc.kill()
            proc.wait(timeout=10)
    assert process_aces(spawn_child().pid) == before


@pytest.mark.slow
@pytest.mark.usefixtures("windows_default_dacl")
def test_principal_sharing_the_logon_session_cannot_control_the_daemon(
    spawn_child, config_file: Path
) -> None:
    """Reproduces the cross-user failure with a real OS access check.

    By default Windows grants the logon session SID 0x121411 on every process:
    that includes PROCESS_TERMINATE but not PROCESS_SUSPEND_RESUME. A principal
    that is not the owner but holds that SID could therefore kill, not suspend.
    """
    logon = logon_sid()
    if logon is None:
        pytest.skip("this token has no logon session SID")
    control = spawn_child()  # an ordinary child, with the default DACL Windows applies
    assert process_aces(control.pid)[logon] == 0x121411
    pid, _ = start_daemon(config_file)
    try:
        with impersonate_without_user_sid():
            default_terminate = can_open(control.pid, TERMINATE)
            default_suspend = can_open(control.pid, SUSPEND_RESUME)
            daemon_rights = {
                access: can_open(pid, access)
                for access in (TERMINATE, SUSPEND_RESUME, WRITE_DAC, VM_WRITE, CREATE_THREAD)
            }
        assert default_terminate, "control: the default DACL lets this principal terminate"
        assert not default_suspend, "control: but not suspend"
        assert not any(daemon_rights.values()), daemon_rights
        assert psutil.pid_exists(pid)
    finally:
        assert stop_daemon(config_file) == "stopped"
