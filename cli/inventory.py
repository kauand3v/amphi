"""``amphi inventory`` and ``amphi drift``: read-only commands that change no process."""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
from typing import Annotated, Any, Optional

import typer

from cli.isolate import is_elevated
from daemon.inventory import Comparison, InventoryError, collect, compare, load

DRIFT_EXIT_CODE = 3

JsonOption = Annotated[bool, typer.Option("--json", help="Print JSON instead of text.")]


def inventory(
    files: Annotated[
        Optional[list[Path]],  # noqa: UP045 - Typer needs Optional on Python 3.10
        typer.Option("--file", "-f", help="Also record this file's hash. Repeatable."),
    ] = None,
    output: Annotated[
        Optional[Path],  # noqa: UP045
        typer.Option("--output", "-o", help="Save as JSON. An existing file is never replaced."),
    ] = None,
    hash_programs: Annotated[
        bool,
        typer.Option("--hash/--no-hash", help="Hash the executable file of every program."),
    ] = True,
    as_json: JsonOption = False,
) -> None:
    """Record this host, its running programs, services (Windows) and chosen files."""
    data = collect(files or (), elevated=is_elevated(), hash_programs=hash_programs)
    text = json.dumps(data, indent=2)
    if output is not None:
        try:
            _write_new(output, text)
            _data, digest = load(output)
        except (OSError, InventoryError) as exc:
            typer.echo(f"error: inventory not saved: {exc}", err=True)
            raise typer.Exit(2) from exc
        typer.echo(f"saved: {output}\nsha256: {digest}", err=as_json)
    if as_json:
        typer.echo(text)
        return
    coverage = data["coverage"]
    services = str(len(data["services"])) if coverage["services_supported"] else "not supported"
    for line in (
        f"host: {data['host']['hostname']} ({data['host']['system']} {data['host']['version']})",
        f"programs: {len(data['programs'])} from {coverage['processes_seen']} processes",
        f"processes without a readable executable: {len(coverage['processes_unidentified'])}",
        f"programs that could not be hashed: {len(coverage['programs_unhashed'])}",
        f"services: {services}, {len(coverage['services_unreadable'])} unreadable",
        f"files: {len(data['files'])}",
        *(f"file not recorded, {f['error']}: {f['path']}" for f in data["files"] if f["error"]),
    ):
        typer.echo(printable(line))


def drift(
    approved: Annotated[Path, typer.Argument(help="An inventory saved with --output.")],
    as_json: JsonOption = False,
) -> None:
    """Compare this host with an approved inventory. Exit code 3 means it differs."""
    try:
        before, digest = load(approved)
    except InventoryError as exc:
        typer.echo(f"error: {printable(str(exc))}", err=True)
        raise typer.Exit(2) from exc
    hashed = any(program["sha256"] for program in before["programs"])
    now = collect(
        [Path(file["path"]) for file in before["files"]],
        elevated=is_elevated(),
        hash_programs=hashed,
    )
    result = compare(before, now)
    if as_json:
        report = {
            "schema_version": "amphi.drift.v0",
            "approved": {
                "path": str(approved),
                "sha256": digest,
                "collected_at": before["collected_at"],
            },
            "actual": {
                key: now[key] for key in ("snapshot_id", "collected_at", "collector", "coverage")
            },
            **dataclasses.asdict(result),
        }
        typer.echo(json.dumps(report, indent=2))
    else:
        _print(result, f"{approved} (sha256 {digest}, taken {before['collected_at']})")
    if result.differences:
        raise typer.Exit(DRIFT_EXIT_CODE)


def _print(result: Comparison, approved: str) -> None:
    typer.echo(printable(f"approved: {approved}"))
    for item in result.differences:
        typer.echo(printable(f"{item.change} {item.category} {item.subject}: {item.explanation}"))
        if item.change == "changed":
            typer.echo(printable(f"    {item.field}: {_show(item.approved)}"))
            typer.echo(printable(f"    {' ' * len(item.field)}  -> {_show(item.actual)}"))
    for note in result.notes:
        typer.echo(printable(f"note: {note}"))
    if result.not_running:
        typer.echo(f"approved programs not running now (not drift): {len(result.not_running)}")
    count = len(result.differences)
    typer.echo(
        f"{count} differences to review. A difference is not proof of a problem."
        if count
        else "This host matches the approved inventory."
    )


def _show(value: Any) -> str:
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


def printable(text: str) -> str:
    """Escape control characters: names of processes and files are chosen by others."""
    return "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in text)


def _write_new(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text + "\n")


def register(app: typer.Typer) -> None:
    app.command()(inventory)
    app.command()(drift)
