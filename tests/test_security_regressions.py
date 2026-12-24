"""Attacks and accidents that once got past Amphi's own checks, run end to end.

Unit tests of the individual checks are in test_permissions.py and test_containment.py.
The tests here go through the public entry points instead, because the faults they
cover were in how correct checks were combined.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from cli.isolate import isolate_process
from cli.start import start_daemon, stop_daemon
from daemon.config import load_config
from daemon.platform.base import ContainmentError, ProtectedProcessError
from daemon.secure_fs import InsecurePathError
from daemon.state import same_process
from tests.conftest import base_config, write_config

POSIX_ONLY = pytest.mark.skipif(
    sys.platform == "win32",
    reason="creating a symlink needs a privilege on Windows; junctions are checked separately",
)


# --- code from the current directory --------------------------------------------


@pytest.mark.slow
@pytest.mark.parametrize("planted", ["daemon/run.py", "yaml.py"])
def test_daemon_does_not_import_code_from_the_current_directory(
    config_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, planted: str
) -> None:
    """``python -m`` puts the current directory first on ``sys.path``.

    Anyone who can write to the directory where root runs ``amphi start`` could
    otherwise run code as root, and any project with a ``yaml.py`` would break it.
    """
    proof = tmp_path / "proof"
    hostile = tmp_path / "hostile"
    module = hostile / planted
    module.parent.mkdir(parents=True)
    if module.parent != hostile:
        (module.parent / "__init__.py").touch()
    module.write_text(f"open({str(proof)!r}, 'w').close()\nraise SystemExit(9)\n", encoding="utf-8")
    monkeypatch.chdir(hostile)

    start_daemon(config_file)
    try:
        assert not proof.exists()
    finally:
        stop_daemon(config_file)


@pytest.mark.slow
def test_daemon_works_in_its_private_state_directory(config_file: Path) -> None:
    pid, _create_time = start_daemon(config_file)
    try:
        cwd = Path(psutil.Process(pid).cwd())
        assert cwd.samefile(load_config(config_file).daemon.state_dir)
    finally:
        stop_daemon(config_file)


# --- symbolic links at configured paths -----------------------------------------


@pytest.fixture
def victim(tmp_path: Path) -> Path:
    path = tmp_path / "victim.txt"
    path.write_text("untouched", encoding="utf-8")
    os.chmod(path, 0o644)
    return path


def assert_untouched(victim: Path) -> None:
    assert victim.read_text(encoding="utf-8") == "untouched"
    assert stat.S_IMODE(victim.stat().st_mode) == 0o644


@POSIX_ONLY
@pytest.mark.slow
def test_start_refuses_a_link_at_the_configured_log_file(config_file: Path, victim: Path) -> None:
    log = load_config(config_file).logging.file
    log.parent.mkdir(mode=0o700)
    log.symlink_to(victim)
    with pytest.raises(RuntimeError, match="symbolic link"):
        start_daemon(config_file)
    assert_untouched(victim)


@POSIX_ONLY
def test_isolate_refuses_a_link_at_the_configured_audit_file(
    config_file: Path, victim: Path, spawn_child
) -> None:
    config = load_config(config_file)
    config.logging.audit_path.parent.mkdir(mode=0o700)
    config.logging.audit_path.symlink_to(victim)
    child = spawn_child()
    with pytest.raises(ContainmentError, match="audit log unavailable.*symbolic link"):
        isolate_process(child.pid, "suspend", config=load_config(config_file), reason="test")
    assert_untouched(victim)
    assert psutil.Process(child.pid).status() != psutil.STATUS_STOPPED


@POSIX_ONLY
@pytest.mark.parametrize("name", ["state", "logs"])
def test_a_link_at_a_configured_directory_is_refused(
    config_file: Path, tmp_path: Path, spawn_child, name: str
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    (tmp_path / name).symlink_to(elsewhere)
    with pytest.raises((InsecurePathError, ContainmentError), match="symbolic link"):
        if name == "state":
            start_daemon(config_file)
        else:
            isolate_process(
                spawn_child().pid,
                "suspend",
                config=load_config(config_file),
                reason="test",
                dry_run=True,
            )
    assert list(elsewhere.iterdir()) == []


@POSIX_ONLY
def test_a_link_above_the_configured_directories_is_still_followed(tmp_path: Path) -> None:
    """A symlinked home or project directory is normal and must keep working."""
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "home").symlink_to(real)
    config = load_config(write_config(tmp_path / "home", base_config()))
    assert config.daemon.state_dir == real / "state"


# --- the daemon as a containment target ------------------------------------------


@pytest.mark.slow
@pytest.mark.parametrize("action", ["suspend", "kill"])
def test_daemon_is_refused_when_the_cli_uses_another_state_dir(
    config_file: Path, tmp_path: Path, action: str
) -> None:
    """The caller's metadata does not name this daemon; its command line gives it away."""
    other = tmp_path / "other"
    other.mkdir()
    other_config = load_config(write_config(other, base_config()))
    pid, create_time = start_daemon(config_file)
    try:
        with pytest.raises(ProtectedProcessError, match="daemon"):
            isolate_process(pid, action, config=other_config, reason="test")
        assert same_process(pid, create_time)
        assert psutil.Process(pid).status() != psutil.STATUS_STOPPED
    finally:
        stop_daemon(config_file)


# --- a reused PID in the monitor -------------------------------------------------


def _spawn_with_pid(pid: int, code: str) -> subprocess.Popen[bytes]:
    for _ in range(200):
        try:
            Path("/proc/sys/kernel/ns_last_pid").write_text(str(pid - 1), encoding="ascii")
        except PermissionError:  # the file mode allows it, the missing capability does not
            pytest.skip("choosing the next PID needs CAP_SYS_ADMIN")
        process = subprocess.Popen([sys.executable, "-c", code])
        if process.pid == pid:
            return process
        process.kill()
        process.wait()
    pytest.skip(f"could not get PID {pid} again")


@pytest.mark.linux
@pytest.mark.skipif(sys.platform != "linux", reason="uses /proc/sys/kernel/ns_last_pid")
def test_monitor_reports_the_process_that_really_has_a_reused_pid() -> None:
    """psutil 6 and later keep one object per PID, with the first owner's creation time."""
    from tests.test_monitor import make_monitor

    first = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    monitor = make_monitor(monitored_processes=(str(first.pid),), cpu_percent_threshold=50.0)
    monitor.prime()
    time.sleep(0.5)
    first.kill()
    first.wait()
    second = _spawn_with_pid(first.pid, "while True: pass")
    try:
        born = psutil.Process(second.pid).create_time()
        events: list[dict[str, object]] = []
        deadline = time.monotonic() + 10
        while not events and time.monotonic() < deadline:
            time.sleep(0.3)
            events = monitor.scan_once()
        assert [event["create_time"] for event in events] == [pytest.approx(born, abs=0.02)]
    finally:
        second.kill()
        second.wait()
