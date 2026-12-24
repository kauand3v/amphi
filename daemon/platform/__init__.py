"""Platform adapters for manual process containment."""

from __future__ import annotations

import sys
from typing import Protocol

from daemon.platform.base import (
    AccessDeniedError,
    AuthorizationError,
    ContainmentError,
    ProcessIdentity,
    ProtectedProcessError,
    ProtectionPolicy,
)


class Controller(Protocol):
    def read(self, pid: int) -> ProcessIdentity: ...
    def suspend(self, identity: ProcessIdentity) -> None: ...
    def resume(self, identity: ProcessIdentity) -> None: ...
    def terminate(self, identity: ProcessIdentity) -> None: ...


def get_controller(policy: ProtectionPolicy) -> Controller:
    """Return the controller for the host operating system."""
    if sys.platform == "win32":
        from daemon.platform.windows import WindowsController

        return WindowsController(policy)
    if sys.platform.startswith("linux"):
        from daemon.platform.linux import LinuxController

        return LinuxController(policy)
    raise ContainmentError(f"containment is not supported on {sys.platform}")


__all__ = [
    "AccessDeniedError",
    "AuthorizationError",
    "ContainmentError",
    "Controller",
    "ProcessIdentity",
    "ProtectedProcessError",
    "ProtectionPolicy",
    "get_controller",
]
