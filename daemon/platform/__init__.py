"""Platform adapters for manual process containment."""

from __future__ import annotations

import sys

from daemon.platform.base import ContainmentError, ProcessIdentity, ProtectedProcessError


def get_controller():
    """Return the controller for the host operating system."""
    if sys.platform == "win32":
        from daemon.platform.windows import WindowsController

        return WindowsController()
    if sys.platform.startswith("linux"):
        from daemon.platform.linux import LinuxController

        return LinuxController()
    raise ContainmentError(f"unsupported platform: {sys.platform}")


__all__ = [
    "ContainmentError",
    "ProcessIdentity",
    "ProtectedProcessError",
    "get_controller",
]
