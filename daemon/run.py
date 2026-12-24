"""Daemon entry point.

The monitor records resource anomalies. It does not suspend or terminate
processes. Containment stays on the explicit CLI path.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import time
from pathlib import Path

import psutil

from daemon.config import AmphiConfig, ConfigError, load_config
from daemon.logging_utils import configure_logging, log_event, shutdown_logging
from daemon.state import (
    DaemonLock,
    DaemonLockError,
    clear_metadata,
    clear_stop_request,
    ensure_private_dir,
    request_stop,
    running_metadata,
    stop_requested,
    write_metadata,
)
from daemon.watchdog.monitor import ProcessMonitor


def serve(config_path: Path) -> int:
    config = load_config(config_path)
    state_dir = config.daemon.state_dir
    ensure_private_dir(state_dir)
    lock = DaemonLock(state_dir / "amphi.lock")
    lock.acquire()
    try:
        return _serve_locked(config)
    finally:
        lock.release()


def _serve_locked(config: AmphiConfig) -> int:
    state_dir = config.daemon.state_dir
    logger = configure_logging(config.logging)
    clear_stop_request(state_dir)
    me = psutil.Process()
    write_metadata(
        state_dir,
        pid=me.pid,
        create_time=float(me.create_time()),
        config_path=config.source_path,
    )
    stopped = False

    def _request_stop(signum: int, _frame: object) -> None:
        del signum
        request_stop(state_dir)

    signal.signal(signal.SIGINT, _request_stop)
    if hasattr(signal, "SIGTERM"):
        try:
            signal.signal(signal.SIGTERM, _request_stop)
        except (OSError, ValueError):
            pass

    monitor = ProcessMonitor(config.monitor, logger)
    try:
        log_event(
            logger,
            logging.INFO,
            "daemon started",
            stream="lifecycle",
            event="daemon_started",
            pid=me.pid,
            create_time=float(me.create_time()),
            config=str(config.source_path),
        )
        monitor.prime()
        while not stop_requested(state_dir):
            try:
                monitor.scan_once()
            except Exception:
                log_event(
                    logger,
                    logging.ERROR,
                    "process scan failed",
                    exc_info=True,
                    stream="error",
                    event="internal_error",
                    component="monitor",
                )
            if _wait(state_dir, config.monitor.interval_seconds):
                break
        log_event(
            logger,
            logging.INFO,
            "daemon stopped",
            stream="lifecycle",
            event="daemon_stopped",
            pid=me.pid,
        )
        stopped = True
        return 0
    finally:
        if not stopped:
            log_event(
                logger,
                logging.ERROR,
                "daemon stopping after an error",
                exc_info=True,
                stream="lifecycle",
                event="daemon_failed",
                pid=me.pid,
            )
        clear_metadata(state_dir)
        clear_stop_request(state_dir)
        shutdown_logging()


def _wait(state_dir: Path, seconds: float) -> bool:
    """Sleep until ``seconds`` elapse. Return True when a stop was requested."""
    deadline = time.monotonic() + seconds
    while True:
        if stop_requested(state_dir):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.2, remaining))


def daemon_status(state_dir: Path) -> dict[str, object] | None:
    data = running_metadata(state_dir)
    if data is None:
        return None
    return {
        "pid": data["pid"],
        "create_time": data["create_time"],
        "config_path": data.get("config_path"),
        "started_at": data.get("started_at"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="amphi-daemon", description="Run the Amphi monitor")
    parser.add_argument("--config", required=True, help="Path to amphi.yaml")
    args = parser.parse_args(argv)
    if sys.platform == "win32":
        from daemon.platform.win_security import protect_current_process

        # Already true for a daemon started by the CLI; needed when run directly.
        protect_current_process()
    try:
        return serve(Path(args.config))
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except DaemonLockError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
