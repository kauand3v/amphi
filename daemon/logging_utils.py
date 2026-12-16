"""Structured JSONL logging with rotation.

Every record is one JSON object per line with a common envelope:

``schema_version``, ``event_id``, ``timestamp`` (UTC, ISO 8601), ``level``,
``stream``, ``event``, ``message``, ``host`` and ``logger``. Event-specific
fields follow. ``stream`` is one of :data:`STREAMS`.

The daemon log (``logging.file``) carries the ``monitoring``, ``lifecycle``
and ``error`` streams. Containment audit records go to a separate file
(``logging.audit_file``) through :func:`configure_audit_logging`.
"""

from __future__ import annotations

import json
import logging
import socket
import uuid
from datetime import datetime, timezone
from io import TextIOWrapper
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from daemon.config import LoggingSettings
from daemon.secure_fs import ensure_private_dir, private_opener

LOGGER_NAME = "amphi"
AUDIT_LOGGER_NAME = "amphi.audit"
SCHEMA_VERSION = "amphi.event.v0"
STREAMS = frozenset({"monitoring", "lifecycle", "audit", "error"})


class JsonlFormatter(logging.Formatter):
    """Format one log record as a single JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        fields = getattr(record, "event_fields", None)
        extra: dict[str, Any] = dict(fields) if isinstance(fields, dict) else {}
        stream = extra.pop("stream", None)
        if stream not in STREAMS:
            stream = "error" if record.levelno >= logging.ERROR else "lifecycle"
        payload: dict[str, object] = {
            "schema_version": SCHEMA_VERSION,
            "event_id": str(uuid.uuid4()),
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "stream": stream,
            "event": extra.pop("event", "internal_error" if stream == "error" else "log"),
            "message": record.getMessage(),
            "host": socket.gethostname(),
            "logger": record.name,
        }
        for key, value in extra.items():
            payload.setdefault(key, value)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, separators=(",", ":"))


class PrivateRotatingFileHandler(RotatingFileHandler):
    """Rotating handler that creates its files through :func:`private_opener`.

    POSIX: files are ``0600`` from creation, symlinks are refused, and an
    existing file with looser permissions is tightened. Windows: files inherit
    the private DACL of the log directory Amphi created. Errors propagate.
    """

    def _open(self) -> TextIOWrapper:
        stream = open(  # noqa: SIM115
            self.baseFilename,
            self.mode,
            encoding=self.encoding,
            errors=self.errors,
            opener=private_opener,
        )
        if not isinstance(stream, TextIOWrapper):  # mode is always text ("a")
            stream.close()
            raise TypeError("log handler must open the file in text mode")
        return stream


class StrictRotatingFileHandler(PrivateRotatingFileHandler):
    """Audit handler that raises instead of silently dropping a record.

    ``logging`` normally swallows write errors. Containment must not proceed
    if its audit record could not be written, so errors propagate to the caller.
    """

    def handleError(self, record: logging.LogRecord) -> None:  # noqa: N802
        raise


def _handler(path: Path, settings: LoggingSettings, *, strict: bool = False) -> logging.Handler:
    ensure_private_dir(path.parent)
    handler_class = StrictRotatingFileHandler if strict else PrivateRotatingFileHandler
    handler = handler_class(
        path,
        maxBytes=settings.max_bytes,
        backupCount=settings.backup_count,
        encoding="utf-8",
    )
    handler.setFormatter(JsonlFormatter())
    return handler


def configure_logging(settings: LoggingSettings) -> logging.Logger:
    """Attach a rotating JSONL handler to the Amphi daemon logger.

    Existing Amphi handlers are closed first so repeated configuration in tests
    does not leak file descriptors or duplicate events.
    """
    shutdown_logging()
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(settings.level)
    logger.addHandler(_handler(settings.file, settings))
    logger.propagate = False
    return logger


def configure_audit_logging(settings: LoggingSettings) -> logging.Logger:
    """Return a logger that writes containment audit records to ``audit_path``.

    Audit records are always written at INFO or above regardless of
    ``logging.level``.
    """
    logger = logging.getLogger(AUDIT_LOGGER_NAME)
    _close_handlers(logger)
    logger.setLevel(logging.INFO)
    logger.addHandler(_handler(settings.audit_path, settings, strict=True))
    logger.propagate = False
    return logger


def _close_handlers(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


def shutdown_audit_logging() -> None:
    _close_handlers(logging.getLogger(AUDIT_LOGGER_NAME))


def shutdown_logging() -> None:
    _close_handlers(logging.getLogger(LOGGER_NAME))
    _close_handlers(logging.getLogger(AUDIT_LOGGER_NAME))


def log_event(logger: logging.Logger, level: int, message: str, **fields: object) -> None:
    """Log one structured event. Pass ``exc_info=True`` to attach the current exception."""
    exc_info = bool(fields.pop("exc_info", False))
    logger.log(level, message, exc_info=exc_info, extra={"event_fields": fields})
