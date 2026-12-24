"""Manual process suspend, resume, and terminate, with an audit trail.

These actions are never invoked by the monitoring loop. Every attempt, including
refusals and dry runs, writes JSONL records to the containment audit log
(``logging.audit_file``). If the audit log cannot be written, no action is taken.
"""

from __future__ import annotations

import getpass
import logging
import os
import socket
import sys
import uuid
from dataclasses import dataclass

import psutil

from daemon.config import AmphiConfig
from daemon.logging_utils import configure_audit_logging, log_event, shutdown_audit_logging
from daemon.platform import Controller, get_controller
from daemon.platform.base import (
    AccessDeniedError,
    AuthorizationError,
    ContainmentError,
    ProcessIdentity,
    ProtectedProcessError,
    ProtectionPolicy,
)
from daemon.state import running_metadata

ACTIONS = frozenset({"suspend", "resume", "kill"})
MAX_REASON_LENGTH = 500


@dataclass(frozen=True)
class IsolationResult:
    identity: ProcessIdentity
    action: str
    action_id: str
    dry_run: bool


def is_elevated() -> bool | None:
    """True as root or with an elevated administrator token. None if Windows cannot say."""
    if sys.platform == "win32":
        import ctypes

        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except (AttributeError, OSError):
            return None
    return os.geteuid() == 0


def actor_identity() -> dict[str, object]:
    """Who is asking: OS user, privilege, CLI PID and host. Never secrets or env vars."""
    try:
        user = psutil.Process().username()
    except (psutil.Error, OSError):
        try:
            user = getpass.getuser()
        except (KeyError, OSError):
            user = "unknown"
    actor: dict[str, object] = {
        "actor_user": user,
        "actor_pid": os.getpid(),
        "actor_host": socket.gethostname(),
        "actor_elevated": is_elevated(),
    }
    if sys.platform == "win32":
        from daemon.platform.win_security import effective_user_sid

        try:
            actor["actor_sid"] = effective_user_sid()
        except OSError:
            actor["actor_sid"] = None  # recorded as unknown; the action itself is refused
    else:
        actor["actor_uid"] = os.getuid()
        actor["actor_euid"] = os.geteuid()
    return actor


def build_policy(config: AmphiConfig) -> ProtectionPolicy:
    daemon = running_metadata(config.daemon.state_dir)
    daemon_identity = None
    if daemon is not None:
        daemon_identity = (int(daemon["pid"]), float(daemon["create_time"]))
    return ProtectionPolicy.build(config.containment, daemon_identity=daemon_identity)


def _result_for(exc: ContainmentError) -> str:
    if isinstance(exc, ProtectedProcessError):
        return "refused"
    if isinstance(exc, AccessDeniedError):
        return "access_denied"
    return "failed"


def _denial_fields(exc: ContainmentError) -> dict[str, object]:
    """Which layer denied access, and whose process it was when Amphi knows."""
    fields: dict[str, object] = {}
    if isinstance(exc, AccessDeniedError):
        fields["denied_by"] = exc.denied_by
    if isinstance(exc, AuthorizationError) and exc.target_owner_sid is not None:
        fields["target_owner_sid"] = exc.target_owner_sid
    return fields


def isolate_process(
    pid: int,
    action: str,
    *,
    config: AmphiConfig,
    reason: str,
    dry_run: bool = False,
    controller: Controller | None = None,
) -> IsolationResult:
    """Validate the target, audit the request, then act (unless ``dry_run``)."""
    if action not in ACTIONS:
        allowed = ", ".join(sorted(ACTIONS))
        raise ValueError(f"unsupported action {action!r}; expected one of: {allowed}")
    reason = reason.strip()
    if not reason:
        raise ValueError("a reason is required")
    if len(reason) > MAX_REASON_LENGTH or "\x00" in reason:
        raise ValueError(f"reason must be at most {MAX_REASON_LENGTH} printable characters")

    try:
        audit = configure_audit_logging(config.logging)
    except OSError as exc:
        raise ContainmentError(f"audit log unavailable, refusing action: {exc}") from exc

    action_id = str(uuid.uuid4())
    common: dict[str, object] = {
        "stream": "audit",
        "action_id": action_id,
        "requested_action": action,
        "reason": reason,
        "dry_run": dry_run,
        **actor_identity(),
    }

    def record(level: int, event: str, message: str, **fields: object) -> None:
        log_event(audit, level, message, event=event, **common, **fields)

    try:
        try:
            policy = build_policy(config)
            ctl = controller if controller is not None else get_controller(policy)
            identity = ctl.read(pid)
        except ContainmentError as exc:
            record(
                logging.WARNING,
                "containment_" + _result_for(exc),
                f"{action} not performed",
                target_pid=pid,
                result=_result_for(exc),
                error=str(exc),
                **_denial_fields(exc),
            )
            raise

        try:
            record(
                logging.INFO,
                "containment_requested",
                f"{action} requested",
                result="pending",
                **identity.as_record(),
            )
        except Exception as exc:
            raise ContainmentError(f"audit log write failed, refusing action: {exc}") from exc

        if dry_run:
            record(
                logging.INFO,
                "containment_dry_run",
                f"{action} validated (dry run, not performed)",
                result="dry_run",
                **identity.as_record(),
            )
            return IsolationResult(identity, action, action_id, True)

        try:
            if action == "suspend":
                ctl.suspend(identity)
            elif action == "resume":
                ctl.resume(identity)
            else:
                ctl.terminate(identity)
        except ContainmentError as exc:
            record(
                logging.WARNING,
                "containment_" + _result_for(exc),
                f"{action} not performed",
                result=_result_for(exc),
                error=str(exc),
                **{**identity.as_record(), **_denial_fields(exc)},
            )
            raise
        except Exception as exc:
            record(
                logging.ERROR,
                "containment_failed",
                f"{action} failed",
                result="failed",
                error=f"{type(exc).__name__}: {exc}",
                **identity.as_record(),
            )
            raise ContainmentError(f"{action} failed for PID {pid}: {exc}") from exc

        try:
            record(
                logging.INFO,
                "containment_completed",
                f"{action} completed",
                result="success",
                **identity.as_record(),
            )
        except Exception as exc:
            raise ContainmentError(
                f"{action} WAS applied to PID {pid}, but the audit record of its completion "
                f"could not be written: {exc}"
            ) from exc
        return IsolationResult(identity, action, action_id, False)
    finally:
        shutdown_audit_logging()
