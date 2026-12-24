"""Load and validate the local Amphi YAML configuration."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

MIN_INTERVAL_SECONDS = 0.5
MAX_INTERVAL_SECONDS = 3600.0
MAX_CPU_PERCENT = 100_000.0
LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})
DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_BACKUP_COUNT = 5


class ConfigError(ValueError):
    """The configuration file is missing or invalid."""


@dataclass(frozen=True)
class MonitorSettings:
    interval_seconds: float
    cpu_percent_threshold: float | None
    memory_percent_threshold: float | None
    monitored_processes: tuple[str, ...]
    exclude_processes: tuple[str, ...]
    alert_cooldown_seconds: float
    collect_open_files_on_alert: bool


@dataclass(frozen=True)
class DaemonSettings:
    state_dir: Path


@dataclass(frozen=True)
class LoggingSettings:
    file: Path
    level: str
    max_bytes: int = DEFAULT_MAX_BYTES
    backup_count: int = DEFAULT_BACKUP_COUNT
    audit_file: Path | None = None

    @property
    def audit_path(self) -> Path:
        """Containment audit log. Defaults to ``audit.jsonl`` beside the event log."""
        return (
            self.audit_file if self.audit_file is not None else self.file.with_name("audit.jsonl")
        )


@dataclass(frozen=True)
class ContainmentSettings:
    """Extra protection for manual containment. Built-in protections always apply."""

    protected_names: tuple[str, ...] = ()
    protected_executables: tuple[str, ...] = ()


@dataclass(frozen=True)
class AmphiConfig:
    monitor: MonitorSettings
    daemon: DaemonSettings
    logging: LoggingSettings
    source_path: Path
    containment: ContainmentSettings = ContainmentSettings()


def load_config(path: str | Path) -> AmphiConfig:
    """Load ``path`` and resolve relative state and log paths beside it."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise ConfigError(f"configuration file not found: {source}")
    try:
        raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read configuration: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise ConfigError(f"configuration is not valid UTF-8: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("configuration root must be a mapping")

    unknown = set(raw) - {"monitor", "daemon", "logging", "containment"}
    if unknown:
        names = ", ".join(sorted(map(str, unknown)))
        raise ConfigError(f"unknown configuration section: {names}")

    base = source.resolve().parent
    return AmphiConfig(
        monitor=_monitor(raw.get("monitor", {})),
        daemon=_daemon(raw.get("daemon", {}), base),
        logging=_logging(raw.get("logging", {}), base),
        source_path=source.resolve(),
        containment=_containment(raw.get("containment", {})),
    )


def _mapping(value: Any, section: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{section} must be a mapping")
    return value


def _monitor(value: Any) -> MonitorSettings:
    data = _mapping(value, "monitor")
    allowed = {
        "interval_seconds",
        "cpu_percent_threshold",
        "memory_percent_threshold",
        "monitored_processes",
        "exclude_processes",
        "alert_cooldown_seconds",
        "collect_open_files_on_alert",
    }
    _reject_unknown(data, allowed, "monitor")
    return MonitorSettings(
        interval_seconds=_interval(data.get("interval_seconds", 2)),
        cpu_percent_threshold=_cpu_threshold(data.get("cpu_percent_threshold", 85)),
        memory_percent_threshold=_memory_threshold(data.get("memory_percent_threshold", 80)),
        monitored_processes=_process_list(
            data.get("monitored_processes", []), "monitored_processes"
        ),
        exclude_processes=_process_list(data.get("exclude_processes", []), "exclude_processes"),
        alert_cooldown_seconds=_non_negative(
            data.get("alert_cooldown_seconds", 30),
            "alert_cooldown_seconds",
        ),
        collect_open_files_on_alert=_bool(
            data.get("collect_open_files_on_alert", True),
            "collect_open_files_on_alert",
        ),
    )


def _daemon(value: Any, base: Path) -> DaemonSettings:
    data = _mapping(value, "daemon")
    _reject_unknown(data, {"state_dir"}, "daemon")
    return DaemonSettings(
        state_dir=_path(data.get("state_dir", ".amphi"), "daemon.state_dir", base)
    )


def _logging(value: Any, base: Path) -> LoggingSettings:
    data = _mapping(value, "logging")
    allowed = {"file", "audit_file", "level", "max_bytes", "backup_count"}
    _reject_unknown(data, allowed, "logging")
    level = str(data.get("level", "INFO")).upper()
    if level not in LOG_LEVELS:
        raise ConfigError(f"logging.level must be one of: {', '.join(sorted(LOG_LEVELS))}")
    max_bytes = data.get("max_bytes", DEFAULT_MAX_BYTES)
    backup_count = data.get("backup_count", DEFAULT_BACKUP_COUNT)
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1024:
        raise ConfigError("logging.max_bytes must be an integer of at least 1024")
    if isinstance(backup_count, bool) or not isinstance(backup_count, int) or backup_count < 1:
        raise ConfigError("logging.backup_count must be an integer of at least 1")
    file = _path(data.get("file", "logs/amphi.jsonl"), "logging.file", base)
    audit_file = None
    if "audit_file" in data:
        audit_file = _path(data["audit_file"], "logging.audit_file", base)
        if audit_file == file:
            raise ConfigError("logging.audit_file must differ from logging.file")
    return LoggingSettings(
        file=file,
        level=level,
        max_bytes=max_bytes,
        backup_count=backup_count,
        audit_file=audit_file,
    )


def _containment(value: Any) -> ContainmentSettings:
    data = _mapping(value, "containment")
    _reject_unknown(data, {"protected_names", "protected_executables"}, "containment")
    names = _process_list(data.get("protected_names", []), "containment.protected_names")
    executables: list[str] = []
    raw_exes = data.get("protected_executables", [])
    if raw_exes is None:
        raw_exes = []
    if not isinstance(raw_exes, list):
        raise ConfigError("containment.protected_executables must be a list")
    for item in raw_exes:
        if not isinstance(item, str) or not item.strip() or "\x00" in item:
            raise ConfigError("containment.protected_executables entries must be path strings")
        if not os.path.isabs(os.path.expanduser(item)):
            raise ConfigError(
                f"containment.protected_executables entries must be absolute paths: {item!r}"
            )
        executables.append(normalize_executable(os.path.expanduser(item)))
    return ContainmentSettings(
        protected_names=tuple(name.lower() for name in names),
        protected_executables=tuple(executables),
    )


def normalize_executable(path: str) -> str:
    """Normalize an executable path for comparison on the host OS."""
    return os.path.normcase(os.path.normpath(path))


def _reject_unknown(data: dict[str, Any], allowed: set[str], section: str) -> None:
    unknown = set(data) - allowed
    if unknown:
        names = ", ".join(sorted(map(str, unknown)))
        raise ConfigError(f"unknown {section} setting: {names}")


def _interval(value: Any) -> float:
    number = _number(value, "interval_seconds")
    if number < MIN_INTERVAL_SECONDS or number > MAX_INTERVAL_SECONDS:
        raise ConfigError(
            f"interval_seconds must be between {MIN_INTERVAL_SECONDS} and {MAX_INTERVAL_SECONDS}"
        )
    return number


def _cpu_threshold(value: Any) -> float | None:
    if value is None:
        return None
    number = _number(value, "cpu_percent_threshold")
    if number < 0 or number > MAX_CPU_PERCENT:
        raise ConfigError(f"cpu_percent_threshold must be between 0 and {MAX_CPU_PERCENT:g}")
    return number


def _memory_threshold(value: Any) -> float | None:
    if value is None:
        return None
    number = _number(value, "memory_percent_threshold")
    if number < 0 or number > 100:
        raise ConfigError("memory_percent_threshold must be between 0 and 100")
    return number


def _non_negative(value: Any, field: str) -> float:
    number = _number(value, field)
    if number < 0:
        raise ConfigError(f"{field} must be zero or greater")
    return number


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{field} must be a number")
    try:
        number = float(value)
    except OverflowError:
        number = math.inf
    if not math.isfinite(number):  # NaN passes every range check and disables what it sets
        raise ConfigError(f"{field} must be a finite number")
    return number


def _bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{field} must be true or false")
    return value


def _process_list(value: Any, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigError(f"{field} must be a list")
    items: list[str] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (str, int)):
            raise ConfigError(f"{field} entries must be process names or PIDs")
        text = str(item).strip()
        if not text or "\x00" in text:
            raise ConfigError(f"{field} entries must not be empty")
        items.append(text)
    return tuple(items)


def _path(value: Any, field: str, base: Path) -> Path:
    """Absolute path, with symbolic links left in place.

    ``Path.resolve`` would replace a link planted at a state or log path by its target,
    and :mod:`daemon.secure_fs`, which refuses links, would never see it.
    """
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ConfigError(f"{field} must be a path string")
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = base / candidate
    return Path(os.path.abspath(candidate))
