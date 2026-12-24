"""Which configuration files are accepted, and what is refused."""

from __future__ import annotations

from pathlib import Path

import pytest

from daemon.config import ConfigError, load_config
from tests.conftest import REPO_ROOT, base_config, write_config


def test_bundled_default_config_is_valid() -> None:
    config = load_config(REPO_ROOT / "config" / "amphi.yaml")
    assert config.monitor.interval_seconds == 2
    assert config.monitor.cpu_percent_threshold == 85
    assert config.monitor.memory_percent_threshold == 80
    assert config.daemon.state_dir == (REPO_ROOT / ".amphi").resolve()
    assert config.logging.file == (REPO_ROOT / "logs" / "amphi.jsonl").resolve()
    assert config.logging.audit_path == (REPO_ROOT / "logs" / "audit.jsonl").resolve()


def test_valid_config_resolves_relative_paths_beside_file(tmp_path: Path) -> None:
    config = load_config(write_config(tmp_path, base_config()))
    assert config.daemon.state_dir == (tmp_path / "state").resolve()
    assert config.logging.file == (tmp_path / "logs" / "amphi.jsonl").resolve()
    assert config.source_path == (tmp_path / "amphi.yaml").resolve()


def test_missing_config_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.yaml")


def test_empty_config_is_rejected_not_defaulted(tmp_path: Path) -> None:
    path = tmp_path / "amphi.yaml"
    path.write_text("", encoding="utf-8")
    with pytest.raises(ConfigError, match="mapping"):
        load_config(path)


def test_invalid_yaml_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "amphi.yaml"
    path.write_text("monitor: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid YAML"):
        load_config(path)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"monitor: {}\n# \xff\xfe\n", "not valid UTF-8"),
        (b"1: x\nzz: y\n", "unknown configuration section: 1, zz"),
        (b"monitor: {1: x, zz: y}\n", "unknown monitor setting: 1, zz"),
    ],
)
def test_unusual_files_give_a_config_error_not_a_crash(
    tmp_path: Path, content: bytes, message: str
) -> None:
    path = tmp_path / "amphi.yaml"
    path.write_bytes(content)
    with pytest.raises(ConfigError, match=message):
        load_config(path)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"surprise": {}}, "unknown configuration section"),
        ({"monitor": {"interval": 2}}, "unknown monitor setting"),
        ({"daemon": {"pidfile": "x"}}, "unknown daemon setting"),
        ({"logging": {"rotate": True}}, "unknown logging setting"),
        ({"containment": {"auto_kill": True}}, "unknown containment setting"),
    ],
)
def test_unknown_keys_are_rejected(tmp_path: Path, data: dict[str, object], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        load_config(write_config(tmp_path, data))


@pytest.mark.parametrize(
    ("monitor", "message"),
    [
        ({"interval_seconds": "2"}, "must be a number"),
        ({"interval_seconds": True}, "must be a number"),
        ({"interval_seconds": 0.1}, "between"),
        ({"interval_seconds": 7200}, "between"),
        ({"cpu_percent_threshold": -1}, "cpu_percent_threshold"),
        ({"memory_percent_threshold": 101}, "memory_percent_threshold"),
        ({"alert_cooldown_seconds": -5}, "zero or greater"),
        ({"monitored_processes": "python"}, "must be a list"),
        ({"exclude_processes": [""]}, "must not be empty"),
        ({"collect_open_files_on_alert": "yes"}, "true or false"),
        # Comparisons with NaN are always false, so it would pass every range check and
        # then silently switch off the scan loop or the threshold it is used for.
        ({"interval_seconds": float("nan")}, "interval_seconds must be a finite number"),
        ({"cpu_percent_threshold": float("nan")}, "finite number"),
        ({"memory_percent_threshold": float("nan")}, "finite number"),
        ({"alert_cooldown_seconds": float("nan")}, "finite number"),
        ({"alert_cooldown_seconds": float("inf")}, "finite number"),
        ({"interval_seconds": 10**400}, "finite number"),
    ],
)
def test_invalid_monitor_values_are_rejected(
    tmp_path: Path, monitor: dict[str, object], message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        load_config(write_config(tmp_path, {"monitor": monitor}))


def test_thresholds_can_be_disabled(tmp_path: Path) -> None:
    data = {"monitor": {"cpu_percent_threshold": None, "memory_percent_threshold": None}}
    config = load_config(write_config(tmp_path, data))
    assert config.monitor.cpu_percent_threshold is None
    assert config.monitor.memory_percent_threshold is None


@pytest.mark.parametrize(
    ("logging_section", "message"),
    [
        ({"level": "LOUD"}, "logging.level"),
        ({"max_bytes": 10}, "max_bytes"),
        ({"backup_count": 0}, "backup_count"),
        ({"file": ""}, "path string"),
        ({"file": "a.jsonl", "audit_file": "a.jsonl"}, "must differ"),
    ],
)
def test_invalid_logging_values_are_rejected(
    tmp_path: Path, logging_section: dict[str, object], message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        load_config(write_config(tmp_path, {"logging": logging_section}))


def test_containment_section(tmp_path: Path) -> None:
    exe = str((tmp_path / "bin" / "Critical.exe").resolve())
    data = {"containment": {"protected_names": ["MyDB"], "protected_executables": [exe]}}
    config = load_config(write_config(tmp_path, data))
    assert config.containment.protected_names == ("mydb",)
    assert len(config.containment.protected_executables) == 1


def test_containment_rejects_relative_executables(tmp_path: Path) -> None:
    data = {"containment": {"protected_executables": ["bin/db"]}}
    with pytest.raises(ConfigError, match="absolute"):
        load_config(write_config(tmp_path, data))
