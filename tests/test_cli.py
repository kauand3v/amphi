"""The amphi command: help, configuration lookup, exit codes and kill confirmation."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


def test_help_lists_commands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in ("start", "stop", "status", "isolate"):
        assert command in result.output


def test_status_with_config(config_file: Path) -> None:
    result = runner.invoke(app, ["status", "--config", str(config_file)])
    assert result.exit_code == 0
    assert "daemon: stopped" in result.output
    assert "audit_file:" in result.output


def test_missing_config_exits_2(tmp_path: Path) -> None:
    result = runner.invoke(app, ["status", "--config", str(tmp_path / "none.yaml")])
    assert result.exit_code == 2


def test_default_config_is_found_without_arguments() -> None:
    result = runner.invoke(app, ["status"])
    assert result.exit_code == 0, result.output
    assert "amphi.yaml" in result.output


def test_unsupported_action(config_file: Path) -> None:
    result = runner.invoke(app, ["isolate", "1234", "--action", "nuke", "-c", str(config_file)])
    assert result.exit_code == 1


def test_kill_requires_confirmation(spawn_child, config_file: Path) -> None:
    child = spawn_child()
    result = runner.invoke(
        app, ["isolate", str(child.pid), "--action", "kill", "-c", str(config_file)], input="n\n"
    )
    assert result.exit_code == 1
    assert child.poll() is None


@pytest.mark.parametrize("flag", ["--yes", "--dry-run"])
def test_kill_flags(spawn_child, config_file: Path, flag: str) -> None:
    child = spawn_child()
    args = ["isolate", str(child.pid), "--action", "kill", flag, "-c", str(config_file)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    if flag == "--yes":
        child.wait(timeout=10)
    else:
        assert child.poll() is None
        assert "dry run" in result.output


def test_isolate_refuses_protected_pid(config_file: Path) -> None:
    import sys

    pid = "4" if sys.platform == "win32" else "1"
    result = runner.invoke(app, ["isolate", pid, "-c", str(config_file)])
    assert result.exit_code == 1
    assert "refusing" in result.output
