"""Amphi CLI: start, stop, status, and manual process containment."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, NoReturn, Optional

import typer

from cli.inventory import register as register_inventory
from cli.isolate import ACTIONS, is_elevated, isolate_process
from cli.start import DaemonControlError, describe_status, start_daemon, stop_daemon
from daemon.config import ConfigError, load_config
from daemon.platform.base import ContainmentError

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Local process resource monitor with manual, audited process containment.",
)

ConfigOption = Annotated[
    Optional[Path],  # noqa: UP045 - Typer needs Optional on Python 3.10
    typer.Option("--config", "-c", help="Path to amphi.yaml."),
]


def resolve_config(explicit: Path | None) -> Path:
    """Find the configuration file.

    Order: ``--config``; ``./amphi.yaml``; ``./config/amphi.yaml``; the
    ``config/amphi.yaml`` of the source checkout this CLI was installed from.
    A missing file is an error: built-in defaults are never substituted silently.

    As root or administrator, a file found through the current directory is
    refused. The configuration chooses which files Amphi creates, appends to and
    makes private, so whoever can write to that directory would choose them too.
    """
    if explicit is not None:
        return explicit.expanduser().resolve()
    bundled = Path(__file__).resolve().parents[1] / "config" / "amphi.yaml"
    for candidate in (Path.cwd() / "amphi.yaml", Path.cwd() / "config" / "amphi.yaml", bundled):
        if not candidate.is_file():
            continue
        found = candidate.resolve()
        if found != bundled and is_elevated() is not False:
            raise ConfigError(
                f"running as root or administrator, so {found} from the current directory "
                f"is not used automatically. If you trust it, pass --config {found}"
            )
        return found
    raise ConfigError("amphi.yaml was not found. Pass --config or create amphi.yaml.")


@app.command()
def start(config: ConfigOption = None) -> None:
    """Start the monitoring daemon in the background."""
    try:
        path = resolve_config(config)
        pid, _create_time = start_daemon(path)
    except (ConfigError, DaemonControlError, OSError) as exc:
        _fail(exc)
    typer.echo(f"Amphi daemon started with PID {pid}")


@app.command()
def stop(config: ConfigOption = None) -> None:
    """Ask the monitoring daemon to exit. This does not terminate other processes."""
    try:
        path = resolve_config(config)
        state = stop_daemon(path)
    except (ConfigError, DaemonControlError, OSError) as exc:
        _fail(exc)
    typer.echo(f"Amphi daemon {state}")


@app.command()
def status(config: ConfigOption = None) -> None:
    """Show configuration and whether the local daemon is the recorded process."""
    try:
        loaded = load_config(resolve_config(config))
        lines = describe_status(loaded)
    except (ConfigError, OSError) as exc:
        _fail(exc)
    for line in lines:
        typer.echo(line)


@app.command()
def isolate(
    pid: int = typer.Argument(..., help="Process ID to contain."),
    action: str = typer.Option(
        "suspend",
        "--action",
        help="suspend, resume, or kill. kill terminates the process and needs confirmation.",
    ),
    reason: str = typer.Option(
        "manual operator action",
        "--reason",
        help="Why this action is taken. Recorded in the audit log.",
    ),
    yes: bool = typer.Option(False, "--yes", help="Confirm a kill without prompting."),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Validate and audit the request without acting."
    ),
    config: ConfigOption = None,
) -> None:
    """Manually suspend, resume, or terminate one process. Every attempt is audited."""
    if action not in ACTIONS:
        _fail(
            ValueError(f"unsupported action {action!r}; expected one of: kill, resume, suspend"), 1
        )
    try:
        loaded = load_config(resolve_config(config))
    except ConfigError as exc:
        _fail(exc)
    if action == "kill" and not dry_run and not yes:
        if not typer.confirm(f"Terminate PID {pid}? This cannot be undone.", default=False):
            _fail(ValueError("kill not confirmed; nothing was done (use --yes to confirm)"), 1)
    try:
        result = isolate_process(pid, action, config=loaded, reason=reason, dry_run=dry_run)
    except (ContainmentError, ValueError, OSError) as exc:
        _fail(exc, code=1)
    verb = "validated (dry run, not performed)" if result.dry_run else "applied"
    typer.echo(
        f"{action} {verb} for PID {result.identity.pid} ({result.identity.name}); "
        f"audit action_id {result.action_id}"
    )


register_inventory(app)


def _fail(exc: BaseException, code: int = 2) -> NoReturn:
    if isinstance(exc, ConfigError):
        code = 2
    typer.echo(f"error: {exc}", err=True)
    raise typer.Exit(code)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
