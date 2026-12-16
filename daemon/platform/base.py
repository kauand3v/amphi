"""Shared process identity checks used before any containment action."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass

import psutil

from daemon.state import CREATE_TIME_TOLERANCE_SECONDS

# Names that would destabilize the host if suspended or terminated.
PROTECTED_NAMES = frozenset(
    {
        "system",
        "idle",
        "registry",
        "secure system",
        "memory compression",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "services.exe",
        "lsass.exe",
        "lsaiso.exe",
        "winlogon.exe",
        "fontdrvhost.exe",
        "dwm.exe",
        "svchost.exe",
        "systemd",
        "init",
        "kthreadd",
    }
)


class ContainmentError(RuntimeError):
    """A containment action could not be performed safely."""


class ProtectedProcessError(ContainmentError):
    """The target is on the protected-process denylist."""


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    name: str
    create_time: float

    def matches(self, other: ProcessIdentity) -> bool:
        return (
            self.pid == other.pid
            and self.name.lower() == other.name.lower()
            and math.isclose(
                self.create_time,
                other.create_time,
                rel_tol=0.0,
                abs_tol=CREATE_TIME_TOLERANCE_SECONDS,
            )
        )


def reject_protected_pid(pid: int) -> None:
    """Reject PIDs that address host-critical processes before opening them."""
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        raise ContainmentError("PID must be a positive integer")
    if os.name == "nt" and pid <= 4:
        raise ProtectedProcessError(f"refusing to act on protected system PID {pid}")
    if os.name != "nt" and pid == 1:
        raise ProtectedProcessError("refusing to act on PID 1")


def assert_actionable(identity: ProcessIdentity, *, actor_pid: int | None = None) -> None:
    reject_protected_pid(identity.pid)
    if actor_pid is not None and identity.pid == actor_pid:
        raise ProtectedProcessError("refusing to act on the Amphi process")
    if identity.name.lower() in PROTECTED_NAMES:
        raise ProtectedProcessError(f"refusing to act on protected process {identity.name}")


def read_identity(pid: int) -> ProcessIdentity:
    reject_protected_pid(pid)
    try:
        proc = psutil.Process(pid)
        name = proc.name()
        create_time = float(proc.create_time())
    except psutil.NoSuchProcess as exc:
        raise ContainmentError(f"process {pid} does not exist") from exc
    except psutil.AccessDenied as exc:
        raise ContainmentError(f"access denied reading process {pid}") from exc
    except psutil.Error as exc:
        raise ContainmentError(f"cannot read process {pid}: {exc}") from exc
    identity = ProcessIdentity(pid=pid, name=name, create_time=create_time)
    assert_actionable(identity, actor_pid=os.getpid())
    return identity


def require_same_process(proc: psutil.Process, expected: ProcessIdentity) -> None:
    """Fail closed when the open process is not the one the caller named."""
    try:
        current = ProcessIdentity(
            pid=proc.pid,
            name=proc.name(),
            create_time=float(proc.create_time()),
        )
    except psutil.Error as exc:
        raise ContainmentError(f"process {expected.pid} changed before the action") from exc
    if not expected.matches(current):
        raise ContainmentError(
            f"process identity for PID {expected.pid} changed; refusing action to avoid PID reuse"
        )
    assert_actionable(current, actor_pid=os.getpid())
