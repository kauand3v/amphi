"""Launch the daemon so that everything the launch created can be ended again.

``amphi start`` may only report a failure once nothing of that attempt is left. The PID
alone cannot promise that: the PID can be reused, and a virtual environment's
``python.exe`` on Windows runs the real interpreter as a second process. Therefore each
launch is one unit that the operating system keeps track of:

POSIX
    The daemon leads its own session and process group. The group is signalled only while
    its leader is a child that this process has not reaped, because until then the kernel
    does not give its PID, which is also the group's ID, to anything else.

Windows
    The daemon is created suspended, put into a new job object, and only then allowed to
    run. Processes that it creates belong to the job too, so ending the job ends exactly
    what this launch created. The job has no limits: it does nothing once the start has
    succeeded, and closing its handle does not affect the daemon.

Nothing here looks at PID files, names or command lines, so another daemon, or a process
that got a reused PID, cannot be hit by mistake.
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Sequence
from typing import IO

import psutil

from daemon.platform.base import same_create_time

POLL_SECONDS = 0.02


class TerminationError(RuntimeError):
    """Some processes of a launch may still be running."""


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    from daemon.platform.win_security import private_process_creation

    _CREATE_SUSPENDED = 0x00000004
    _SYNCHRONIZE = 0x00100000
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _JOB_OBJECT_BASIC_PROCESS_ID_LIST = 3
    _ERROR_MORE_DATA = 234
    _WAIT_OBJECT_0 = 0
    _TERMINATED_EXIT_CODE = 1

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll")

    _kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _kernel32.TerminateJobObject.restype = wintypes.BOOL
    _kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    _kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    _kernel32.IsProcessInJob.argtypes = [
        wintypes.HANDLE,
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.BOOL),
    ]
    _kernel32.IsProcessInJob.restype = wintypes.BOOL
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    # Undocumented but long-standing; daemon.platform.windows relies on it too. Popen
    # closes the thread handle that the documented ResumeThread would need.
    _ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    _ntdll.NtResumeProcess.restype = wintypes.LONG

    def _last_error() -> OSError:
        return ctypes.WinError(ctypes.get_last_error())

    class LaunchedProcess:
        """A detached process, together with every process that it creates."""

        def __init__(self, command: Sequence[str], *, cwd: str, output: IO[bytes]) -> None:
            self._job: int | None = None
            process: subprocess.Popen[bytes] | None = None
            try:
                with private_process_creation():  # nobody else may open the daemon process
                    self._job = _kernel32.CreateJobObjectW(None, None)
                    if not self._job:
                        raise _last_error()
                    process = subprocess.Popen(
                        command,
                        cwd=cwd,
                        stdin=subprocess.DEVNULL,
                        stdout=output,
                        stderr=output,
                        close_fds=True,
                        creationflags=subprocess.DETACHED_PROCESS
                        | subprocess.CREATE_NEW_PROCESS_GROUP
                        | _CREATE_SUSPENDED,
                    )
                handle = int(process._handle)  # type: ignore[attr-defined]
                if not _kernel32.AssignProcessToJobObject(self._job, handle):
                    raise _last_error()
                status = _ntdll.NtResumeProcess(handle)
                if status < 0:
                    raise OSError(f"cannot resume the daemon: NTSTATUS {status & 0xFFFFFFFF:#010x}")
            except BaseException:
                if process is not None:  # it has not run, so it has no children
                    process.kill()
                    process.wait(timeout=10)
                self.release()
                raise
            self._process = process
            self.pid = process.pid

        def exit_code(self) -> int | None:
            """The exit code of the launched process, or None while it is running."""
            return self._process.poll()

        def terminate(self, timeout: float) -> None:
            """End every process of the job and wait until they are gone."""
            deadline = time.monotonic() + timeout
            # A process leaves the job's list before Windows has released its files and
            # locks. Its handle tells when it is really gone.
            handles = self._open_members()
            try:
                while True:
                    if not _kernel32.TerminateJobObject(self._job, _TERMINATED_EXIT_CODE):
                        raise _last_error()
                    running = set(self._member_pids())
                    running.update(
                        pid
                        for pid, handle in handles.items()
                        if _kernel32.WaitForSingleObject(handle, 0) != _WAIT_OBJECT_0
                    )
                    if not running and self._process.poll() is not None:
                        return
                    if time.monotonic() >= deadline:
                        raise TerminationError(_still_running(running or {self.pid}, timeout))
                    time.sleep(POLL_SECONDS)
            finally:
                for handle in handles.values():
                    _kernel32.CloseHandle(handle)

        def release(self) -> None:
            """Stop keeping track. Processes that are running keep running."""
            job, self._job = self._job, None
            if job:
                _kernel32.CloseHandle(job)

        def _member_pids(self) -> list[int]:
            capacity = 64
            while True:

                class ProcessIdList(ctypes.Structure):
                    _fields_ = [
                        ("assigned", wintypes.DWORD),
                        ("listed", wintypes.DWORD),
                        ("pids", ctypes.c_size_t * capacity),
                    ]

                result = ProcessIdList()
                if _kernel32.QueryInformationJobObject(
                    self._job,
                    _JOB_OBJECT_BASIC_PROCESS_ID_LIST,
                    ctypes.byref(result),
                    ctypes.sizeof(result),
                    None,
                ):
                    return [int(pid) for pid in result.pids[: result.listed]]
                if ctypes.get_last_error() != _ERROR_MORE_DATA:
                    raise _last_error()
                capacity *= 4

        def _open_members(self) -> dict[int, int]:
            handles: dict[int, int] = {}
            for pid in self._member_pids():
                handle = _kernel32.OpenProcess(
                    _SYNCHRONIZE | _PROCESS_QUERY_LIMITED_INFORMATION, False, pid
                )
                if not handle:
                    continue  # it has just exited; the job's list is checked again
                ours = wintypes.BOOL()
                if _kernel32.IsProcessInJob(handle, self._job, ctypes.byref(ours)) and ours:
                    handles[pid] = handle
                else:
                    _kernel32.CloseHandle(handle)
            return handles

else:
    import os
    import signal

    class LaunchedProcess:
        """A detached process, together with every process in its process group."""

        def __init__(self, command: Sequence[str], *, cwd: str, output: IO[bytes]) -> None:
            self._process = subprocess.Popen(
                command,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
                close_fds=True,
                start_new_session=True,
            )
            self.pid = self._process.pid
            self._create_time: float | None = None
            try:
                self._create_time = float(psutil.Process(self.pid).create_time())
            except psutil.NoSuchProcess:
                pass  # only if this process ignores SIGCHLD and the daemon has already exited
            except BaseException:
                self._process.kill()
                self._process.wait(timeout=10)
                raise

        def exit_code(self) -> int | None:
            """The exit code of the launched process, or None while it is running.

            Does not reap it, unlike ``Popen.poll``: its PID must stay reserved until
            :meth:`terminate` has dealt with the process group.
            """
            try:
                status = os.waitid(os.P_PID, self.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            except ChildProcessError:  # this process ignores SIGCHLD, so nobody can know the code
                return self._process.poll()
            if status is None:
                return None
            return status.si_status if status.si_code == os.CLD_EXITED else -status.si_status

        def terminate(self, timeout: float) -> None:
            """End every process of the group and wait until they are gone."""
            deadline = time.monotonic() + timeout
            if self._leads_its_group():
                os.killpg(self.pid, signal.SIGKILL)
                while running := self._group_members():
                    if time.monotonic() >= deadline:
                        raise TerminationError(_still_running(running, timeout))
                    time.sleep(POLL_SECONDS)
            try:
                self._process.wait(timeout=max(deadline - time.monotonic(), 1.0))
            except subprocess.TimeoutExpired as exc:
                raise TerminationError(_still_running({self.pid}, timeout)) from exc

        def release(self) -> None:
            """Stop keeping track. Processes that are running keep running."""

        def _leads_its_group(self) -> bool:
            """Whether the PID, and so the group ID, still belongs to the launched process."""
            if self._create_time is None or self._process.returncode is not None:
                return False
            try:
                actual = float(psutil.Process(self.pid).create_time())
            except psutil.NoSuchProcess:
                return False
            return same_create_time(actual, self._create_time)

        def _group_members(self) -> set[int]:
            members = set()
            for pid in psutil.pids():
                try:
                    if os.getpgid(pid) != self.pid:
                        continue
                    status = psutil.Process(pid).status()
                except (ProcessLookupError, PermissionError, psutil.Error):
                    continue  # it has exited, or belongs to somebody else
                if status not in (psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD):
                    members.add(pid)
            return members


def _still_running(pids: set[int], timeout: float) -> str:
    listed = ", ".join(str(pid) for pid in sorted(pids))
    return f"still running {timeout:g} seconds after it was told to end: PID {listed}"
