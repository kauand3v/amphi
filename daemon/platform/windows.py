"""Windows containment through the process handle psutil opens.

On Windows, ``psutil.Process`` holds a process handle. Subsequent suspend,
resume, and terminate calls use that handle, so a recycled PID does not receive
the action as long as the create-time check passes before the call.
"""

from __future__ import annotations

import psutil

from daemon.platform.base import ContainmentError, ProcessIdentity, read_identity, require_same_process


class WindowsController:
    def read(self, pid: int) -> ProcessIdentity:
        return read_identity(pid)

    def suspend(self, identity: ProcessIdentity) -> None:
        self._act(identity, "suspend")

    def resume(self, identity: ProcessIdentity) -> None:
        self._act(identity, "resume")

    def terminate(self, identity: ProcessIdentity) -> None:
        self._act(identity, "kill")

    def _act(self, identity: ProcessIdentity, method_name: str) -> None:
        try:
            proc = psutil.Process(identity.pid)
        except psutil.NoSuchProcess as exc:
            raise ContainmentError(f"process {identity.pid} does not exist") from exc
        except psutil.AccessDenied as exc:
            raise ContainmentError(f"access denied for process {identity.pid}") from exc
        require_same_process(proc, identity)
        method = getattr(proc, method_name)
        try:
            method()
        except psutil.AccessDenied as exc:
            raise ContainmentError(f"access denied for process {identity.pid}") from exc
        except psutil.NoSuchProcess as exc:
            raise ContainmentError(f"process {identity.pid} exited before the action") from exc
        except psutil.Error as exc:
            raise ContainmentError(f"containment failed for process {identity.pid}: {exc}") from exc
