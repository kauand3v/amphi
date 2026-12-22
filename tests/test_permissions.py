"""Least-privilege permissions for state, lock and log files.

POSIX tests check real mode bits and real symlinks. Windows tests check the
real DACL with icacls and a real directory junction. Each group is skipped on
the other platform because the permission model is different there.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from cli.isolate import isolate_process
from cli.start import start_daemon, stop_daemon
from daemon.config import load_config
from daemon.secure_fs import InsecurePathError, ensure_private_dir, open_private_file
from daemon.state import DaemonLock

POSIX_ONLY = pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX mode bits and O_NOFOLLOW do not apply on Windows; Windows ACL tests cover it",
)
WINDOWS_ONLY = pytest.mark.skipif(
    sys.platform != "win32", reason="Windows DACL semantics; POSIX mode tests cover other systems"
)


def mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


# --- POSIX ---------------------------------------------------------------------


@POSIX_ONLY
@pytest.mark.slow
def test_real_daemon_state_and_log_modes(config_file: Path) -> None:
    config = load_config(config_file)
    state = config.daemon.state_dir
    start_daemon(config_file)
    try:
        assert mode(state) == 0o700
        assert mode(state / "daemon.json") == 0o600
        assert mode(state / "amphi.lock") == 0o600
        assert mode(state / "daemon.err.log") == 0o600
        assert mode(config.logging.file.parent) == 0o700
        assert mode(config.logging.file) == 0o600
    finally:
        stop_daemon(config_file)
    assert mode(state / "amphi.lock") == 0o600
    assert mode(state / "daemon.err.log") == 0o600


@POSIX_ONLY
def test_modes_do_not_depend_on_umask(tmp_path: Path) -> None:
    old = os.umask(0)
    try:
        ensure_private_dir(tmp_path / "state")
        os.close(open_private_file(tmp_path / "state" / "f", os.O_WRONLY))
    finally:
        os.umask(old)
    assert mode(tmp_path / "state") == 0o700
    assert mode(tmp_path / "state" / "f") == 0o600


@POSIX_ONLY
def test_existing_insecure_file_is_tightened(tmp_path: Path) -> None:
    lock = tmp_path / "amphi.lock"
    lock.write_bytes(b"\0")
    os.chmod(lock, 0o666)
    DaemonLock(lock).acquire()
    assert mode(lock) == 0o600


@POSIX_ONLY
@pytest.mark.parametrize("name", ["amphi.lock", "daemon.err.log", "amphi.jsonl"])
def test_symlink_at_state_file_is_refused(tmp_path: Path, name: str) -> None:
    victim = tmp_path / "victim"
    victim.write_text("untouched", encoding="utf-8")
    os.chmod(victim, 0o644)
    (tmp_path / name).symlink_to(victim)
    with pytest.raises(InsecurePathError, match="symbolic link"):
        open_private_file(tmp_path / name, os.O_WRONLY | os.O_APPEND)
    assert victim.read_text(encoding="utf-8") == "untouched"
    assert mode(victim) == 0o644


@POSIX_ONLY
def test_symlinked_state_dir_is_refused(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir(mode=0o700)
    (tmp_path / "state").symlink_to(tmp_path / "real")
    with pytest.raises(InsecurePathError, match="symbolic link"):
        ensure_private_dir(tmp_path / "state")


@POSIX_ONLY
@pytest.mark.parametrize("bits", [0o777, 0o770, 0o1777])
def test_group_or_world_writable_dir_is_refused(tmp_path: Path, bits: int) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    os.chmod(shared, bits)
    with pytest.raises(InsecurePathError, match="writable by group or others"):
        ensure_private_dir(shared)
    assert mode(shared) == bits  # not silently changed


@POSIX_ONLY
def test_existing_readonly_shared_dir_is_accepted_unchanged(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    os.chmod(logs, 0o755)
    ensure_private_dir(logs)
    assert mode(logs) == 0o755
    os.close(open_private_file(logs / "amphi.jsonl", os.O_WRONLY))
    assert mode(logs / "amphi.jsonl") == 0o600


@POSIX_ONLY
@pytest.mark.skipif(
    sys.platform != "win32" and os.geteuid() != 0,
    reason="creating a file owned by another user needs root",
)
def test_file_owned_by_another_user_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "amphi.lock"
    path.write_bytes(b"\0")
    os.chown(path, 65534, 65534)
    with pytest.raises(InsecurePathError, match="owned by uid"):
        open_private_file(path, os.O_RDWR)


@POSIX_ONLY
def test_audit_log_is_private(spawn_child, config_file: Path) -> None:
    config = load_config(config_file)
    child = spawn_child()
    isolate_process(child.pid, "suspend", config=config, reason="t", dry_run=True)
    assert mode(config.logging.audit_path) == 0o600


# --- Windows -------------------------------------------------------------------

# Principals allowed on Amphi's private directories and files: the current user,
# SYSTEM, Administrators and OWNER RIGHTS (S-1-3-4, i.e. the owner, who is the
# current user). Compared by SID so the test works on localized Windows.
SYSTEM_SID = "S-1-5-18"
ADMINISTRATORS_SID = "S-1-5-32-544"
OWNER_RIGHTS_SID = "S-1-3-4"
BROAD_SIDS = {"S-1-1-0", "S-1-5-32-545", "S-1-5-11", "S-1-5-4", "S-1-2-0"}


def windows_powershell(script: str) -> str:
    """Run a Windows PowerShell 5.1 script and return its stdout; any error fails.

    PSModulePath is removed from the child's environment. When pytest runs under
    PowerShell 7 (the default ``pwsh`` shell of GitHub's Windows runners), the
    inherited PSModulePath lists PowerShell 7 modules first; Windows PowerShell
    then fails to load Microsoft.PowerShell.Security, so Get-Acl and Set-Acl do
    not exist, stdout is empty and, without these checks, the exit code can be 0.
    Without PSModulePath, Windows PowerShell builds its own default module path.
    """
    env = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "$ErrorActionPreference = 'Stop'; " + script,
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0 or result.stderr.strip():
        raise AssertionError(
            f"Windows PowerShell failed (exit {result.returncode}): {result.stderr.strip()}"
        )
    return result.stdout


def acl(path: Path) -> tuple[bool, set[str]]:
    """(inheritance protected, set of SIDs with an allow ACE) via Get-Acl."""
    script = (
        f"$a = Get-Acl -LiteralPath '{path}'; "
        "$a.AreAccessRulesProtected; "
        "$a.Access | ForEach-Object { "
        "$_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value }"
    )
    out = windows_powershell(script).split()
    assert out, f"Get-Acl printed nothing for {path}"
    return out[0] == "True", set(out[1:])


def allowed_sids() -> set[str]:
    from daemon.secure_fs import current_user_sid

    return {current_user_sid(), SYSTEM_SID, ADMINISTRATORS_SID, OWNER_RIGHTS_SID}


def icacls(path: Path) -> str:
    out = subprocess.run(["icacls", str(path)], capture_output=True, text=True, check=True)
    return out.stdout


@WINDOWS_ONLY
def test_new_dir_gets_private_dacl(tmp_path: Path) -> None:
    from daemon.secure_fs import current_user_sid

    state = tmp_path / "state"
    ensure_private_dir(state)
    protected, sids = acl(state)
    assert protected, "inherited ACEs from the parent must be removed"
    assert sids <= allowed_sids(), sids
    assert {current_user_sid(), SYSTEM_SID, ADMINISTRATORS_SID} <= sids
    assert not sids & BROAD_SIDS


@WINDOWS_ONLY
@pytest.mark.slow
def test_real_daemon_files_inherit_private_dacl(config_file: Path) -> None:
    config = load_config(config_file)
    start_daemon(config_file)
    try:
        files = [
            config.daemon.state_dir / "daemon.json",
            config.daemon.state_dir / "amphi.lock",
            config.daemon.state_dir / "daemon.err.log",
            config.logging.file,
        ]
        for path in files:
            _protected, sids = acl(path)
            assert sids <= allowed_sids(), (path, sids)
            assert not sids & BROAD_SIDS, (path, sids)
    finally:
        stop_daemon(config_file)


@WINDOWS_ONLY
def test_existing_dir_acl_is_not_changed(tmp_path: Path) -> None:
    existing = tmp_path / "existing"
    existing.mkdir()
    before = icacls(existing)
    ensure_private_dir(existing)
    assert icacls(existing) == before


@WINDOWS_ONLY
def test_junction_state_dir_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "state"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True
    )
    with pytest.raises(InsecurePathError):
        ensure_private_dir(link)


def grant(path: Path, ace: str) -> None:
    subprocess.run(["icacls", str(path), "/grant", ace], check=True, capture_output=True)


@WINDOWS_ONLY
@pytest.mark.parametrize(
    "ace",
    [
        "*S-1-1-0:(OI)(CI)M",  # Everyone: modify
        "*S-1-5-32-545:(OI)(CI)RX",  # Users: read (files would inherit it)
        "*S-1-5-11:(OI)(CI)W",  # Authenticated Users: write
    ],
)
def test_existing_dir_granting_others_is_refused_and_unchanged(tmp_path: Path, ace: str) -> None:
    """Files inherit the directory DACL, so a broad existing directory is refused."""
    existing = tmp_path / "shared"
    existing.mkdir()
    grant(existing, ace)
    before = icacls(existing)
    with pytest.raises(InsecurePathError, match="also grants access"):
        ensure_private_dir(existing)
    assert icacls(existing) == before
    assert list(existing.iterdir()) == []


@WINDOWS_ONLY
@pytest.mark.slow
def test_daemon_refuses_broad_existing_state_dir(tmp_path: Path) -> None:
    from cli.start import DaemonControlError
    from tests.conftest import base_config, write_config

    config_path = write_config(tmp_path, base_config())
    state = load_config(config_path).daemon.state_dir
    state.mkdir()
    grant(state, "*S-1-1-0:(OI)(CI)F")
    with pytest.raises((InsecurePathError, DaemonControlError)):
        start_daemon(config_path)
    assert list(state.iterdir()) == []


@WINDOWS_ONLY
def test_existing_dir_with_null_dacl_is_refused(tmp_path: Path) -> None:
    existing = tmp_path / "open"
    existing.mkdir()
    script = (
        f"$a = Get-Acl -LiteralPath '{existing}'; "
        "$a.SetSecurityDescriptorSddlForm('D:NO_ACCESS_CONTROL'); "
        f"Set-Acl -LiteralPath '{existing}' -AclObject $a; "
        "$raw = New-Object Security.AccessControl.RawSecurityDescriptor("
        f"(Get-Acl -LiteralPath '{existing}').GetSecurityDescriptorBinaryForm(), 0); "
        "if ($null -eq $raw.DiscretionaryAcl) { 'NULL' } "
        "else { 'ACEs=' + $raw.DiscretionaryAcl.Count }"
    )
    # Confirm the directory really has no DACL (everyone gets full control),
    # not an empty DACL (which would deny everyone), before checking Amphi.
    assert windows_powershell(script).strip() == "NULL"
    with pytest.raises(InsecurePathError, match="no DACL"):
        ensure_private_dir(existing)


@WINDOWS_ONLY
def test_acl_helpers_ignore_an_inherited_powershell_7_module_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: under pwsh, Get-Acl failed to load and acl() saw empty output."""
    from daemon.secure_fs import current_user_sid

    module = tmp_path / "modules" / "Microsoft.PowerShell.Security"
    module.mkdir(parents=True)
    # Stands in for PowerShell 7's copy of the module, which Windows PowerShell cannot load.
    (module / "Microsoft.PowerShell.Security.psd1").write_text(
        "@{ ModuleVersion = '7.0.0.0'; CompatiblePSEditions = @('Core'); "
        "PowerShellVersion = '7.4'; GUID = 'a94c8c7e-9810-47c0-b8af-65089c13a35a'; "
        "CmdletsToExport = @('Get-Acl', 'Set-Acl') }",
        encoding="utf-8",
    )
    monkeypatch.setenv("PSModulePath", str(tmp_path / "modules"))
    state = tmp_path / "state"
    ensure_private_dir(state)
    protected, sids = acl(state)
    assert protected
    assert current_user_sid() in sids


@WINDOWS_ONLY
def test_windows_powershell_helper_reports_errors() -> None:
    """A failing helper script must fail the test, not return empty output."""
    with pytest.raises(AssertionError, match="Windows PowerShell failed"):
        windows_powershell("Get-Acl -LiteralPath 'C:\\amphi-test-path-that-does-not-exist'")


@WINDOWS_ONLY
def test_inherit_only_creator_owner_is_accepted(tmp_path: Path) -> None:
    existing = tmp_path / "creator"
    existing.mkdir()
    grant(existing, "*S-1-3-0:(OI)(CI)(IO)F")
    ensure_private_dir(existing)


@WINDOWS_ONLY
def test_existing_file_granting_others_is_refused(tmp_path: Path) -> None:
    state = tmp_path / "state"
    ensure_private_dir(state)
    target = state / "daemon.err.log"
    target.write_bytes(b"")
    grant(target, "*S-1-1-0:R")
    with pytest.raises(InsecurePathError, match="also grants access"):
        open_private_file(target, os.O_WRONLY | os.O_APPEND)


@POSIX_ONLY
@pytest.mark.skipif(
    sys.platform != "win32" and os.geteuid() == 0,
    reason="root bypasses file permission checks, so the denial cannot be observed",
)
def test_unreadable_metadata_is_an_error_not_stopped(tmp_path: Path) -> None:
    from daemon.state import read_metadata, write_metadata

    write_metadata(tmp_path, pid=os.getpid(), create_time=1.0, config_path=tmp_path)
    os.chmod(tmp_path / "daemon.json", 0)
    try:
        with pytest.raises(PermissionError):
            read_metadata(tmp_path)
    finally:
        os.chmod(tmp_path / "daemon.json", 0o600)
