"""The JSONL envelope, rotation, and the separate strict audit log."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import pytest

from daemon.config import LoggingSettings
from daemon.logging_utils import (
    SCHEMA_VERSION,
    STREAMS,
    StrictRotatingFileHandler,
    configure_audit_logging,
    configure_logging,
    log_event,
    shutdown_logging,
)

ENVELOPE = {
    "schema_version",
    "event_id",
    "timestamp",
    "level",
    "stream",
    "event",
    "message",
    "host",
}


def read(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


@pytest.fixture
def settings(tmp_path: Path) -> LoggingSettings:
    return LoggingSettings(
        file=tmp_path / "logs" / "amphi.jsonl",
        level="INFO",
        max_bytes=1024 * 1024,
        backup_count=2,
        audit_file=tmp_path / "logs" / "audit.jsonl",
    )


def test_jsonl_envelope_and_streams(settings: LoggingSettings) -> None:
    logger = configure_logging(settings)
    try:
        log_event(logger, logging.INFO, "started", stream="lifecycle", event="daemon_started")
        log_event(logger, logging.WARNING, "hot", stream="monitoring", event="x", pid=5)
        try:
            raise RuntimeError("boom")
        except RuntimeError:
            log_event(logger, logging.ERROR, "failed", exc_info=True, stream="error")
        log_event(logger, logging.INFO, "bogus stream", stream="nope")
    finally:
        shutdown_logging()
    records = read(settings.file)
    assert len(records) == 4
    for record in records:
        assert ENVELOPE <= record.keys()
        assert record["schema_version"] == SCHEMA_VERSION
        assert record["stream"] in STREAMS
    assert [r["stream"] for r in records] == ["lifecycle", "monitoring", "error", "lifecycle"]
    assert records[1]["pid"] == 5
    assert records[2]["event"] == "internal_error"
    assert "RuntimeError: boom" in str(records[2]["exception"])
    assert len({r["event_id"] for r in records}) == 4


def test_envelope_fields_cannot_be_overridden(settings: LoggingSettings) -> None:
    logger = configure_logging(settings)
    try:
        log_event(logger, logging.INFO, "m", stream="lifecycle", schema_version="evil", host="x")
    finally:
        shutdown_logging()
    record = read(settings.file)[0]
    assert record["schema_version"] == SCHEMA_VERSION
    assert record["host"] != "x"


def test_rotation(tmp_path: Path) -> None:
    settings = LoggingSettings(
        file=tmp_path / "logs" / "amphi.jsonl", level="INFO", max_bytes=1024, backup_count=2
    )
    logger = configure_logging(settings)
    try:
        for i in range(200):
            log_event(logger, logging.INFO, "x" * 50, stream="lifecycle", n=i)
    finally:
        shutdown_logging()
    files = sorted(p.name for p in settings.file.parent.glob("amphi.jsonl*"))
    assert files == ["amphi.jsonl", "amphi.jsonl.1", "amphi.jsonl.2"]
    assert all(p.stat().st_size <= 2048 for p in settings.file.parent.glob("amphi.jsonl*"))


def test_level_filtering(settings: LoggingSettings, tmp_path: Path) -> None:
    quiet = LoggingSettings(file=tmp_path / "q.jsonl", level="WARNING")
    logger = configure_logging(quiet)
    try:
        log_event(logger, logging.INFO, "hidden", stream="lifecycle")
        log_event(logger, logging.WARNING, "shown", stream="lifecycle")
    finally:
        shutdown_logging()
    assert [r["message"] for r in read(quiet.file)] == ["shown"]


def test_audit_log_is_separate_and_ignores_level(tmp_path: Path) -> None:
    s = LoggingSettings(
        file=tmp_path / "a.jsonl", level="CRITICAL", audit_file=tmp_path / "b.jsonl"
    )
    audit = configure_audit_logging(s)
    try:
        log_event(audit, logging.INFO, "containment", stream="audit", event="containment_requested")
    finally:
        shutdown_logging()
    assert not s.file.exists()
    assert read(s.audit_path)[0]["stream"] == "audit"


def test_audit_path_defaults_beside_event_log(tmp_path: Path) -> None:
    s = LoggingSettings(file=tmp_path / "logs" / "amphi.jsonl", level="INFO")
    assert s.audit_path == tmp_path / "logs" / "audit.jsonl"


def test_strict_audit_handler_raises_on_write_error(tmp_path: Path) -> None:
    handler = StrictRotatingFileHandler(tmp_path / "audit.jsonl", encoding="utf-8")
    handler.close()  # stream closed: emit will fail
    handler.stream = None  # type: ignore[assignment]
    handler.baseFilename = str(tmp_path / "missing-dir" / "audit.jsonl")
    record = logging.LogRecord("amphi.audit", logging.INFO, __file__, 1, "m", None, None)
    with pytest.raises(OSError):
        handler.emit(record)


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_log_files_are_private_on_posix(settings: LoggingSettings) -> None:
    logger = configure_logging(settings)
    try:
        log_event(logger, logging.INFO, "m", stream="lifecycle")
    finally:
        shutdown_logging()
    assert (settings.file.stat().st_mode & 0o777) == 0o600
