"""Linux containment through signals bound to a pidfd when the kernel provides one.

``pidfd_open`` plus ``pidfd_send_signal`` keeps the signal attached to the
process that was checked, instead of to a PID that may be reused. The identity
(PID, creation time, name) is verified before the pidfd is opened and again
after, so the pidfd is known to refer to the expected process.

Without pidfd support (kernel < 5.3 or Python < 3.9), ``psutil.Process.send_signal``
is used. psutil checks the creation time before signalling, but a small race
window remains; this is documented as a known limitation.
"""

from __future__ import annotations

import os
import signal

import psutil

from daemon.platform.base import (
    AccessDeniedError,
    ContainmentError,
    ProcessIdentity,
    ProtectionPolicy,
    read_identity,
    require_same_process,
)


class LinuxController:
    def __init__(self, policy: ProtectionPolicy) -> None:
        self.policy = policy

    def read(self, pid: int) -> ProcessIdentity:
        return read_identity(pid, self.policy)

    def suspend(self, identity: ProcessIdentity) -> None:
        self._signal(identity, _signal_number("SIGSTOP", 19))

    def resume(self, identity: ProcessIdentity) -> None:
        self._signal(identity, _signal_number("SIGCONT", 18))

    def terminate(self, identity: ProcessIdentity) -> None:
        self._signal(identity, _signal_number("SIGKILL", 9))

    def _signal(self, identity: ProcessIdentity, sig: int) -> None:
        try:
            proc = psutil.Process(identity.pid)
        except psutil.NoSuchProcess as exc:
            raise ContainmentError(f"process {identity.pid} does not exist") from exc
        require_same_process(proc, identity, self.policy)
        pidfd_open = getattr(os, "pidfd_open", None)
        pidfd_send = getattr(signal, "pidfd_send_signal", None)
        try:
            if pidfd_open is None or pidfd_send is None:
                proc.send_signal(sig)
                return
            try:
                fd = pidfd_open(identity.pid)
            except ProcessLookupError as exc:
                raise ContainmentError(f"process {identity.pid} exited before the action") from exc
            try:
                require_same_process(psutil.Process(identity.pid), identity, self.policy)
                pidfd_send(fd, sig)
            finally:
                os.close(fd)
        except (psutil.AccessDenied, PermissionError) as exc:
            raise AccessDeniedError(f"access denied for process {identity.pid}") from exc
        except (psutil.NoSuchProcess, ProcessLookupError) as exc:
            raise ContainmentError(f"process {identity.pid} exited before the action") from exc


def _signal_number(name: str, fallback: int) -> int:
    return int(getattr(signal, name, fallback))
