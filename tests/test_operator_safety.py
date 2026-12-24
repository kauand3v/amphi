"""Failure messages and configuration lookup that an operator, or an administrator, relies on."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

import cli.isolate
import cli.main
import cli.start
from cli.isolate import isolate_process
from cli.start import DaemonControlError, start_daemon
from daemon.config import ConfigError, load_config
from daemon.platform.base import ContainmentError, ProcessIdentity
from daemon.secure_fs import ensure_private_dir
from tests.conftest import base_config, write_config

BUNDLED = Path(cli.main.__file__).resolve().parents[1] / "config" / "amphi.yaml"


def _daemon_that(monkeypatch: pytest.MonkeyPatch, code: str) -> None:
    """Make ``start_daemon`` launch ``python -c code`` instead of the daemon."""
    real = subprocess.Popen

    def launch(command: list[str], *args: object, **kwargs: object) -> subprocess.Popen[bytes]:
        if "daemon.run" in command:
            command = [sys.executable, "-c", code]
        return real(command, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(cli.start.subprocess, "Popen", launch)


def test_silent_startup_failure_reports_the_exit_code(
    config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _daemon_that(monkeypatch, "raise SystemExit(7)")
    with pytest.raises(DaemonControlError, match=r"exit code 7\b.*daemon\.err\.log"):
        start_daemon(config_file)


def test_startup_failure_does_not_repeat_an_older_error(
    config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state_dir = load_config(config_file).daemon.state_dir
    ensure_private_dir(state_dir)
    (state_dir / "daemon.err.log").write_text("error: from last week\n", encoding="utf-8")
    _daemon_that(monkeypatch, "import sys; sys.exit('error: from today')")
    with pytest.raises(DaemonControlError) as caught:
        start_daemon(config_file)
    assert "from today" in str(caught.value)
    assert "last week" not in str(caught.value)


class _RecordingController:
    def __init__(self) -> None:
        self.acted: list[str] = []

    def read(self, pid: int) -> ProcessIdentity:
        return ProcessIdentity(pid=pid, name="worker", create_time=1.0)

    def suspend(self, identity: ProcessIdentity) -> None:
        self.acted.append("suspend")

    resume = terminate = suspend


def test_applied_action_is_not_reported_as_undone_when_its_audit_record_fails(
    config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = cli.isolate.log_event

    def fail_on_completion(*args: object, **fields: object) -> None:
        if fields["event"] == "containment_completed":
            raise OSError(28, "No space left on device")
        real(*args, **fields)  # type: ignore[arg-type]

    monkeypatch.setattr(cli.isolate, "log_event", fail_on_completion)
    controller = _RecordingController()
    with pytest.raises(ContainmentError, match="suspend WAS applied to PID 4242.*audit"):
        isolate_process(
            4242,
            "suspend",
            config=load_config(config_file),
            reason="test",
            controller=controller,
        )
    assert controller.acted == ["suspend"]


@pytest.mark.parametrize("relative", ["amphi.yaml", "config/amphi.yaml"])
@pytest.mark.parametrize("elevated", [True, None])
def test_elevated_run_refuses_a_config_from_the_current_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative: str, elevated: bool | None
) -> None:
    """Whoever can write to that directory would choose which files root writes to."""
    planted = tmp_path / relative
    planted.parent.mkdir(exist_ok=True)
    write_config(planted.parent, base_config())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli.main, "is_elevated", lambda: elevated)
    with pytest.raises(ConfigError, match="--config"):
        cli.main.resolve_config(None)
    result = CliRunner().invoke(cli.main.app, ["isolate", "4242", "--dry-run"])
    assert result.exit_code == 2
    assert not (planted.parent / "logs").exists()  # the planted log path was not used

    assert cli.main.resolve_config(planted) == planted.resolve()  # explicit choice still works
    monkeypatch.setattr(cli.main, "is_elevated", lambda: False)
    assert cli.main.resolve_config(None) == planted.resolve()  # unchanged without elevation


def test_elevated_run_still_finds_the_bundled_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli.main, "is_elevated", lambda: True)
    for directory in (tmp_path, BUNDLED.parents[1]):
        monkeypatch.chdir(directory)
        assert cli.main.resolve_config(None) == BUNDLED
