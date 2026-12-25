"""``amphi start`` that fails must leave no process behind, and must harm no other one.

Every test here looks at real processes. The daemon is the real one, started by the real
``start_daemon``. What goes wrong is injected into the daemon process alone, through a
``sitecustomize`` module that Python imports before ``daemon.run``. Every process that is
ended here was started by the test itself.
"""

from __future__ import annotations

import _thread
import concurrent.futures
import signal
import subprocess
import sys
import threading
import time
import venv
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

import cli.start as start_module
from cli.start import DaemonControlError, start_daemon, stop_daemon
from daemon.config import load_config
from daemon.state import (
    LOCK_NAME,
    METADATA_NAME,
    STOP_NAME,
    DaemonLock,
    ensure_private_dir,
    read_metadata,
    running_metadata,
    same_process,
    write_metadata,
)
from tests.conftest import CHILD_PYTHON, base_config, wait_until, write_config

pytestmark = pytest.mark.slow

POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")

# Runs in the daemon process only, before any Amphi code. ``reached`` tells the test that
# the daemon got as far as the injected fault.
HOOK_HEADER = """
import os, sys, time
if "daemon.run" in sys.orig_argv:
    def reached():
        open({marker!r}, "w").close()
    def hang():
        reached()
        time.sleep(600)
"""

HANG_BEFORE_THE_LOCK = "hang()"
HANG_WHILE_WRITING_THE_PID_FILE = """
import daemon.state
def replace(source, target):
    assert os.path.exists(source)
    hang()
daemon.state.os = type(sys)("os")
daemon.state.os.__dict__.update(os.__dict__)
daemon.state.os.replace = replace
"""
PID_FILE_CANNOT_BE_WRITTEN = """
import daemon.state
def replace(source, target):
    raise OSError(28, "No space left on device", str(target))
daemon.state.os = type(sys)("os")
daemon.state.os.__dict__.update(os.__dict__)
daemon.state.os.replace = replace
"""
PID_FILE_NAMES_ANOTHER_PROCESS = """
import daemon.state
write = daemon.state.write_metadata
def write_metadata(state_dir, *, pid, create_time, config_path):
    write(state_dir, pid=pid, create_time=create_time - 60, config_path=config_path)
    reached()
daemon.state.write_metadata = write_metadata
"""
START_A_CHILD = """
import subprocess
child = subprocess.Popen(
    [{python!r}, "-c", "import time; time.sleep(600)"],
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
)
with open({child_pid!r}, "w") as handle:
    handle.write(str(child.pid))
"""


class Startup:
    """One configuration, the fault to inject into its daemon, and what is running for it."""

    def __init__(self, directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.config_path = write_config(directory, base_config())
        self.config = load_config(self.config_path)
        self.state_dir = self.config.daemon.state_dir
        self.marker = directory / "reached"
        self.child_pid_file = directory / "child.pid"
        self._hook = directory / "hook"
        self._monkeypatch = monkeypatch
        self.child: psutil.Process | None = None

    def inject(self, code: str) -> None:
        body = code.format(python=CHILD_PYTHON, child_pid=str(self.child_pid_file))
        header = HOOK_HEADER.format(marker=str(self.marker))
        indented = "".join(f"    {line}\n" for line in body.splitlines())
        self._hook.mkdir(exist_ok=True)
        (self._hook / "sitecustomize.py").write_text(header + indented, encoding="utf-8")
        self._monkeypatch.setenv("PYTHONPATH", str(self._hook))

    def heal(self) -> None:
        self._monkeypatch.delenv("PYTHONPATH")
        self.marker.unlink(missing_ok=True)

    def time_out_when(self, condition: Callable[[], bool]) -> None:
        """Let the deadline of ``start_daemon`` pass as soon as ``condition`` is true.

        A short real timeout would expire at an unknown point on a slow computer.
        """
        clock = SimpleNamespace(
            sleep=time.sleep,
            monotonic=lambda: time.monotonic() + (1000 if condition() else 0),
        )
        self._monkeypatch.setattr(start_module, "time", clock)

    def time_out_once_reached(self) -> None:
        self.time_out_when(self.marker.exists)

    def processes(self) -> list[psutil.Process]:
        """Every live process of this configuration's daemon, launchers included."""
        found = []
        for proc in psutil.process_iter():
            try:
                arguments = proc.cmdline()
                if "daemon.run" in arguments and str(self.config_path) in arguments:
                    found.append(proc)
            except psutil.Error:
                continue
        return found

    def started_child(self) -> psutil.Process:
        assert wait_until(lambda: self.child_pid_file.exists() and self.child_pid_text() != "")
        self.child = psutil.Process(int(self.child_pid_text()))
        return self.child

    def child_pid_text(self) -> str:
        return self.child_pid_file.read_text(encoding="utf-8")

    def assert_nothing_left(self) -> None:
        """Checked at once, without waiting: the failure was reported, so it must be true."""
        assert self.processes() == []
        assert not (self.state_dir / METADATA_NAME).exists()
        assert not (self.state_dir / STOP_NAME).exists()
        assert list(self.state_dir.glob("*.tmp")) == []
        lock = DaemonLock(self.state_dir / LOCK_NAME)
        lock.acquire()
        lock.release()

    def assert_works_again(self) -> None:
        pid, create_time = start_daemon(self.config_path, timeout=60)
        assert same_process(pid, create_time)
        assert stop_daemon(self.config_path) == "stopped"


def is_running(proc: psutil.Process) -> bool:
    return same_process(proc.pid, proc.create_time())


@pytest.fixture
def startup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Startup]:
    started = Startup(tmp_path, monkeypatch)
    yield started
    leftovers = started.processes()
    if started.child_pid_file.exists() and started.child_pid_text():
        try:
            leftovers.append(psutil.Process(int(started.child_pid_text())))
        except psutil.NoSuchProcess:
            pass
    for proc in leftovers:
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(leftovers, timeout=10)


# --- the start works -----------------------------------------------------------------


def test_the_daemon_outlives_the_command_that_started_it(startup: Startup) -> None:
    command = [sys.executable, "-m", "cli.main", "start", "--config", str(startup.config_path)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    running = running_metadata(startup.state_dir)
    assert running is not None
    time.sleep(1)
    assert same_process(int(running["pid"]), float(running["create_time"]))
    assert stop_daemon(startup.config_path) == "stopped"
    assert wait_until(lambda: startup.processes() == [])


def test_a_slow_daemon_that_is_ready_in_time_is_accepted(startup: Startup) -> None:
    startup.inject("time.sleep(2)")
    pid, create_time = start_daemon(startup.config_path, timeout=60)
    assert same_process(pid, create_time)
    assert stop_daemon(startup.config_path) == "stopped"


# --- the start fails: nothing of it survives ------------------------------------------


def test_timeout_ends_a_daemon_that_is_only_slow(startup: Startup) -> None:
    """The original fault: the late daemon deleted the stop request and kept running."""
    startup.inject("time.sleep(4)")
    with pytest.raises(DaemonControlError, match="timed out"):
        start_daemon(startup.config_path, timeout=1)
    startup.assert_nothing_left()
    time.sleep(5)  # longer than the daemon needed to come up
    startup.assert_nothing_left()
    startup.heal()
    startup.assert_works_again()


def test_timeout_while_the_daemon_writes_its_pid_file(startup: Startup) -> None:
    """It holds the lock and has a temporary file open. Both must go with it."""
    startup.inject(HANG_WHILE_WRITING_THE_PID_FILE)
    startup.time_out_once_reached()
    with pytest.raises(DaemonControlError, match="timed out"):
        start_daemon(startup.config_path, timeout=60)
    assert startup.marker.exists()
    startup.assert_nothing_left()


def test_a_running_daemon_that_is_never_recognized_is_ended(startup: Startup) -> None:
    """The daemon works, but its PID file does not describe it, so it could not be stopped."""
    startup.inject(PID_FILE_NAMES_ANOTHER_PROCESS)
    startup.time_out_once_reached()
    with pytest.raises(DaemonControlError, match="timed out"):
        start_daemon(startup.config_path, timeout=60)
    startup.assert_nothing_left()


def test_an_error_during_the_readiness_check_ends_the_daemon(
    startup: Startup, monkeypatch: pytest.MonkeyPatch
) -> None:
    startup.inject(HANG_BEFORE_THE_LOCK)

    def unreadable(state_dir: Path) -> dict[str, object] | None:
        if startup.marker.exists():
            raise PermissionError(13, "Permission denied", METADATA_NAME)
        return running_metadata(state_dir)

    monkeypatch.setattr(start_module, "running_metadata", unreadable)
    with pytest.raises(PermissionError, match=METADATA_NAME):
        start_daemon(startup.config_path, timeout=60)
    startup.assert_nothing_left()


def test_a_suspended_daemon_is_ended(startup: Startup) -> None:
    startup.inject(HANG_BEFORE_THE_LOCK)

    def suspend() -> None:
        assert wait_until(startup.marker.exists, timeout=30)
        for proc in startup.processes():
            proc.suspend()

    startup.time_out_once_reached()
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        suspended = pool.submit(suspend)
        with pytest.raises(DaemonControlError, match="timed out"):
            start_daemon(startup.config_path, timeout=60)
        # The daemon may be ended before every part of it was suspended.
        assert isinstance(suspended.exception(timeout=30), (type(None), psutil.NoSuchProcess))
    startup.assert_nothing_left()


def test_daemon_that_exits_at_once_is_reported(startup: Startup) -> None:
    startup.inject("os._exit(7)")
    with pytest.raises(DaemonControlError, match="exited during startup: exit code 7"):
        start_daemon(startup.config_path, timeout=60)
    startup.assert_nothing_left()
    startup.heal()
    startup.assert_works_again()


def test_pid_file_that_cannot_be_written(startup: Startup) -> None:
    startup.inject(PID_FILE_CANNOT_BE_WRITTEN)
    with pytest.raises(DaemonControlError, match="No space left on device"):
        start_daemon(startup.config_path, timeout=60)
    startup.assert_nothing_left()
    startup.heal()
    startup.assert_works_again()


def test_process_that_cannot_be_created(startup: Startup, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(sys, "executable", str(startup.state_dir / "no-such-python"))
        with pytest.raises(FileNotFoundError):
            start_daemon(startup.config_path, timeout=60)
    startup.assert_nothing_left()
    startup.assert_works_again()


def test_repeated_failures_do_not_pile_up(startup: Startup) -> None:
    startup.inject(HANG_BEFORE_THE_LOCK)
    startup.time_out_once_reached()
    for _ in range(3):
        startup.marker.unlink(missing_ok=True)
        with pytest.raises(DaemonControlError, match="timed out"):
            start_daemon(startup.config_path, timeout=60)
        startup.assert_nothing_left()
    startup.heal()
    startup.assert_works_again()


# --- processes that the daemon started ------------------------------------------------


def test_child_of_a_daemon_that_hangs_is_ended_too(startup: Startup) -> None:
    startup.inject(START_A_CHILD + "hang()")
    startup.time_out_once_reached()
    with pytest.raises(DaemonControlError, match="timed out"):
        start_daemon(startup.config_path, timeout=60)
    assert not psutil.pid_exists(int(startup.child_pid_text())) or not is_running(
        startup.started_child()
    )
    startup.assert_nothing_left()


def test_daemon_started_from_a_virtual_environment_is_ended(
    startup: Startup, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Windows its ``python.exe`` runs the real interpreter as a second process."""
    environment = tmp_path / "venv"
    venv.create(environment, symlinks=sys.platform != "win32")
    packages = next(environment.glob("**/site-packages"))
    packages.joinpath("tests.pth").write_text("\n".join(filter(None, sys.path)), encoding="utf-8")
    python = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    monkeypatch.setattr(sys, "executable", str(environment / python))
    startup.inject(START_A_CHILD + "hang()")
    running: list[int] = []

    def reached() -> bool:
        if startup.marker.exists() and not running:
            running.append(len(startup.processes()))
        return bool(running)

    startup.time_out_when(reached)
    with pytest.raises(DaemonControlError, match="timed out"):
        start_daemon(startup.config_path, timeout=60)
    assert running == [2 if sys.platform == "win32" else 1]
    assert not psutil.pid_exists(int(startup.child_pid_text())) or not is_running(
        startup.started_child()
    )
    startup.assert_nothing_left()


def test_child_of_a_daemon_that_already_exited_is_ended_too(startup: Startup) -> None:
    startup.inject(START_A_CHILD + "os._exit(7)")
    with pytest.raises(DaemonControlError, match="exit code 7"):
        start_daemon(startup.config_path, timeout=60)
    assert not psutil.pid_exists(int(startup.child_pid_text())) or not is_running(
        startup.started_child()
    )
    startup.assert_nothing_left()


# --- processes that are not part of the failed start ----------------------------------


def test_failed_start_does_not_stop_another_starts_daemon(startup: Startup) -> None:
    """Two starts at once: the slow one used to stop the daemon of the other one."""
    startup.inject(HANG_BEFORE_THE_LOCK)
    time_is_up = threading.Event()
    startup.time_out_when(time_is_up.is_set)
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        slow = pool.submit(start_daemon, startup.config_path, timeout=60)
        assert wait_until(startup.marker.exists, timeout=30)
        startup.heal()
        pid, create_time = start_daemon(startup.config_path, timeout=60)
        assert len(startup.processes()) >= 2 and not slow.done()
        time_is_up.set()
        with pytest.raises(DaemonControlError, match="timed out"):
            slow.result(timeout=60)
    time.sleep(2)  # several checks for a stop request
    assert same_process(pid, create_time)
    running = running_metadata(startup.state_dir)
    assert running is not None and running["pid"] == pid
    assert stop_daemon(startup.config_path) == "stopped"


@pytest.mark.parametrize("metadata", ["missing", "corrupt", "stale"])
def test_daemon_that_the_pid_file_does_not_name_is_left_alone(
    startup: Startup, metadata: str
) -> None:
    """A new start is refused by the lock. It must end its own process, not that daemon."""
    pid, create_time = start_daemon(startup.config_path, timeout=60)
    path = startup.state_dir / METADATA_NAME
    original = path.read_bytes()
    if metadata == "missing":
        path.unlink()
    elif metadata == "corrupt":
        path.write_text("{", encoding="utf-8")
    else:
        write_metadata(startup.state_dir, pid=pid, create_time=1.0, config_path=Path("x"))
    before = path.read_bytes() if path.exists() else None

    with pytest.raises(DaemonControlError, match="lock"):
        start_daemon(startup.config_path, timeout=60)
    assert same_process(pid, create_time)
    assert (path.read_bytes() if path.exists() else None) == before, "it belongs to that daemon"

    path.write_bytes(original)
    assert stop_daemon(startup.config_path) == "stopped"


def test_process_named_by_a_stale_pid_file_is_left_alone(startup: Startup, spawn_child) -> None:
    """Its PID was reused. Neither the start nor the cleanup may touch the new owner."""
    unrelated = psutil.Process(spawn_child().pid)
    write_metadata(
        startup.state_dir,
        pid=unrelated.pid,
        create_time=unrelated.create_time() - 60,
        config_path=startup.config_path,
    )
    startup.inject(HANG_BEFORE_THE_LOCK)
    startup.time_out_once_reached()
    with pytest.raises(DaemonControlError, match="timed out"):
        start_daemon(startup.config_path, timeout=60)
    startup.assert_nothing_left()
    assert is_running(unrelated)


def test_corrupt_pid_file_and_old_temporary_file_are_replaced(startup: Startup) -> None:
    ensure_private_dir(startup.state_dir)
    (startup.state_dir / METADATA_NAME).write_text("not json", encoding="utf-8")
    orphan = startup.state_dir / f"{METADATA_NAME}.abc123.tmp"
    orphan.write_text("{", encoding="utf-8")
    pid, _ = start_daemon(startup.config_path, timeout=60)
    data = read_metadata(startup.state_dir)
    assert data is not None and data["pid"] == pid
    assert not orphan.exists()
    assert stop_daemon(startup.config_path) == "stopped"


# --- the command is interrupted --------------------------------------------------------


@pytest.fixture
def usual_signals() -> Iterator[None]:
    """The signal handling of a command in a terminal, for this process and what it starts.

    A shell script that runs the tests in the background makes them inherit an ignored
    SIGINT, and ``nohup`` an ignored SIGHUP.
    """
    usual = {signal.SIGINT: signal.default_int_handler, signal.SIGTERM: signal.SIG_DFL}
    for name in ("SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            usual[getattr(signal, name)] = signal.SIG_DFL
    previous = {signum: signal.signal(signum, handler) for signum, handler in usual.items()}
    yield
    for signum, handler in previous.items():
        signal.signal(signum, handler)


def interrupt_once_reached(startup: Startup, signum: int) -> threading.Thread:
    def send() -> None:
        if wait_until(startup.marker.exists, timeout=30):
            _thread.interrupt_main(signum)

    thread = threading.Thread(target=send)
    thread.start()
    return thread


@pytest.mark.usefixtures("usual_signals")
def test_ctrl_c_ends_the_daemon_that_was_starting(startup: Startup) -> None:
    startup.inject(HANG_BEFORE_THE_LOCK)
    thread = interrupt_once_reached(startup, signal.SIGINT)
    with pytest.raises(KeyboardInterrupt):
        start_daemon(startup.config_path, timeout=60)
    thread.join()
    startup.assert_nothing_left()
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


@pytest.mark.usefixtures("usual_signals")
def test_termination_signal_ends_the_daemon_that_was_starting(startup: Startup) -> None:
    signum = signal.SIGBREAK if sys.platform == "win32" else signal.SIGTERM
    startup.inject(HANG_BEFORE_THE_LOCK)
    thread = interrupt_once_reached(startup, signum)
    with pytest.raises(SystemExit) as caught:
        start_daemon(startup.config_path, timeout=60)
    thread.join()
    assert caught.value.code == 128 + signum
    startup.assert_nothing_left()
    assert signal.getsignal(signum) == signal.SIG_DFL


@POSIX_ONLY
@pytest.mark.usefixtures("usual_signals")
@pytest.mark.parametrize(("name", "code"), [("SIGINT", 130), ("SIGTERM", 143), ("SIGHUP", 129)])
def test_command_ended_by_a_signal_leaves_nothing(startup: Startup, name: str, code: int) -> None:
    startup.inject(HANG_BEFORE_THE_LOCK)
    command = subprocess.Popen(
        [sys.executable, "-m", "cli.main", "start", "--config", str(startup.config_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    assert wait_until(startup.marker.exists, timeout=30)
    command.send_signal(getattr(signal, name))
    output, _ = command.communicate(timeout=30)
    assert command.returncode == code, output
    startup.assert_nothing_left()


@POSIX_ONLY
@pytest.mark.usefixtures("usual_signals")
def test_ignored_signal_does_not_end_the_start(startup: Startup) -> None:
    """``nohup amphi start``: closing the terminal must not undo it."""
    startup.inject("reached(); time.sleep(2)")
    signal.signal(signal.SIGHUP, signal.SIG_IGN)  # inherited by the command
    command = subprocess.Popen(
        [sys.executable, "-m", "cli.main", "start", "--config", str(startup.config_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    assert wait_until(startup.marker.exists, timeout=30)
    command.send_signal(signal.SIGHUP)
    output, _ = command.communicate(timeout=60)
    assert command.returncode == 0, output
    assert stop_daemon(startup.config_path) == "stopped"


@POSIX_ONLY
@pytest.mark.parametrize("fault", [HANG_BEFORE_THE_LOCK, "os._exit(7)"])
def test_caller_that_ignores_child_exits(startup: Startup, fault: str) -> None:
    """With SIGCHLD ignored, which is inherited, the kernel frees a dead child's PID at once."""
    startup.inject(fault)
    program = (
        "import signal, sys; from pathlib import Path; from cli.start import start_daemon;"
        "signal.signal(signal.SIGCHLD, signal.SIG_IGN);"
        "start_daemon(Path(sys.argv[1]), timeout=2)"
    )
    result = subprocess.run(
        [sys.executable, "-c", program, str(startup.config_path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1
    expected = "exited during startup" if "exit" in fault else "timed out"
    assert "DaemonControlError" in result.stderr and expected in result.stderr, result.stderr
    startup.assert_nothing_left()
