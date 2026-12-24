"""The documentation check: this repository passes it, and it notices drift that is put in."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_docs.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_docs", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_docs"] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


check_docs = _load()

if shutil.which("git") is None or not (ROOT / ".git").exists():
    pytest.skip("needs a Git checkout", allow_module_level=True)


@pytest.fixture(scope="module")
def committed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy of the project as it is now, with everything committed."""
    copy = tmp_path_factory.mktemp("docs") / "amphi"
    for name in check_docs.Repo(ROOT).files:
        target = copy / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    _git(copy, "init", "-q")
    _git(copy, "add", "-A")
    _git(copy, "commit", "-q", "-m", "copy")
    return copy


@pytest.fixture
def project(committed: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(committed, tmp_path / "amphi"))


def _git(folder: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    options = [*identity, "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
    subprocess.run(["git", *options, *args], cwd=folder, check=True, capture_output=True)


def _problems(folder: Path) -> list[str]:
    repo = check_docs.Repo(folder)
    return [str(item) for item in check_docs.run_checks(repo, "HEAD")]


def _append(name: str, text: str) -> Callable[[Path], None]:
    def change(folder: Path) -> None:
        with (folder / name).open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(f"\n{text}\n")

    return change


def _replace(name: str, pattern: str, new: str) -> Callable[[Path], None]:
    def change(folder: Path) -> None:
        text = (folder / name).read_text(encoding="utf-8")
        changed, count = re.subn(pattern, new, text)
        assert count, f"{pattern!r} is not in {name}"
        (folder / name).write_bytes(changed.encode("utf-8"))

    return change


def _remove(name: str) -> Callable[[Path], None]:
    return lambda folder: (folder / name).unlink()


def _write(name: str, content: bytes) -> Callable[[Path], None]:
    def change(folder: Path) -> None:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content)

    return change


def test_the_project_has_no_documentation_drift() -> None:
    assert _problems(ROOT) == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (_append("README.md", "[gone](docs/gone.md)"), "docs/gone.md does not exist"),
        (_append("README.md", "[gone](docs/security.md#gone)"), "no heading for #gone"),
        (_append("README.md", "![gone](assets/gone.png)"), "assets/gone.png does not exist"),
        (_write("assets/logo.png", b"not an image"), "does not match the file extension"),
        (_write("assets/new.gif", b"GIF89a"), "assets/new.gif is not listed under Visual assets"),
        (_append("README.md", "See `daemon/brain.py`."), "daemon/brain.py does not exist"),
        (_append("README.md", "See `brain.py`."), "brain.py does not exist"),
        (_append("README.md", "See `daemon/{state,brain}.py`."), "daemon/brain.py does not"),
        (_append("README.md", "See `daemon/state.py::think`."), "defines no think"),
        (_append("README.md", "```text\ncli/nerves/\n```"), "cli/nerves does not exist"),
        (_append("README.md", "```mermaid\nflowchart LR\n  a[cli/x.py]\n```"), "cli/x.py does not"),
        (_append("README.md", "```mermaid\nbubbles\n```"), "unknown Mermaid"),
        (_append("README.md", "```bash\namphi scan\n```"), "amphi has no command scan"),
        (_append("README.md", "```bash\namphi stop --now\n```"), "no option --now"),
        (_append("README.md", "Run `amphi scan`."), "amphi has no command scan"),
        (_append("README.md", "```bash\npython -m daemon.brain\n```"), "no Python module daemon"),
        (_append("README.md", '```bash\npip install -e ".[gpu]"\n```'), "has no extra gpu"),
        (_append("README.md", "```bash\npip install -r req.txt\n```"), "req.txt does not exist"),
        (_append("README.md", "```yaml\nmonitor:\n  cpu: 5\n```"), "example rejected"),
        (_append("README.md", "Requires Python 3.8 or newer."), "says Python 3.8"),
        (_replace("README.md", "amphi drift", "amphi stop"), "amphi drift is not documented"),
        (_replace("README.md", "--no-hash", "--json"), "--hash, --no-hash is not documented"),
        (_replace("README.md", "--dry-run", "--yes"), "isolate --dry-run is not documented"),
        (_replace("README.md", "`alert_cooldown_seconds`", ""), "alert_cooldown_seconds is not"),
        (_replace("config/amphi.yaml", "alert_cooldown_seconds", "x"), "cooldown_seconds is miss"),
        (_write("requirements.txt", b"psutil>=1.0\n"), "psutil>=1.0 is not what pyproject.toml"),
        (_replace("pyproject.toml", ">=3.10", ">=3.11"), "does not test Python 3.11"),
        (_write("docs/new.md", b"# New\n"), "docs/new.md is not listed under Documents"),
        (_write("daemon/brain.py", b""), "daemon/brain.py:1: placeholder: the file is empty"),
        (_write("daemon/brain.py", b'"""Brain."""\n'), "no feature lists daemon/brain.py"),
        (_write("daemon/brain.py", b'"""Brain."""\n'), "tree is out of date"),
        (
            _write("daemon/brain.py", b'"""Brain."""\n'),
            "no entry for the change to daemon/brain.py",
        ),
        (_replace("daemon/run.py", "(?m)^import psutil$", "import cli.main"), "imports is out of"),
        (_remove("CHANGELOG.md"), "CHANGELOG.md:1: changelog: the file does not exist"),
        (_replace("CHANGELOG.md", "### Fixed", "### Improved"), "'Improved' is not an agreed"),
        (_replace("ROADMAP.md", "## Planned", "## Someday"), "'Someday' is not an agreed"),
        (
            _replace(
                "docs/PROJECT_FEATURE_INVENTORY.md", r"\| Status \| TESTED", "| Status | DONE"
            ),
            "is not a status",
        ),
        (
            _replace("docs/PROJECT_FEATURE_INVENTORY.md", r"`tests/test_monitor\.py::\w+`", "None"),
            "need at least one test",
        ),
        (
            _replace("docs/PROJECT_FEATURE_INVENTORY.md", r"\| Tests \|.*", "x"),
            "no Tests",
        ),
    ],
)
def test_drift_is_found(project: Path, change: Callable[[Path], None], expected: str) -> None:
    change(project)
    found = _problems(project)
    assert any(expected in item for item in found), found


def test_text_that_is_not_about_this_project_is_left_alone(project: Path) -> None:
    text = """
        See `/etc/passwd`, `C:/Users/x.py`, `~/amphi.yaml`, `$HOME/a.py`, `and/or`, `.amphi/x.log`,
        `https://example.com/a.py` and `docs/*.md`. <!-- docs-ignore: other.py --> `other.py`

        ```bash
        FOO=1 amphi isolate 1 --reason "a; b" && amphi stop | cat   # amphi scan
        amphi isolate 1 \\
          --dry-run
        ```
        ```json
        {"path": "daemon/brain.py"}
        ```
    """
    _append("README.md", re.sub(r"(?m)^ {8}", "", text))(project)
    assert _problems(project) == []


def test_the_result_does_not_depend_on_what_is_installed(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda *_: None)  # as in a venv without pip
    _append("README.md", "```bash\npython -m pip list\npython -m venv x\npython -m ruff\n```")(
        project
    )
    assert _problems(project) == []
    _append("README.md", "```bash\npython -m colorama\n```")(project)
    assert ["there is no Python module colorama"] == [
        item.partition("command: ")[2] for item in _problems(project)
    ]


def test_records_and_visions_keep_their_old_names(project: Path) -> None:
    text = "`daemon/brain.py` and `amphi scan`"
    _append("docs/vision.md", text)(project)
    _append("docs/recovery-report.md", text)(project)
    assert _problems(project) == []
    _append("docs/vision.md", "[gone](gone.md)")(project)
    assert len(_problems(project)) == 1


def test_a_committed_change_needs_a_changelog_entry_too(project: Path) -> None:
    with (project / "daemon" / "run.py").open("a", encoding="utf-8") as handle:
        handle.write("# changed\n")
    _git(project, "commit", "-q", "-a", "-m", "change")
    repo = check_docs.Repo(project)
    assert not list(check_docs.check_changelog(repo, "HEAD"))
    assert "daemon/run.py" in str(list(check_docs.check_changelog(repo, "HEAD~1")))


def test_write_repairs_the_generated_blocks(project: Path) -> None:
    _write("tests/test_brain.py", b'"""Thinking."""\n')(project)
    assert any("out of date" in item for item in _problems(project))
    assert check_docs.write_generated(check_docs.Repo(project)) == ["docs/PROJECT_CODEBASE_MAP.md"]
    assert _problems(project) == []


def test_hook_stops_only_a_commit_with_problems(project: Path) -> None:
    def run(command: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "scripts/check_docs.py", "--hook"],
            cwd=project,
            input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}),
            capture_output=True,
            encoding="utf-8",
        )

    assert run("git commit -m ok").returncode == 0
    _append("README.md", "[gone](gone.md)")(project)
    for command in ("git commit -m x", "git add . && git commit", "git -C . -c a.b=c commit"):
        stopped = run(command)
        assert stopped.returncode == 2
        assert "gone.md does not exist" in stopped.stderr
    for command in ("git status", "git log --grep commit", "echo done"):
        assert run(command).returncode == 0
