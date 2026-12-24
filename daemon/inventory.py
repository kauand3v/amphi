"""Read-only inventory of this host, and its differences from an approved one.

An inventory records the host, the programs that are running, the services
(Windows only so far) and the content of files the operator names. Nothing is
started, stopped or changed.

What it deliberately leaves out: process command lines and environments, which
can contain passwords. A service's configured command is recorded, because
changing it is a common way to persist and any local user can already read it.

What it cannot show: a program is identified by its executable, so every script
run by one interpreter looks the same, and the hash is that of the file on disk
now, which can differ from the image a long-running process loaded. A process
that starts and exits between two inventories is not seen.

A difference is a fact to review. It is never a verdict that something is malicious.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sys
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import psutil

from daemon.config import normalize_executable

SCHEMA_VERSION = "amphi.inventory.v0"
MAX_INVENTORY_BYTES = 64 * 1024 * 1024
HOST_FIELDS = ("hostname", "system", "release", "version", "architecture", "logical_cpus")
SERVICE_FIELDS = ("binpath", "username", "start_type")
_SESSION_SUFFIX = re.compile(r"_([0-9a-f]{4,})$")

Change = Literal["added", "removed", "changed", "unverified"]


class InventoryError(ValueError):
    """An approved inventory cannot be read or is not valid."""


@dataclass(frozen=True)
class Difference:
    category: Literal["host", "program", "service", "file"]
    change: Change
    subject: str
    field: str
    approved: object
    actual: object
    explanation: str


@dataclass(frozen=True)
class Comparison:
    differences: tuple[Difference, ...]
    not_running: tuple[str, ...]  # approved programs with no process right now; not drift
    notes: tuple[str, ...]  # what could not be compared


def collect(
    files: Iterable[Path] = (), *, elevated: bool | None, hash_programs: bool = True
) -> dict[str, Any]:
    """Take an inventory. Whatever cannot be read is listed under ``coverage``."""
    programs, seen, unidentified = _programs()
    unhashed: list[str] = []
    for program in programs:
        if hash_programs:
            program["sha256"], _size, error = _digest(Path(program["exe"]))
            if error is not None:
                unhashed.append(program["exe"])
    services, unreadable = _services()
    return {
        "schema_version": SCHEMA_VERSION,
        "snapshot_id": str(uuid.uuid4()),
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "collector": {"user": psutil.Process().username(), "elevated": elevated},
        "host": {
            "hostname": platform.node(),
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "architecture": platform.machine(),
            "logical_cpus": psutil.cpu_count(),
            "memory_total_bytes": psutil.virtual_memory().total,
            "boot_time": psutil.boot_time(),
        },
        "programs": programs,
        "services": services,
        "files": [_file(path) for path in files],
        "coverage": {
            "processes_seen": seen,
            "processes_unidentified": unidentified,
            "programs_unhashed": unhashed,
            "services_supported": sys.platform == "win32",
            "services_unreadable": unreadable,
        },
    }


def executable(proc: psutil.Process) -> str | None:
    """Path of the program a process runs, or None if the OS does not reveal it.

    On Linux psutil answers a denied read with ``argv[0]``, which the process
    chooses itself, so a disguised program would be recorded under another name.
    """
    try:
        if sys.platform.startswith("linux"):
            return os.readlink(f"/proc/{proc.pid}/exe").removesuffix(" (deleted)")
        return proc.exe() or None
    except (psutil.Error, OSError):
        return None


def _programs() -> tuple[list[dict[str, Any]], int, list[str]]:
    """Running programs grouped by executable, and names of processes without a readable one."""
    found: dict[str, dict[str, Any]] = {}
    unidentified: set[str] = set()
    seen = 0
    # process_iter fills name and username with None when the OS denies access.
    for proc in psutil.process_iter(["name", "username"]):
        seen += 1
        name, exe = str(proc.info["name"] or f"PID {proc.pid}"), executable(proc)
        if not exe:
            unidentified.add(name)
            continue
        program = found.setdefault(
            normalize_executable(exe),
            {"name": name, "exe": exe, "sha256": None, "instances": 0, "users": set()},
        )
        program["instances"] += 1
        if proc.info["username"]:
            program["users"].add(proc.info["username"])
    programs = [found[key] for key in sorted(found)]
    for program in programs:
        program["users"] = sorted(program["users"])
    return programs, seen, sorted(unidentified)


def _services() -> tuple[list[dict[str, Any]], list[str]]:
    """Windows services with their configuration, and the names of unreadable ones."""
    if sys.platform != "win32":
        return [], []
    raw: list[dict[str, Any]] = []
    unreadable: list[str] = []
    for entry in psutil.win_service_iter():
        try:
            info: dict[str, Any] = dict(entry.as_dict())
        except (psutil.Error, OSError):
            unreadable.append(str(entry.name()))
            continue
        fields = ("name", "display_name", "binpath", "username", "start_type", "status")
        raw.append({field: info[field] for field in fields})
    names = stable_service_names([service["name"] for service in raw] + unreadable)
    services: dict[str, dict[str, Any]] = {}
    for service in raw:
        service["name"] = names[service["name"]]
        # Two signed-in users have one instance each; a running one represents both.
        known = services.get(service["name"])
        if known is None or known["status"] != "running":
            services[service["name"]] = service
    return [services[name] for name in sorted(services)], sorted({names[n] for n in unreadable})


def stable_service_names(names: Iterable[str]) -> dict[str, str]:
    """Map per-user service instances such as ``CDPUserSvc_66d33`` to ``CDPUserSvc_*``.

    The suffix identifies a logon session, so it changes at every sign-in. Windows
    starts a set of these services per session: a suffix shared by at least three
    services is treated as one, so an ordinary name with a similar ending is kept.
    """
    names = list(names)
    suffixes = {name: match[1] for name in names if (match := _SESSION_SUFFIX.search(name))}
    shared = Counter(suffixes.values())
    return {
        name: name[: -len(suffixes[name])] + "*" if shared[suffixes.get(name, "")] >= 3 else name
        for name in names
    }


def _digest(path: Path) -> tuple[str | None, int | None, str | None]:
    """(SHA-256, size, error) of a regular file. Pipes and devices are never opened."""
    try:
        if not path.is_file():
            return None, None, "not a regular file" if path.exists() else "missing"
        digest, size = hashlib.sha256(), 0
        with path.open("rb") as handle:
            while block := handle.read(1024 * 1024):
                digest.update(block)
                size += len(block)
    except OSError as exc:
        return None, None, type(exc).__name__
    return digest.hexdigest(), size, None


def _file(path: Path) -> dict[str, Any]:
    absolute = Path(os.path.abspath(path.expanduser()))
    sha256, size, error = _digest(absolute)
    return {"path": str(absolute), "sha256": sha256, "size": size, "error": error}


def load(path: Path) -> tuple[dict[str, Any], str]:
    """Read and validate an approved inventory. Returns it with the file's SHA-256."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_INVENTORY_BYTES + 1)
    except OSError as exc:
        raise InventoryError(f"cannot read the approved inventory: {exc}") from exc
    if len(raw) > MAX_INVENTORY_BYTES:
        raise InventoryError(f"{path} is too large to be an inventory")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise InventoryError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise InventoryError(f"{path} is not an {SCHEMA_VERSION} inventory")
    try:
        _validate(data)
    except (KeyError, TypeError) as exc:
        raise InventoryError(f"{path} is not a complete inventory: {exc}") from exc
    return data, hashlib.sha256(raw).hexdigest()


def _validate(data: dict[str, Any]) -> None:
    """Check every field :func:`compare` uses. Raises KeyError or TypeError."""

    def need(holder: Any, key: str, *kinds: type) -> Any:
        if not isinstance(holder, dict):
            raise TypeError("expected an object")
        value = holder[key]
        if not isinstance(value, kinds):
            raise TypeError(f"{key} has the wrong type")
        return value

    def strings(holder: Any, key: str) -> None:
        if not all(isinstance(item, str) for item in need(holder, key, list)):
            raise TypeError(f"{key} must contain only text")

    optional = (str, type(None))
    need(data, "collected_at", str)
    need(need(data, "collector", dict), "elevated", bool, type(None))
    for field in HOST_FIELDS:
        need(need(data, "host", dict), field, str, int, type(None))
    for program in need(data, "programs", list):
        need(program, "exe", str)
        need(program, "sha256", *optional)
        strings(program, "users")
    for service in need(data, "services", list):
        need(service, "name", str)
        for field in (*SERVICE_FIELDS, "status"):
            need(service, field, *optional)
    for file in need(data, "files", list):
        need(file, "path", str)
        need(file, "sha256", *optional)
        need(file, "error", *optional)
    coverage = need(data, "coverage", dict)
    need(coverage, "services_supported", bool)
    strings(coverage, "services_unreadable")


def compare(approved: dict[str, Any], actual: dict[str, Any]) -> Comparison:
    """What changed since ``approved``. Both must be valid inventories."""
    notes: list[str] = []
    if approved["collector"]["elevated"] != actual["collector"]["elevated"]:
        notes.append(
            "Only one of the two inventories was taken as root or administrator, so they "
            "do not show the same processes and services. Repeat with the same rights."
        )
    differences = _compare_host(approved["host"], actual["host"])
    changed, not_running = _compare_programs(approved["programs"], actual["programs"], notes)
    differences += changed
    differences += _compare_services(approved, actual, notes)
    differences += _compare_files(approved["files"], actual["files"])
    return Comparison(tuple(differences), tuple(not_running), tuple(notes))


def _compare_host(approved: dict[str, Any], actual: dict[str, Any]) -> list[Difference]:
    return [
        Difference(
            "host",
            "changed",
            str(actual["hostname"]),
            field,
            approved[field],
            actual[field],
            f"The host's {field.replace('_', ' ')} is not the approved one.",
        )
        for field in HOST_FIELDS
        if approved[field] != actual[field]
    ]


def _compare_programs(
    approved: list[dict[str, Any]], actual: list[dict[str, Any]], notes: list[str]
) -> tuple[list[Difference], list[str]]:
    before = {normalize_executable(program["exe"]): program for program in approved}
    now = {normalize_executable(program["exe"]): program for program in actual}
    found: list[Difference] = []
    unhashed: list[str] = []
    for key, program in now.items():
        exe, old = program["exe"], before.get(key)
        if old is None:
            why = (
                "This program is running and was not in the approved inventory. It may "
                "simply not have been running when that was taken."
            )
            found.append(Difference("program", "added", exe, "exe", None, exe, why))
            continue
        if old["sha256"] is None or program["sha256"] is None:
            if old["sha256"] != program["sha256"]:
                unhashed.append(exe)
        elif old["sha256"] != program["sha256"]:
            why = "The executable file changed, for example through an update or a replacement."
            found.append(
                Difference(
                    "program", "changed", exe, "sha256", old["sha256"], program["sha256"], why
                )
            )
        if extra := sorted(set(program["users"]) - set(old["users"])):
            why = f"It now also runs as {', '.join(extra)}."
            found.append(
                Difference("program", "changed", exe, "users", old["users"], program["users"], why)
            )
    if before and not any(program["sha256"] for program in approved):
        notes.append(
            "Programs were not hashed when the inventory was approved, so a replaced "
            "executable is not detected."
        )
    if unhashed:
        notes.append(
            f"The files of {len(unhashed)} programs were hashed in only one inventory, so "
            f"their content was not compared: {', '.join(unhashed[:5])}"
        )
    return found, [program["exe"] for key, program in before.items() if key not in now]


def _compare_services(
    approved: dict[str, Any], actual: dict[str, Any], notes: list[str]
) -> list[Difference]:
    if not all(side["coverage"]["services_supported"] for side in (approved, actual)):
        notes.append("Services were not compared: Amphi lists services on Windows only.")
        return []
    before = {service["name"]: service for service in approved["services"]}
    now = {service["name"]: service for service in actual["services"]}
    hidden_before = set(approved["coverage"]["services_unreadable"])
    hidden_now = set(actual["coverage"]["services_unreadable"])
    found: list[Difference] = []
    for name, old in before.items():
        new = now.get(name)
        if new is None:
            change: Change = "unverified" if name in hidden_now else "removed"
            why = (
                "The service exists, but its configuration can no longer be read."
                if name in hidden_now
                else "An approved service no longer exists."
            )
            found.append(Difference("service", change, name, "name", name, None, why))
            continue
        for field in SERVICE_FIELDS:
            if old[field] != new[field]:
                why = f"The service's {field.replace('_', ' ')} is not the approved one."
                found.append(
                    Difference("service", "changed", name, field, old[field], new[field], why)
                )
        # Manual services start and stop all the time; automatic ones should stay up.
        if (
            new["start_type"] == "automatic"
            and old["status"] == "running"
            and new["status"] != "running"
        ):
            why = "This service starts automatically and was running when approved."
            found.append(
                Difference("service", "changed", name, "status", old["status"], new["status"], why)
            )
    for name, new in now.items():
        if name in before:
            continue
        if name in hidden_before:
            notes.append(f"Service {name} could not be read when the inventory was approved.")
            continue
        why = "This service was not in the approved inventory."
        found.append(Difference("service", "added", name, "name", None, new["binpath"], why))
    return found


def _compare_files(
    approved: list[dict[str, Any]], actual: list[dict[str, Any]]
) -> list[Difference]:
    now = {file["path"]: file for file in actual}
    found: list[Difference] = []
    for old in approved:
        path = old["path"]
        new = now.get(path) or {"sha256": None, "error": "not checked"}
        if (old["sha256"], old["error"]) == (new["sha256"], new["error"]):
            continue
        change: Change = "changed"
        field, was, is_now = "sha256", old["sha256"], new["sha256"]
        why = "The file's content is not the approved one."
        if new["error"] == "missing":
            change, field, was, is_now = "removed", "path", path, None
            why = "An approved file no longer exists."
        elif new["error"] is not None:
            change, is_now = "unverified", new["error"]
            why = "The file could not be read, so its content could not be checked."
        elif old["error"] == "missing":
            change, field, was, is_now = "added", "path", None, path
            why = "This file did not exist when the inventory was approved."
        found.append(Difference("file", change, path, field, was, is_now, why))
    return found
