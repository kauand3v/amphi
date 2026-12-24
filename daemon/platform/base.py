"""Process identity and protection checks used before any containment action.

A process is identified by PID **and** creation time. The process name is
checked too, but only as an extra consistency signal: names are easy to spoof,
so a protected *name* can only cause Amphi to refuse an action, never to allow one.

Protection is conservative. A target is refused when any of these hold:

* the PID is not a positive integer, or is a fixed system PID
  (PID 1 on POSIX, PID 2 on Linux, PIDs 0-4 on Windows);
* it is the Amphi CLI process itself or one of its ancestors (the shell that
  invoked it, and so on);
* it is the running Amphi daemon recorded in the configured state directory,
  or any process whose command line runs the ``daemon.run`` module with ``--config``;
* its name is on the built-in or configured protected-name list;
* its executable path is on the configured ``protected_executables`` list;
* on Linux, it is a kernel thread (a child of PID 2);
* on Windows, it runs as ``SYSTEM``, ``LOCAL SERVICE`` or ``NETWORK SERVICE``,
  or its owner cannot be read.

On Windows the target must also belong to the user who runs Amphi. That is
decided by comparing token SIDs, in :mod:`daemon.platform.windows`.
"""

from __future__ import annotations

import math
import os
import sys
from dataclasses import dataclass

import psutil

from daemon.config import ContainmentSettings, normalize_executable
from daemon.state import CREATE_TIME_TOLERANCE_SECONDS

# Names that would destabilize the host if suspended or terminated. This list is
# refusal-only: matching it blocks an action; not matching it proves nothing.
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
        "systemd-journald",
        "systemd-logind",
        "dbus-daemon",
        "sshd",
    }
)

WINDOWS_SERVICE_ACCOUNTS = frozenset(
    {
        "nt authority\\system",
        "nt authority\\local service",
        "nt authority\\network service",
    }
)

DAEMON_MODULE_MARKER = "daemon.run"


class ContainmentError(RuntimeError):
    """A containment action could not be performed safely."""


class ProtectedProcessError(ContainmentError):
    """The target is protected and Amphi refuses to act on it."""


class AccessDeniedError(ContainmentError):
    """The operating system denied access to the target process."""

    denied_by = "operating_system"


class AuthorizationError(AccessDeniedError):
    """Amphi's ownership policy denied the action, whatever the OS would allow."""

    denied_by = "amphi"

    def __init__(self, message: str, *, target_owner_sid: str | None = None) -> None:
        super().__init__(message)
        self.target_owner_sid = target_owner_sid


def same_create_time(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=0.0, abs_tol=CREATE_TIME_TOLERANCE_SECONDS)


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    name: str
    create_time: float
    exe: str | None = None
    username: str | None = None
    ppid: int | None = None
    owner_sid: str | None = None  # Windows only, read from the process token

    def matches(self, other: ProcessIdentity) -> bool:
        return (
            self.pid == other.pid
            and self.name.lower() == other.name.lower()
            and same_create_time(self.create_time, other.create_time)
        )

    def as_record(self) -> dict[str, object]:
        record: dict[str, object] = {
            "target_pid": self.pid,
            "target_name": self.name,
            "target_create_time": self.create_time,
            "target_exe": self.exe,
            "target_username": self.username,
            "target_ppid": self.ppid,
        }
        if self.owner_sid is not None:
            record["target_owner_sid"] = self.owner_sid
        return record


@dataclass(frozen=True)
class ProtectionPolicy:
    """Everything a controller needs to decide whether a target may be touched."""

    protected_names: frozenset[str] = PROTECTED_NAMES
    protected_executables: frozenset[str] = frozenset()
    # (pid, create_time) pairs that must never be targeted: the CLI, its
    # ancestors and the running daemon. create_time None matches any process
    # with that PID (used when the creation time could not be read).
    protected_identities: tuple[tuple[int, float | None], ...] = ()

    @classmethod
    def build(
        cls,
        settings: ContainmentSettings | None = None,
        *,
        daemon_identity: tuple[int, float] | None = None,
        include_actor: bool = True,
    ) -> ProtectionPolicy:
        names = set(PROTECTED_NAMES)
        exes: set[str] = set()
        if settings is not None:
            names.update(name.lower() for name in settings.protected_names)
            exes.update(settings.protected_executables)
        identities: list[tuple[int, float | None]] = []
        if include_actor:
            identities.extend(actor_lineage())
        if daemon_identity is not None:
            identities.append(daemon_identity)
        return cls(
            protected_names=frozenset(names),
            protected_executables=frozenset(exes),
            protected_identities=tuple(identities),
        )


def actor_lineage() -> list[tuple[int, float | None]]:
    """Return (pid, create_time) for this process and every readable ancestor."""
    try:
        me = psutil.Process()
        chain = [me, *me.parents()]
    except psutil.Error:
        return [(os.getpid(), None)]
    lineage: list[tuple[int, float | None]] = []
    for proc in chain:
        try:
            lineage.append((proc.pid, float(proc.create_time())))
        except psutil.Error:
            lineage.append((proc.pid, None))
    return lineage


def reject_protected_pid(pid: int) -> None:
    """Reject PIDs that address host-critical processes before opening them."""
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        raise ContainmentError("PID must be a positive integer")
    if sys.platform == "win32" and pid <= 4:
        raise ProtectedProcessError(f"refusing to act on protected system PID {pid}")
    if sys.platform != "win32" and pid == 1:
        raise ProtectedProcessError("refusing to act on PID 1")
    if sys.platform.startswith("linux") and pid == 2:
        raise ProtectedProcessError("refusing to act on the kernel thread daemon (PID 2)")


def assert_actionable(identity: ProcessIdentity, policy: ProtectionPolicy) -> None:
    """Raise :class:`ProtectedProcessError` unless ``identity`` may be acted on."""
    reject_protected_pid(identity.pid)
    for pid, create_time in policy.protected_identities:
        if identity.pid == pid and (
            create_time is None or same_create_time(identity.create_time, create_time)
        ):
            raise ProtectedProcessError(
                f"refusing to act on PID {identity.pid}: it is the Amphi daemon, "
                "the Amphi CLI or one of the CLI's parent processes"
            )
    if identity.name.lower() in policy.protected_names:
        raise ProtectedProcessError(f"refusing to act on protected process {identity.name}")
    if identity.exe and normalize_executable(identity.exe) in policy.protected_executables:
        raise ProtectedProcessError(f"refusing to act on protected executable {identity.exe}")
    if sys.platform.startswith("linux") and identity.ppid == 2:
        raise ProtectedProcessError(f"refusing to act on kernel thread {identity.name}")
    if sys.platform == "win32":
        if identity.username is None:
            raise ProtectedProcessError(
                f"refusing to act on PID {identity.pid}: its owner cannot be verified"
            )
        if identity.username.lower() in WINDOWS_SERVICE_ACCOUNTS:
            raise ProtectedProcessError(
                f"refusing to act on PID {identity.pid}: it runs as {identity.username}"
            )


def _optional_str(proc: psutil.Process, attr: str) -> str | None:
    try:
        value = getattr(proc, attr)()
    except (psutil.AccessDenied, psutil.ZombieProcess, OSError):
        return None
    return str(value) if value else None


def snapshot_identity(proc: psutil.Process) -> ProcessIdentity:
    """Read the identity of a ``psutil.Process``. Optional fields may be None."""
    name = proc.name()
    create_time = float(proc.create_time())
    try:
        ppid: int | None = int(proc.ppid())
    except (psutil.AccessDenied, psutil.ZombieProcess, OSError):
        ppid = None
    return ProcessIdentity(
        pid=proc.pid,
        name=name,
        create_time=create_time,
        exe=_optional_str(proc, "exe"),
        username=_optional_str(proc, "username"),
        ppid=ppid,
    )


def runs_amphi_daemon(proc: psutil.Process) -> bool:
    try:
        cmdline = proc.cmdline()
    except (psutil.Error, OSError):
        return False
    return DAEMON_MODULE_MARKER in cmdline and "--config" in cmdline


def read_identity(pid: int, policy: ProtectionPolicy) -> ProcessIdentity:
    """Look up ``pid`` and refuse it if it is protected."""
    reject_protected_pid(pid)
    try:
        proc = psutil.Process(pid)
        identity = snapshot_identity(proc)
    except psutil.NoSuchProcess as exc:
        raise ContainmentError(f"process {pid} does not exist") from exc
    except psutil.AccessDenied as exc:
        raise AccessDeniedError(f"access denied reading process {pid}") from exc
    except psutil.Error as exc:
        raise ContainmentError(f"cannot read process {pid}: {exc}") from exc
    assert_actionable(identity, policy)
    if runs_amphi_daemon(proc):
        raise ProtectedProcessError(f"refusing to act on PID {pid}: it runs the Amphi daemon")
    return identity


def require_same_process(
    proc: psutil.Process, expected: ProcessIdentity, policy: ProtectionPolicy
) -> ProcessIdentity:
    """Fail closed when the open process is not the one the caller named."""
    try:
        current = snapshot_identity(proc)
    except psutil.NoSuchProcess as exc:
        raise ContainmentError(f"process {expected.pid} exited before the action") from exc
    except psutil.AccessDenied as exc:
        raise AccessDeniedError(f"access denied for process {expected.pid}") from exc
    except psutil.Error as exc:
        raise ContainmentError(f"process {expected.pid} changed before the action") from exc
    if not expected.matches(current):
        raise ContainmentError(
            f"process identity for PID {expected.pid} changed; refusing action to avoid PID reuse"
        )
    assert_actionable(current, policy)
    return current
