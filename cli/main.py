"""Amphi CLI: start, stop, status, and manual process containment."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from daemon.config import ConfigError, load_config
from daemon.platform.base import ContainmentError
from cli.isolate import isolate_process
from cli.start import DaemonControlError, describe_status, start_daemon, stop_daemon

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Local infrastructure monitor and manual process containment.",
)

ConfigOption = Annotated[
    Optional[Path],
    typer.Option("--config", "-c", help="Path to amphi.yaml."),
]


def resolve_config(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit.expanduser().resolve()
    local = Path.cwd() / "amphi.yaml"
    if local.is_file():
        return local.resolve()
    packaged = Path(__file__).resolve().parents[1] / "config" / "amphi.yaml"
    if packaged.is_file():
        return packaged
    raise ConfigError("amphi.yaml was not found. Pass --config or create amphi.yaml.")


@app.command()
def start(config: ConfigOption = None) -> None:
    """Start the monitoring daemon in the background."""
    try:
        path = resolve_config(config)
        pid, _create_time = start_daemon(path)
    except (ConfigError, DaemonControlError) as exc:
        _fail(exc)
    typer.echo(f"Amphi daemon started with PID {pid}")


@app.command()
def stop(config: ConfigOption = None) -> None:
    """Ask the monitoring daemon to exit. This does not terminate other processes."""
    try:
        path = resolve_config(config)
        state = stop_daemon(path)
    except (ConfigError, DaemonControlError) as exc:
        _fail(exc)
    typer.echo(f"Amphi daemon {state}")


@app.command()
def status(config: ConfigOption = None) -> None:
    """Show configuration and whether the local daemon is the recorded process."""
    try:
        loaded = load_config(resolve_config(config))
    except ConfigError as exc:
        _fail(exc)
    for line in describe_status(loaded):
        typer.echo(line)


@app.command()
def isolate(
    pid: int = typer.Argument(..., help="Process ID to contain."),
    action: str = typer.Option(
        "suspend",
        "--action",
        help="suspend, resume, or kill. kill terminates the process.",
    ),
) -> None:
    """Manually suspend, resume, or terminate one process."""
    try:
        identity = isolate_process(pid, action)
    except (ContainmentError, ValueError) as exc:
        _fail(exc, code=1)
    typer.echo(f"{action} applied to PID {identity.pid} ({identity.name})")


def _fail(exc: BaseException, code: int = 2) -> None:
    if isinstance(exc, ConfigError):
        code = 2
    typer.echo(f"error: {exc}", err=True)
    raise typer.Exit(code)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
