"""A launch is one unit: the launched process and what it creates end together, or not at all.

Real processes throughout. A fault that cannot be produced for real, such as Windows
refusing its own job, is injected at the operating system call.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import psutil
import pytest

import daemon.platform.launch as launch
from cli.start import DaemonControlError, start_daemon
from daemon.platform.launch import LaunchedProcess, TerminationError
from tests.conftest import CHILD_PYTHON, base_config, still_running, wait_until, write_config

pytestmark = pytest.mark.slow

LINUX_ONLY = pytest.mark.skipif(sys.platform != "linux", reason="Linux-only API")
WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only API")

SLEEP = "import time; time.sleep(600)"
# Arguments: how many more generations to start, this code, the file for every PID.
FAMILY = """
import os, subprocess, sys, time
generations, code, pids = int(sys.argv[1]), sys.argv[2], sys.argv[3]
with open(pids, "a") as handle:
    print(os.getpid(), file=handle)
if generations:
    nothing = subprocess.DEVNULL
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    command = [sys.executable, "-c", code, str(generations - 1), code, pids]
    subprocess.Popen(
        command, stdin=nothing, stdout=nothing, stderr=nothing, creationflags=no_window
    )
{then}
"""

Launch = Callable[..., LaunchedProcess]


@pytest.fixture
def output(tmp_path: Path) -> Path:
    return tmp_path / "output"


@pytest.fixture
def launch_python(tmp_path: Path, output: Path) -> Iterator[Launch]:
    launched: list[LaunchedProcess] = []

    def _launch(code: str, *arguments: str) -> LaunchedProcess:
        with output.open("ab") as handle:
            process = LaunchedProcess(
                [CHILD_PYTHON, "-c", code, *arguments], cwd=str(tmp_path), output=handle
            )
        launched.append(process)
        return process

    yield _launch
    for process in launched:
        process.terminate(10)
        process.release()


def family_in(pids: Path, count: int) -> list[int]:
    assert wait_until(lambda: pids.exists() and pids.read_text().count("\n") >= count, timeout=30)
    return [int(line) for line in pids.read_text().split()]


def running(processes: list[psutil.Process]) -> list[psutil.Process]:
    return [proc for proc in processes if still_running(proc.pid, proc.create_time())]


def test_terminate_ends_the_whole_family_and_nothing_else(
    launch_python: Launch, tmp_path: Path, spawn_child
) -> None:
    unrelated = spawn_child()  # started by the same parent, like another daemon's launch
    code = FAMILY.format(then="time.sleep(600)")
    process = launch_python(code, "2", code, str(tmp_path / "pids"))
    family = [psutil.Process(pid) for pid in family_in(tmp_path / "pids", 3)]
    assert family[0].pid == process.pid and len(running(family)) == 3
    process.terminate(10)
    assert running(family) == []
    assert unrelated.poll() is None


def test_terminate_reaches_children_whose_parent_has_exited(
    launch_python: Launch, tmp_path: Path
) -> None:
    code = FAMILY.format(then="time.sleep(0 if generations else 600)")
    process = launch_python(code, "1", code, str(tmp_path / "pids"))
    child = psutil.Process(family_in(tmp_path / "pids", 2)[1])
    assert wait_until(lambda: process.exit_code() == 0)
    assert running([child]) == [child]
    process.terminate(10)
    assert running([child]) == []


def test_terminate_when_the_process_has_already_exited(launch_python: Launch) -> None:
    process = launch_python("raise SystemExit(5)")
    assert wait_until(lambda: process.exit_code() is not None)
    assert process.exit_code() == 5
    process.terminate(10)
    process.terminate(10)  # and again, when the system no longer knows the process
    assert process.exit_code() == 5


def test_release_leaves_the_process_running(launch_python: Launch, tmp_path: Path) -> None:
    with (tmp_path / "other").open("ab") as handle:
        process = LaunchedProcess([CHILD_PYTHON, "-c", SLEEP], cwd=str(tmp_path), output=handle)
    proc = psutil.Process(process.pid)
    try:
        process.release()
        time.sleep(0.5)
        assert running([proc]) == [proc]
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_process_that_survives_is_reported_by_pid(
    launch_python: Launch, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = launch_python(SLEEP)
    with monkeypatch.context() as patch:
        if sys.platform == "win32":
            patch.setattr(launch._kernel32, "TerminateJobObject", lambda *_: 1)
        else:
            patch.setattr(os, "killpg", lambda *_: None)
        with pytest.raises(TerminationError, match=rf"PID {process.pid}\b"):
            process.terminate(0.3)
    assert process.exit_code() is None


@LINUX_ONLY
@pytest.mark.skipif(
    sys.platform != "win32" and os.geteuid() != 0, reason="needs root to give up its rights"
)
def test_real_permission_error_is_raised_and_nothing_is_ended(launch_python: Launch) -> None:
    process = launch_python(SLEEP)
    os.setresuid(65534, 65534, 0)  # nobody, until the saved user ID is taken back
    try:
        with pytest.raises(PermissionError):
            process.terminate(10)
    finally:
        os.setresuid(0, 0, 0)
    assert process.exit_code() is None


def test_daemon_that_may_not_be_ended_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start must not claim that it cleaned up when it could not."""
    config_path = write_config(tmp_path, base_config())
    pids: list[int] = []

    def denied(process: LaunchedProcess, _timeout: float) -> None:
        pids.append(process.pid)
        raise PermissionError(1, "Operation not permitted")

    with monkeypatch.context() as patch:
        patch.setattr(LaunchedProcess, "terminate", denied)
        # The daemon comes up, but it is not recognized as the one that was started.
        patch.setattr("cli.start._started_by", lambda *_: False)
        patch.setattr("cli.start.clear_leftover_metadata", lambda _state_dir: None)
        with pytest.raises(DaemonControlError) as caught:
            start_daemon(config_path, timeout=0.1)
    daemon = psutil.Process(pids[0])
    try:
        message = str(caught.value)
        assert "timed out" in message and "Operation not permitted" in message
        assert f"PID {daemon.pid} could not be ended and may still be running" in message
        assert running([daemon]) == [daemon]
    finally:
        members = [daemon, *daemon.children(recursive=True)]
        for proc in members:
            proc.kill()
        psutil.wait_procs(members, timeout=10)


# --- the launch itself fails after the process was created -----------------------------


def created_processes(monkeypatch: pytest.MonkeyPatch) -> list[psutil.Process]:
    created: list[psutil.Process] = []
    popen, identify = launch.subprocess.Popen, psutil.Process

    class Recorder(popen):  # type: ignore[misc, valid-type]
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, **kwargs)
            proc = identify(self.pid)
            proc.create_time()  # remembered by psutil, and needed after the process has ended
            created.append(proc)

    monkeypatch.setattr(launch.subprocess, "Popen", Recorder)
    return created


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_process_whose_identity_cannot_be_read_is_ended(
    launch_python: Launch, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = created_processes(monkeypatch)

    def unreadable(pid: int) -> psutil.Process:
        raise psutil.AccessDenied(pid)

    with monkeypatch.context() as patch:
        patch.setattr(launch.psutil, "Process", unreadable)
        with pytest.raises(psutil.AccessDenied):
            launch_python(SLEEP)
    assert len(created) == 1 and running(created) == []


@WINDOWS_ONLY
@pytest.mark.parametrize(
    ("library", "function", "result"),
    [("_kernel32", "AssignProcessToJobObject", 0), ("_ntdll", "NtResumeProcess", -1)],
)
def test_process_that_cannot_be_tracked_never_runs(
    launch_python: Launch,
    output: Path,
    monkeypatch: pytest.MonkeyPatch,
    library: str,
    function: str,
    result: int,
) -> None:
    created = created_processes(monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(getattr(launch, library), function, lambda *_: result)
        with pytest.raises(OSError):
            launch_python("print('ran', flush=True); " + SLEEP)
    assert len(created) == 1 and running(created) == []
    assert output.read_text() == ""


@WINDOWS_ONLY
def test_job_lists_the_launch_and_is_closed_with_it(tmp_path: Path, output: Path) -> None:
    with output.open("ab") as handle:
        process = LaunchedProcess([CHILD_PYTHON, "-c", SLEEP], cwd=str(tmp_path), output=handle)
    try:
        assert process._member_pids() == [process.pid]
        process.terminate(10)
        assert process._member_pids() == []
    finally:
        process.release()
    assert process._job is None
    process.release()
