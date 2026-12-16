"""Structured JSONL logging with rotation."""

from __future__ import annotations

import json
import logging
import socket
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

from daemon.config import LoggingSettings

LOGGER_NAME = "amphi"


class JsonlFormatter(logging.Formatter):
    """Format one log record as a single JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "host": socket.gethostname(),
        }
        fields = getattr(record, "event_fields", None)
        if isinstance(fields, dict):
            payload.update(fields)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, separators=(",", ":"))


def configure_logging(settings: LoggingSettings) -> logging.Logger:
    """Attach a rotating JSONL handler to the Amphi logger.

    Existing Amphi handlers are closed first so repeated configuration in tests
    does not leak file descriptors or duplicate events.
    """
    shutdown_logging()
    settings.file.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(settings.level)
    handler = RotatingFileHandler(
        settings.file,
        maxBytes=settings.max_bytes,
        backupCount=settings.backup_count,
        encoding="utf-8",
    )
    handler.setFormatter(JsonlFormatter())
    logger.addHandler(handler)
    logger.propagate = False
    return logger


def shutdown_logging() -> None:
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


def log_event(logger: logging.Logger, level: int, message: str, **fields: object) -> None:
    logger.log(level, message, extra={"event_fields": fields})
