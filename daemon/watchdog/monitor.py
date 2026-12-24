"""Cross-platform process sampling and resource-threshold events.

Open-file counts are collected only for processes that already crossed a
threshold. Walking ``open_files()`` for every process is slow and often denied.
"""

from __future__ import annotations

import logging
import math
import os
import platform
import time
from dataclasses import dataclass

import psutil

from daemon.config import MonitorSettings
from daemon.logging_utils import log_event

# psutil passes on OS errors it does not recognize. One unreadable process must not
# end the scan of all others.
_PROCESS_ERRORS = (psutil.Error, OSError)


@dataclass(frozen=True)
class ProcessSnapshot:
    pid: int
    name: str
    create_time: float
    cpu_percent: float | None
    memory_percent: float | None
    open_files_count: int | None
    platform: str


class ProcessMonitor:
    def __init__(self, settings: MonitorSettings, logger: logging.Logger) -> None:
        self.settings = settings
        self.logger = logger
        self.platform = platform.system()
        self._cooldown: dict[tuple[object, ...], float] = {}
        self._own_pid = os.getpid()

    def prime(self) -> None:
        """Take a non-blocking CPU sample so the next scan has a baseline."""
        for proc in psutil.process_iter(["pid"]):
            try:
                proc.cpu_percent(interval=None)
            except _PROCESS_ERRORS:
                continue

    def scan_once(self, *, now: float | None = None) -> list[dict[str, object]]:
        clock = time.monotonic() if now is None else now
        self._prune_cooldown(clock)
        events: list[dict[str, object]] = []
        for proc in psutil.process_iter(["pid", "name", "create_time"]):
            if proc.pid == self._own_pid:
                continue  # the daemon's own sampling load is not an anomaly
            snapshot = self._snapshot(proc)
            if snapshot is None or not self._selected(snapshot):
                continue
            reasons = self._reasons(snapshot)
            if not reasons or _pid_was_reused(proc):
                continue
            key = (snapshot.pid, round(snapshot.create_time, 3), tuple(reasons))
            previous = self._cooldown.get(key)
            if previous is not None and clock - previous < self.settings.alert_cooldown_seconds:
                continue
            self._cooldown[key] = clock
            if snapshot.open_files_count is None and self.settings.collect_open_files_on_alert:
                snapshot = self._with_open_files(proc, snapshot)
            event = self._event(snapshot, reasons)
            log_event(
                self.logger,
                logging.WARNING,
                "resource threshold exceeded (a resource signal, not a malware verdict)",
                **event,
            )
            events.append(event)
        return events

    def _snapshot(self, proc: psutil.Process) -> ProcessSnapshot | None:
        try:
            name = proc.info.get("name") or proc.name()
            create_time = proc.info.get("create_time")
            if create_time is None:
                create_time = proc.create_time()
            cpu = proc.cpu_percent(interval=None)
            memory = proc.memory_percent()
        except _PROCESS_ERRORS:
            return None
        return ProcessSnapshot(
            pid=int(proc.pid),
            name=str(name),
            create_time=float(create_time),
            cpu_percent=_finite(cpu),
            memory_percent=_finite(memory),
            open_files_count=None,
            platform=self.platform,
        )

    def _with_open_files(self, proc: psutil.Process, snapshot: ProcessSnapshot) -> ProcessSnapshot:
        count: int | None
        try:
            files = proc.open_files()
            count = len(files)
        except _PROCESS_ERRORS:
            count = None
        return ProcessSnapshot(
            pid=snapshot.pid,
            name=snapshot.name,
            create_time=snapshot.create_time,
            cpu_percent=snapshot.cpu_percent,
            memory_percent=snapshot.memory_percent,
            open_files_count=count,
            platform=snapshot.platform,
        )

    def _selected(self, snapshot: ProcessSnapshot) -> bool:
        if _matches(snapshot, self.settings.exclude_processes):
            return False
        if not self.settings.monitored_processes:
            return True
        return _matches(snapshot, self.settings.monitored_processes)

    def _reasons(self, snapshot: ProcessSnapshot) -> list[str]:
        reasons: list[str] = []
        cpu_limit = self.settings.cpu_percent_threshold
        memory_limit = self.settings.memory_percent_threshold
        if (
            cpu_limit is not None
            and snapshot.cpu_percent is not None
            and snapshot.cpu_percent >= cpu_limit
        ):
            reasons.append("cpu_percent")
        if (
            memory_limit is not None
            and snapshot.memory_percent is not None
            and snapshot.memory_percent >= memory_limit
        ):
            reasons.append("memory_percent")
        return reasons

    def _event(self, snapshot: ProcessSnapshot, reasons: list[str]) -> dict[str, object]:
        return {
            "stream": "monitoring",
            "event": "resource_threshold_exceeded",
            "category": "resource_anomaly",
            "platform": snapshot.platform,
            "pid": snapshot.pid,
            "process_name": snapshot.name,
            "create_time": snapshot.create_time,
            "cpu_percent": snapshot.cpu_percent,
            "memory_percent": snapshot.memory_percent,
            "open_files_count": snapshot.open_files_count,
            "cpu_percent_threshold": self.settings.cpu_percent_threshold,
            "memory_percent_threshold": self.settings.memory_percent_threshold,
            "reasons": reasons,
        }

    def _prune_cooldown(self, now: float) -> None:
        window = max(self.settings.alert_cooldown_seconds * 2, 1.0)
        stale = [key for key, seen in self._cooldown.items() if now - seen > window]
        for key in stale:
            del self._cooldown[key]


def _pid_was_reused(proc: psutil.Process) -> bool:
    """Whether the PID now belongs to another process than the one psutil cached.

    ``process_iter`` keeps one object per PID, and since psutil 6 it no longer notices
    reuse by itself. Its creation time and CPU baseline are then those of the first
    process. ``is_running`` notices, and makes the next scan start afresh.
    """
    return not proc.is_running() and psutil.pid_exists(proc.pid)


def _matches(snapshot: ProcessSnapshot, tokens: tuple[str, ...]) -> bool:
    name = snapshot.name.lower()
    for token in tokens:
        if token.isdigit() and int(token) == snapshot.pid:
            return True
        if token.lower() == name:
            return True
    return False


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return number
