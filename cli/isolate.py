"""Manual process suspend, resume, and terminate.

These actions are never invoked by the monitoring loop. ``kill`` is destructive
and must be requested explicitly. Protected system processes are refused.
"""

from __future__ import annotations

from daemon.platform import get_controller
from daemon.platform.base import ProcessIdentity

ACTIONS = frozenset({"suspend", "resume", "kill"})


def isolate_process(pid: int, action: str = "suspend") -> ProcessIdentity:
    if action not in ACTIONS:
        allowed = ", ".join(sorted(ACTIONS))
        raise ValueError(f"unsupported action {action!r}; expected one of: {allowed}")
    controller = get_controller()
    identity = controller.read(pid)
    if action == "suspend":
        controller.suspend(identity)
    elif action == "resume":
        controller.resume(identity)
    else:
        controller.terminate(identity)
    return identity
