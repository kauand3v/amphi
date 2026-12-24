"""Threshold detection with fake processes. No host process is touched."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import psutil
import pytest

from daemon.config import LoggingSettings, MonitorSettings
from daemon.logging_utils import configure_logging, shutdown_logging
from daemon.watchdog import monitor as monitor_module
from daemon.watchdog.monitor import ProcessMonitor


@dataclass
class FakeProcess:
    pid: int
    name: str
    cpu: float = 0.0
    memory: float = 0.0
    create_time: float = 1000.0
    open_files_count: int = 3
    vanish: bool = False
    running: bool = True
    open_files_error: Exception | None = None
    cpu_calls: int = 0
    info: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.info = {"pid": self.pid, "name": self.name, "create_time": self.create_time}

    def cpu_percent(self, interval: float | None = None) -> float:
        self.cpu_calls += 1
        if self.vanish:
            raise psutil.NoSuchProcess(self.pid)
        return self.cpu

    def memory_percent(self) -> float:
        return self.memory

    def is_running(self) -> bool:
        return self.running

    def open_files(self) -> list[object]:
        if self.open_files_error is not None:
            raise self.open_files_error
        return [object()] * self.open_files_count


def settings(**overrides: object) -> MonitorSettings:
    values: dict[str, object] = {
        "interval_seconds": 1.0,
        "cpu_percent_threshold": 85.0,
        "memory_percent_threshold": 80.0,
        "monitored_processes": (),
        "exclude_processes": (),
        "alert_cooldown_seconds": 30.0,
        "collect_open_files_on_alert": True,
    }
    values.update(overrides)
    return MonitorSettings(**values)  # type: ignore[arg-type]


@pytest.fixture
def procs(monkeypatch: pytest.MonkeyPatch) -> list[FakeProcess]:
    table: list[FakeProcess] = []
    monkeypatch.setattr(monitor_module.psutil, "process_iter", lambda attrs=None: list(table))
    return table


def make_monitor(**overrides: object) -> ProcessMonitor:
    logger = logging.getLogger("amphi.test")
    logger.handlers.clear()
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    return ProcessMonitor(settings(**overrides), logger)


def test_cpu_threshold(procs: list[FakeProcess]) -> None:
    procs += [FakeProcess(10, "busy", cpu=99.0), FakeProcess(11, "idle", cpu=1.0)]
    events = make_monitor().scan_once(now=0.0)
    assert [e["pid"] for e in events] == [10]
    assert events[0]["reasons"] == ["cpu_percent"]
    assert events[0]["event"] == "resource_threshold_exceeded"
    assert events[0]["stream"] == "monitoring"
    assert events[0]["open_files_count"] == 3


def test_memory_threshold(procs: list[FakeProcess]) -> None:
    procs.append(FakeProcess(12, "hog", memory=95.0))
    events = make_monitor().scan_once(now=0.0)
    assert events[0]["reasons"] == ["memory_percent"]


def test_disabled_thresholds_never_fire(procs: list[FakeProcess]) -> None:
    procs.append(FakeProcess(12, "hog", cpu=500.0, memory=99.0))
    mon = make_monitor(cpu_percent_threshold=None, memory_percent_threshold=None)
    assert mon.scan_once(now=0.0) == []


def test_baseline_priming_samples_every_process(procs: list[FakeProcess]) -> None:
    procs += [FakeProcess(1, "a"), FakeProcess(2, "b")]
    make_monitor().prime()
    assert [p.cpu_calls for p in procs] == [1, 1]


def test_priming_ignores_vanished_processes(procs: list[FakeProcess]) -> None:
    procs.append(FakeProcess(1, "gone", vanish=True))
    make_monitor().prime()


def test_cooldown_suppresses_repeats_then_allows(procs: list[FakeProcess]) -> None:
    procs.append(FakeProcess(10, "busy", cpu=99.0))
    mon = make_monitor(alert_cooldown_seconds=30.0)
    assert len(mon.scan_once(now=0.0)) == 1
    assert mon.scan_once(now=10.0) == []
    assert len(mon.scan_once(now=31.0)) == 1


def test_cooldown_is_keyed_by_create_time(procs: list[FakeProcess]) -> None:
    """A reused PID (new create_time) is a different process and is reported."""
    procs.append(FakeProcess(10, "busy", cpu=99.0, create_time=1000.0))
    mon = make_monitor()
    assert len(mon.scan_once(now=0.0)) == 1
    procs[0] = FakeProcess(10, "busy", cpu=99.0, create_time=2000.0)
    assert len(mon.scan_once(now=1.0)) == 1


def test_cooldown_entries_are_pruned(procs: list[FakeProcess]) -> None:
    procs.append(FakeProcess(10, "busy", cpu=99.0))
    mon = make_monitor(alert_cooldown_seconds=5.0)
    mon.scan_once(now=0.0)
    assert len(mon._cooldown) == 1
    procs.clear()
    mon.scan_once(now=100.0)
    assert mon._cooldown == {}


def test_process_disappearing_mid_scan_is_skipped(procs: list[FakeProcess]) -> None:
    procs += [FakeProcess(10, "gone", cpu=99.0, vanish=True), FakeProcess(11, "busy", cpu=99.0)]
    events = make_monitor().scan_once(now=0.0)
    assert [e["pid"] for e in events] == [11]


def test_exclude_and_monitored_filters(procs: list[FakeProcess]) -> None:
    procs += [FakeProcess(10, "Busy", cpu=99.0), FakeProcess(11, "other", cpu=99.0)]
    assert make_monitor(exclude_processes=("busy",)).scan_once(now=0.0)[0]["pid"] == 11
    assert [e["pid"] for e in make_monitor(monitored_processes=("10",)).scan_once(now=0.0)] == [10]


def test_open_files_not_collected_when_disabled(procs: list[FakeProcess]) -> None:
    procs.append(FakeProcess(10, "busy", cpu=99.0))
    events = make_monitor(collect_open_files_on_alert=False).scan_once(now=0.0)
    assert events[0]["open_files_count"] is None


def test_events_are_written_as_jsonl(procs: list[FakeProcess], tmp_path: Path) -> None:
    procs.append(FakeProcess(10, "busy", cpu=99.0))
    log = tmp_path / "amphi.jsonl"
    logger = configure_logging(LoggingSettings(file=log, level="INFO"))
    try:
        ProcessMonitor(settings(), logger).scan_once(now=0.0)
    finally:
        shutdown_logging()
    record = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    for key in ("schema_version", "event_id", "timestamp", "host", "pid", "process_name"):
        assert key in record
    assert record["stream"] == "monitoring"
    assert record["category"] == "resource_anomaly"
    assert "malware verdict" in record["message"]


def test_real_host_scan_does_not_raise() -> None:
    """Smoke test against live processes (read-only)."""
    mon = ProcessMonitor(
        settings(cpu_percent_threshold=None, memory_percent_threshold=None),
        logging.getLogger("amphi.test.real"),
    )
    mon.prime()
    assert mon.scan_once() == []


def test_daemon_does_not_report_itself(procs: list[FakeProcess]) -> None:
    procs.append(FakeProcess(os.getpid(), "python", cpu=99.0))
    assert make_monitor().scan_once(now=0.0) == []


def test_alert_survives_a_failing_open_file_count(procs: list[FakeProcess]) -> None:
    """psutil passes on unexpected OS errors. One must not hide this alert or later ones."""
    procs += [
        FakeProcess(10, "first", cpu=95.0, open_files_error=OSError(5, "Input/output error")),
        FakeProcess(11, "second", cpu=95.0),
    ]
    events = make_monitor().scan_once()
    assert [(e["process_name"], e["open_files_count"]) for e in events] == [
        ("first", None),
        ("second", 3),
    ]


@pytest.mark.parametrize(("pid_exists", "alerts"), [(True, 0), (False, 1)])
def test_sample_of_a_reused_pid_is_not_reported(
    procs: list[FakeProcess], monkeypatch: pytest.MonkeyPatch, pid_exists: bool, alerts: int
) -> None:
    """A reused PID mixes two processes in one sample; a process that just exited does not."""
    monkeypatch.setattr(monitor_module.psutil, "pid_exists", lambda pid: pid_exists)
    procs.append(FakeProcess(10, "worker", cpu=95.0, running=False))
    assert len(make_monitor().scan_once()) == alerts
