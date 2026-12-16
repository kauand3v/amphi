"""Process identity, protection and containment.

Destructive actions only target dedicated child processes started by the
``spawn_child`` fixture. Nothing here signals a system service or an
arbitrary host process.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
from pathlib import Path

import psutil
import pytest

from cli.isolate import isolate_process
from daemon.config import ContainmentSettings, load_config, normalize_executable
from daemon.platform import get_controller
from daemon.platform.base import (
    AccessDeniedError,
    ContainmentError,
    ProcessIdentity,
    ProtectedProcessError,
    ProtectionPolicy,
    assert_actionable,
    read_identity,
)
from daemon.platform.windows import filetime_to_epoch
from tests.conftest import is_suspended, wait_until

SUPPORTED = sys.platform == "win32" or sys.platform.startswith("linux")
pytestmark = pytest.mark.skipif(not SUPPORTED, reason="containment supports Linux and Windows")


def policy(**kwargs: object) -> ProtectionPolicy:
    return ProtectionPolicy.build(**kwargs)  # type: ignore[arg-type]


def audit_records(config_file: Path) -> list[dict[str, object]]:
    path = load_config(config_file).logging.audit_path
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# --- identity and PID reuse --------------------------------------------------


def test_pid_reuse_simulation_refuses_action(spawn_child) -> None:
    child = spawn_child()
    ctl = get_controller(policy())
    real = ctl.read(child.pid)
    reused = dataclasses.replace(real, create_time=real.create_time - 3600)
    with pytest.raises(ContainmentError, match="changed"):
        ctl.suspend(reused)
    assert not is_suspended(child.pid)


def test_name_mismatch_refuses_action(spawn_child) -> None:
    child = spawn_child()
    ctl = get_controller(policy())
    other = dataclasses.replace(ctl.read(child.pid), name="something-else.exe")
    with pytest.raises(ContainmentError):
        ctl.terminate(other)
    assert child.poll() is None


def test_nonexistent_process(spawn_child) -> None:
    child = spawn_child()
    pid = child.pid
    child.kill()
    child.wait(timeout=10)
    if psutil.pid_exists(pid):
        pytest.skip("PID was reused immediately")
    with pytest.raises(ContainmentError, match="does not exist"):
        get_controller(policy()).read(pid)


def test_process_exiting_between_read_and_action(spawn_child) -> None:
    child = spawn_child()
    ctl = get_controller(policy())
    identity = ctl.read(child.pid)
    child.kill()
    child.wait(timeout=10)
    with pytest.raises(ContainmentError):
        ctl.suspend(identity)


# --- protection ----------------------------------------------------------------


@pytest.mark.parametrize("pid", [0, -1])
def test_invalid_pids_rejected(pid: int) -> None:
    with pytest.raises(ContainmentError):
        read_identity(pid, policy())


def test_system_pid_protected() -> None:
    pid = 4 if sys.platform == "win32" else 1
    with pytest.raises(ProtectedProcessError):
        read_identity(pid, policy())


def test_protected_name_from_config(spawn_child) -> None:
    child = spawn_child()
    name = psutil.Process(child.pid).name()
    settings = ContainmentSettings(protected_names=(name.lower(),))
    with pytest.raises(ProtectedProcessError, match="protected process"):
        read_identity(child.pid, policy(settings=settings))


def test_protected_executable_from_config(spawn_child) -> None:
    child = spawn_child()
    exe = psutil.Process(child.pid).exe()
    settings = ContainmentSettings(protected_executables=(normalize_executable(exe),))
    with pytest.raises(ProtectedProcessError, match="protected executable"):
        read_identity(child.pid, policy(settings=settings))


def test_cli_process_and_ancestors_are_protected() -> None:
    p = policy()
    with pytest.raises(ProtectedProcessError, match="Amphi"):
        read_identity(os.getpid(), p)
    parent = psutil.Process().parent()
    if parent is not None and parent.pid > 4:
        with pytest.raises(ProtectedProcessError):
            read_identity(parent.pid, p)


def test_daemon_self_protection(spawn_child) -> None:
    """The recorded daemon (PID + create_time) can never be targeted."""
    child = spawn_child()
    proc = psutil.Process(child.pid)
    p = policy(daemon_identity=(child.pid, proc.create_time()))
    ctl = get_controller(p)
    with pytest.raises(ProtectedProcessError, match="daemon"):
        ctl.read(child.pid)
    # Even with a pre-built identity, the action re-checks the policy.
    identity = get_controller(policy()).read(child.pid)
    with pytest.raises(ProtectedProcessError):
        ctl.suspend(identity)
    assert not is_suspended(child.pid)


def test_any_process_running_the_daemon_module_is_protected(spawn_child) -> None:
    child = spawn_child("daemon.run", "--config", "amphi.yaml")
    with pytest.raises(ProtectedProcessError, match="Amphi daemon"):
        read_identity(child.pid, policy())


def test_daemon_cannot_be_suspended_via_isolate(spawn_child, config_file: Path) -> None:
    """Uses daemon PID metadata, exactly as the CLI does."""
    from daemon.state import write_metadata

    child = spawn_child()
    config = load_config(config_file)
    write_metadata(
        config.daemon.state_dir,
        pid=child.pid,
        create_time=psutil.Process(child.pid).create_time(),
        config_path=config_file,
    )
    with pytest.raises(ProtectedProcessError):
        isolate_process(child.pid, "suspend", config=config, reason="test")
    assert not is_suspended(child.pid)
    assert audit_records(config_file)[-1]["result"] == "refused"


def test_windows_service_accounts_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    for user in ("NT AUTHORITY\\SYSTEM", "NT AUTHORITY\\LOCAL SERVICE", None):
        identity = ProcessIdentity(pid=5000, name="x.exe", create_time=1.0, username=user)
        with pytest.raises(ProtectedProcessError):
            assert_actionable(identity, ProtectionPolicy())


def test_linux_kernel_threads_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    identity = ProcessIdentity(pid=50, name="kworker/0:1", create_time=1.0, ppid=2)
    with pytest.raises(ProtectedProcessError, match="kernel thread"):
        assert_actionable(identity, ProtectionPolicy())


def test_access_denied_is_reported(
    monkeypatch: pytest.MonkeyPatch, spawn_child, config_file: Path
) -> None:
    import daemon.platform.base as base

    child = spawn_child()
    real_snapshot = base.snapshot_identity

    def deny(proc: psutil.Process) -> ProcessIdentity:
        if proc.pid == child.pid:
            raise psutil.AccessDenied(proc.pid)
        return real_snapshot(proc)

    monkeypatch.setattr(base, "snapshot_identity", deny)
    with pytest.raises(AccessDeniedError):
        isolate_process(child.pid, "suspend", config=load_config(config_file), reason="test")
    record = audit_records(config_file)[-1]
    assert record["event"] == "containment_access_denied"
    assert record["result"] == "access_denied"
    assert not is_suspended(child.pid)


# --- real actions on a dedicated child ----------------------------------------


def test_suspend_and_resume_child(spawn_child, config_file: Path) -> None:
    child = spawn_child()
    config = load_config(config_file)
    isolate_process(child.pid, "suspend", config=config, reason="test suspend")
    assert wait_until(lambda: is_suspended(child.pid))
    isolate_process(child.pid, "resume", config=config, reason="test resume")
    assert wait_until(lambda: not is_suspended(child.pid))


def test_kill_child(spawn_child, config_file: Path) -> None:
    child = spawn_child()
    isolate_process(child.pid, "kill", config=load_config(config_file), reason="test kill")
    child.wait(timeout=10)
    assert child.returncode is not None


def test_dry_run_does_not_act(spawn_child, config_file: Path) -> None:
    child = spawn_child()
    result = isolate_process(
        child.pid, "kill", config=load_config(config_file), reason="t", dry_run=True
    )
    assert result.dry_run
    assert child.poll() is None
    assert audit_records(config_file)[-1]["event"] == "containment_dry_run"


# --- audit trail ---------------------------------------------------------------


def test_audit_records_contain_required_fields(spawn_child, config_file: Path) -> None:
    child = spawn_child()
    result = isolate_process(
        child.pid, "suspend", config=load_config(config_file), reason="incident 42"
    )
    records = [r for r in audit_records(config_file) if r["action_id"] == result.action_id]
    assert [r["event"] for r in records] == ["containment_requested", "containment_completed"]
    done = records[-1]
    for key in (
        "timestamp",
        "actor_user",
        "actor_pid",
        "target_pid",
        "target_create_time",
        "target_exe",
        "requested_action",
        "reason",
        "result",
    ):
        assert done[key] is not None, key
    assert done["stream"] == "audit"
    assert done["target_pid"] == child.pid
    assert done["reason"] == "incident 42"
    assert done["result"] == "success"


def test_refusal_is_audited(config_file: Path) -> None:
    pid = 4 if sys.platform == "win32" else 1
    with pytest.raises(ProtectedProcessError):
        isolate_process(pid, "kill", config=load_config(config_file), reason="test")
    record = audit_records(config_file)[-1]
    assert record["event"] == "containment_refused"
    assert record["target_pid"] == pid
    assert "error" in record


def test_no_action_without_audit_log(spawn_child, tmp_path: Path) -> None:
    from tests.conftest import base_config, write_config

    data = base_config()
    blocker = tmp_path / "blocked"
    blocker.write_text("a file where the audit directory should be", encoding="utf-8")
    data["logging"]["audit_file"] = "blocked/audit.jsonl"  # type: ignore[index]
    config = load_config(write_config(tmp_path, data))
    child = spawn_child()
    with pytest.raises(ContainmentError, match="audit"):
        isolate_process(child.pid, "suspend", config=config, reason="test")
    assert not is_suspended(child.pid)


def test_invalid_action_and_reason(config_file: Path) -> None:
    config = load_config(config_file)
    with pytest.raises(ValueError, match="unsupported action"):
        isolate_process(1234, "explode", config=config, reason="x")
    with pytest.raises(ValueError, match="reason"):
        isolate_process(1234, "suspend", config=config, reason="   ")


def test_filetime_conversion() -> None:
    assert filetime_to_epoch(116_444_736_000_000_000) == 0.0
    assert filetime_to_epoch(116_444_736_000_000_000 + 10_000_000) == 1.0
