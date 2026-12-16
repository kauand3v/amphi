"""Linux containment through signals bound to a pidfd when the kernel provides one.

``pidfd_open`` plus ``pidfd_send_signal`` keeps the signal attached to the
process that was checked, instead of to a PID that may be reused.
"""

from __future__ import annotations

import os
import signal

import psutil

from daemon.platform.base import (
    ProcessIdentity,
    ContainmentError,
    read_identity,
    require_same_process,
)


class LinuxController:
    def read(self, pid: int) -> ProcessIdentity:
        return read_identity(pid)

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
        require_same_process(proc, identity)
        pidfd_open = getattr(os, "pidfd_open", None)
        pidfd_send = getattr(signal, "pidfd_send_signal", None)
        if pidfd_open is None or pidfd_send is None:
            proc.send_signal(sig)
            return
        fd = pidfd_open(identity.pid)
        try:
            require_same_process(psutil.Process(identity.pid), identity)
            pidfd_send(fd, sig)
        finally:
            os.close(fd)


def _signal_number(name: str, fallback: int) -> int:
    value = getattr(signal, name, fallback)
    return int(value)
