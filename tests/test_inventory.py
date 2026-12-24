"""Host inventory and drift against an approved inventory. Everything here is read-only."""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any

import psutil
import pytest
from typer.testing import CliRunner

from cli.main import app
from daemon import inventory
from daemon.config import normalize_executable
from daemon.inventory import InventoryError, collect, compare, load
from tests.conftest import CHILD_PYTHON

runner = CliRunner()
HASH_A, HASH_B = "a" * 64, "b" * 64


def snapshot() -> dict[str, Any]:
    return {
        "schema_version": inventory.SCHEMA_VERSION,
        "snapshot_id": "0",
        "collected_at": "2026-12-23T00:00:00+00:00",
        "collector": {"user": "ops", "elevated": False},
        "host": {
            "hostname": "web1",
            "system": "Linux",
            "release": "6.8",
            "version": "#1",
            "architecture": "x86_64",
            "logical_cpus": 4,
            "memory_total_bytes": 8,
            "boot_time": 1.0,
        },
        "programs": [
            {"name": "nginx", "exe": "/n", "sha256": HASH_A, "instances": 2, "users": ["www"]},
            {"name": "cron", "exe": "/c", "sha256": HASH_A, "instances": 1, "users": ["root"]},
        ],
        "services": [
            {
                "name": "Spooler",
                "display_name": "Print",
                "binpath": "spool.exe",
                "username": "LocalSystem",
                "start_type": "automatic",
                "status": "running",
            }
        ],
        "files": [{"path": "/etc/n.conf", "sha256": HASH_A, "size": 3, "error": None}],
        "coverage": {
            "processes_seen": 3,
            "processes_unidentified": [],
            "programs_unhashed": [],
            "services_supported": True,
            "services_unreadable": [],
        },
    }


def summary(approved: dict[str, Any], actual: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    found = compare(approved, actual).differences
    assert all(d.explanation for d in found)
    return [(d.category, d.change, d.subject, d.field) for d in found]


def test_identical_state_has_no_drift() -> None:
    result = compare(snapshot(), snapshot())
    assert result.differences == () and result.not_running == () and result.notes == ()


def test_new_changed_and_stopped_programs() -> None:
    now = snapshot()
    now["programs"][0].update(sha256=HASH_B, users=["root", "www"], instances=9)
    now["programs"][1] = {
        "name": "miner",
        "exe": "/tmp/m",
        "sha256": HASH_A,
        "instances": 1,
        "users": ["www"],
    }
    assert summary(snapshot(), now) == [
        ("program", "changed", "/n", "sha256"),
        ("program", "changed", "/n", "users"),
        ("program", "added", "/tmp/m", "exe"),
    ]
    # A program that is not running at this moment is reported, but is not drift.
    assert compare(snapshot(), now).not_running == ("/c",)


def test_a_missing_hash_is_a_note_and_never_a_change() -> None:
    now = snapshot()
    now["programs"][0]["sha256"] = None
    result = compare(snapshot(), now)
    assert result.differences == ()
    assert any("/n" in note for note in result.notes)


def test_comparing_without_any_approved_hash_says_so() -> None:
    approved, now = snapshot(), snapshot()
    for program in approved["programs"] + now["programs"]:
        program["sha256"] = None
    assert "not detected" in " ".join(compare(approved, now).notes)


@pytest.mark.parametrize("field", ["binpath", "username", "start_type"])
def test_service_configuration_changes(field: str) -> None:
    now = snapshot()
    now["services"][0][field] = "something else"
    assert summary(snapshot(), now) == [("service", "changed", "Spooler", field)]


def test_service_status_matters_only_for_automatic_services() -> None:
    now = snapshot()
    now["services"][0]["status"] = "stopped"
    assert summary(snapshot(), now) == [("service", "changed", "Spooler", "status")]
    approved = snapshot()
    for state in (approved, now):
        state["services"][0]["start_type"] = "manual"
    assert summary(approved, now) == []


def test_services_added_removed_and_unreadable() -> None:
    now = snapshot()
    now["services"][0]["name"] = "Backdoor"
    assert summary(snapshot(), now) == [
        ("service", "removed", "Spooler", "name"),
        ("service", "added", "Backdoor", "name"),
    ]
    now["services"] = []
    now["coverage"]["services_unreadable"] = ["Spooler"]
    assert summary(snapshot(), now) == [("service", "unverified", "Spooler", "name")]


def test_files_changed_missing_and_unreadable() -> None:
    now = snapshot()
    now["files"][0]["sha256"] = HASH_B
    assert summary(snapshot(), now) == [("file", "changed", "/etc/n.conf", "sha256")]
    now["files"][0].update(sha256=None, size=None, error="missing")
    assert summary(snapshot(), now) == [("file", "removed", "/etc/n.conf", "path")]
    now["files"][0]["error"] = "PermissionError"
    assert summary(snapshot(), now) == [("file", "unverified", "/etc/n.conf", "sha256")]


def test_host_change_and_different_privileges_are_reported() -> None:
    now = snapshot()
    now["host"].update(release="6.9", memory_total_bytes=9, boot_time=2.0)
    now["collector"]["elevated"] = True
    assert summary(snapshot(), now) == [("host", "changed", "web1", "release")]
    assert any("administrator" in note for note in compare(snapshot(), now).notes)


def test_per_user_service_suffix_is_removed_only_when_shared() -> None:
    names = ["CDPUserSvc_66d33", "cbdhsvc_66d33", "WpnUserService_66d33", "vendor_beef"]
    assert inventory.stable_service_names(names) == {
        "CDPUserSvc_66d33": "CDPUserSvc_*",
        "cbdhsvc_66d33": "cbdhsvc_*",
        "WpnUserService_66d33": "WpnUserService_*",
        "vendor_beef": "vendor_beef",
    }


def test_real_collection_finds_a_known_process_and_no_command_lines(
    spawn_child: Any, tmp_path: Path
) -> None:
    tracked = tmp_path / "app.conf"
    tracked.write_bytes(b"abc")
    spawn_child("--password=hunter2-in-argv")
    data = collect([tracked, tmp_path / "gone"], elevated=False, hash_programs=False)
    text = json.dumps(data)
    assert "hunter2-in-argv" not in text
    wanted = normalize_executable(os.path.realpath(CHILD_PYTHON))
    exes = {normalize_executable(os.path.realpath(p["exe"])) for p in data["programs"]}
    assert wanted in exes
    assert data["files"][0]["sha256"] == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )
    assert data["files"][1]["error"] == "missing"
    assert data["coverage"]["processes_seen"] > 0
    assert data["coverage"]["services_supported"] == (sys.platform == "win32")
    if sys.platform == "win32":
        assert any(s["name"] == "EventLog" for s in data["services"])
    assert all(p["sha256"] is None for p in data["programs"])


class _DisguisedProcess:
    """psutil answers with the path a process claims in argv[0] when access is denied."""

    pid = 4242

    def exe(self) -> str:
        return "/usr/bin/yes"


def test_linux_never_records_the_path_a_process_claims(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(path: str) -> str:
        assert path == "/proc/4242/exe"
        raise PermissionError(13, "Permission denied")

    process: Any = _DisguisedProcess()
    monkeypatch.setattr(inventory.sys, "platform", "linux")
    monkeypatch.setattr(inventory.os, "readlink", denied)
    assert inventory.executable(process) is None
    monkeypatch.setattr(inventory.os, "readlink", lambda _path: "/opt/real (deleted)")
    assert inventory.executable(process) == "/opt/real"


@pytest.mark.skipif(
    not sys.platform.startswith("linux") or os.geteuid() == 0,
    reason="needs Linux and a process this user may not inspect",
)
def test_unreadable_linux_process_is_unidentified() -> None:
    assert inventory.executable(psutil.Process(1)) is None


def _approve(tmp_path: Path, tracked: Path) -> Path:
    approved = tmp_path / "approved.json"
    args = ["inventory", "--no-hash", "--file", str(tracked), "--output", str(approved)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    return approved


def test_cli_round_trip_detects_a_configuration_change(tmp_path: Path) -> None:
    tracked = tmp_path / "app.conf"
    tracked.write_text("workers=4", encoding="utf-8")
    approved = _approve(tmp_path, tracked)
    before = approved.read_bytes()
    _data, digest = load(approved)

    tracked.write_text("workers=400", encoding="utf-8")
    result = runner.invoke(app, ["drift", str(approved), "--json"])
    assert result.exit_code == 3, result.output
    report = json.loads(result.output)
    assert report["approved"]["sha256"] == digest
    files = [d for d in report["differences"] if d["category"] == "file"]
    assert [(d["change"], d["field"]) for d in files] == [("changed", "sha256")]
    assert approved.read_bytes() == before

    unread = runner.invoke(app, ["inventory", "--no-hash", "-f", str(tmp_path / "gone")])
    assert "file not recorded, missing" in unread.output

    # An approved inventory is evidence: it is never overwritten.
    again = runner.invoke(app, ["inventory", "--no-hash", "--output", str(approved)])
    assert again.exit_code == 2
    assert approved.read_bytes() == before


def test_cli_text_output_neutralizes_terminal_escapes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    approved = tmp_path / "approved.json"
    approved.write_text(json.dumps(snapshot()), encoding="utf-8")
    now = copy.deepcopy(snapshot())
    now["programs"].append(
        {"name": "x", "exe": "/x\x1b]0;owned\x07", "sha256": None, "instances": 1, "users": []}
    )
    monkeypatch.setattr("cli.inventory.collect", lambda *_a, **_k: now)
    result = runner.invoke(app, ["drift", str(approved)])
    assert result.exit_code == 3
    assert "\x1b" not in result.output and "\x07" not in result.output
    assert r"/x\x1b]0;owned\x07" in result.output

    monkeypatch.setattr("cli.inventory.collect", lambda *_a, **_k: snapshot())
    clean = runner.invoke(app, ["drift", str(approved)])
    assert clean.exit_code == 0
    assert "matches" in clean.output


@pytest.mark.parametrize(
    "damage",
    [
        lambda d: d.update(schema_version="amphi.inventory.v9"),
        lambda d: d.pop("coverage"),
        lambda d: d.update(programs={}),
        lambda d: d["programs"][0].pop("exe"),
        lambda d: d["services"][0].update(name=7),
        lambda d: d["programs"][0].update(users="root"),
    ],
)
def test_damaged_approved_inventory_is_refused(tmp_path: Path, damage: Any) -> None:
    data = snapshot()
    damage(data)
    path = tmp_path / "approved.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(InventoryError):
        load(path)
    assert runner.invoke(app, ["drift", str(path)]).exit_code == 2


def test_unreadable_approved_inventory_is_refused(tmp_path: Path) -> None:
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    for name in ("broken.json", "missing.json"):
        assert runner.invoke(app, ["drift", str(tmp_path / name)]).exit_code == 2
