<p align="center">
  <img src="assets/logo.png" alt="Amphi logo" width="360">
</p>

# Amphi

Amphi (K3V Labs) is a **local process resource monitor with manual, audited process
containment**. It is a Phase-0 MVP: a single-host lab tool for one trusted administrator.

> **Not production-ready.** Amphi is not an EDR, not an enterprise security platform and
> not a critical-infrastructure protection product. A resource-threshold event is a
> resource signal, never a malware verdict. The long-term product vision is in
> [docs/vision.md](docs/vision.md); none of it is implemented unless the table below says so.

## Status

Verified on 16 Dec 2026 at commit `e8eebb1`. "Tested" means the automated suite in `tests/` passed on that platform. Linux runs were in a container, not on a real server.

| Feature | Status | Windows 11 (local) | Linux | Notes |
|---|---|---|---|---|
| CLI `start` / `stop` / `status` / `isolate` | Implemented | Tested | Tested | Typer; `amphi` entry point |
| Detached daemon, duplicate-instance lock, PID + create-time metadata, stale-state cleanup, graceful stop | Implemented | Tested | Tested | Stop is a stop-request file in the state directory |
| Strict YAML configuration (unknown keys and bad values rejected) | Implemented | Tested | Tested | One schema, `daemon/config.py` |
| Per-process CPU and memory thresholds, CPU baseline priming, cooldown | Implemented | Tested | Tested | Polling with psutil; short-lived processes can be missed |
| Open-file count | Implemented (on alert only) | Tested with fakes | Tested | Collected only for processes that crossed a threshold |
| Structured JSONL logs with rotation | Implemented | Tested | Tested | `monitoring`, `lifecycle`, `error` streams; schema `amphi.event.v0` |
| Manual suspend / resume / kill | Implemented | Tested on child processes | Tested | Never automatic. Kill needs `--yes` or a prompt |
| PID-reuse protection | Implemented | Tested (handle path) | Tested (pidfd path) | Linux: pidfd. Windows: one verified `OpenProcess` handle |
| Self-protection (daemon, CLI and its parents) | Implemented | Tested | Tested | |
| Containment audit log | Implemented | Tested | Tested | Separate `audit.jsonl`; no action if it can't be written |
| Dry-run containment (`--dry-run`) | Implemented | Tested | Tested | Validates and audits, does not act |
| macOS | Not supported | — | — | Monitoring may work; containment refuses |
| Service installers (systemd, Windows Service) | Planned | — | — | |
| Console UI, IPC, control plane, agent identity | Planned | — | — | A demo-data console exists on a separate, unmerged branch |
| Detection rules, policy engine, evidence store, eBPF/ETW collectors | Planned | — | — | See [docs/architecture.md](docs/architecture.md) |
| DriftGuard, Ghost, Cerberus-Core, MorphBPF, AmphiLang, Swarm | Research only | — | — | No code |

## Install

Requires Python 3.10 or newer. From a fresh clone:

```bash
python -m venv .venv
# Linux:   . .venv/bin/activate
# Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"
amphi --help
```

An editable install is the supported way to run Amphi today. It registers the `amphi`
command and lets it find the bundled `config/amphi.yaml`; no `PYTHONPATH` changes are needed.

## Use

```bash
amphi start              # start the daemon in the background
amphi status             # config summary and daemon state
amphi stop               # ask the daemon to exit (does not touch other processes)

amphi isolate 12345 --action suspend --reason "runaway build"
amphi isolate 12345 --action resume
amphi isolate 12345 --action kill --reason "confirmed by operator" --yes
amphi isolate 12345 --action kill --dry-run   # validate and audit only
```

Every command takes `--config/-c PATH`. Without it, Amphi looks for `./amphi.yaml`, then
`./config/amphi.yaml`, then the checkout's `config/amphi.yaml`. A missing or empty file is an
error; defaults are never substituted silently.

Exit codes: `0` success, `1` containment refused or failed, `2` configuration or daemon-control error.

Containment needs OS permission over the target (same user, or root/Administrator).

## Configuration

`config/amphi.yaml` is the default and is fully commented. Relative paths are resolved against
the config file's directory; the defaults put state in `.amphi/` and logs in `logs/` at the
repository root.

| Section | Keys |
|---|---|
| `monitor` | `interval_seconds` (0.5–3600), `cpu_percent_threshold` (≥0 or null), `memory_percent_threshold` (0–100 or null), `monitored_processes`, `exclude_processes` (names or PIDs), `alert_cooldown_seconds`, `collect_open_files_on_alert` |
| `daemon` | `state_dir` |
| `logging` | `file`, `audit_file`, `level`, `max_bytes` (≥1024), `backup_count` (≥1) |
| `containment` | `protected_names`, `protected_executables` (absolute paths) |

## Logs and evidence

* `logging.file` (default `logs/amphi.jsonl`): one JSON object per line. Every record has
  `schema_version`, `event_id`, `timestamp` (UTC), `level`, `stream`, `event`, `message`, `host`.
  Events: `daemon_started`, `daemon_stopped`, `daemon_failed` (lifecycle),
  `resource_threshold_exceeded` (monitoring), `internal_error` (error).
* `logging.audit_file` (default `logs/audit.jsonl`): containment audit. Each `isolate` call
  writes `containment_requested` and then one of `containment_completed`, `containment_refused`,
  `containment_access_denied`, `containment_failed` or `containment_dry_run`, sharing an
  `action_id`. Fields: actor user, PID, host and elevation; target PID, name, creation time,
  executable, owner and parent PID; requested action; reason; result; error.
* Both files rotate at `max_bytes`, keeping `backup_count` old files. `.amphi/daemon.err.log`
  holds daemon stderr and keeps one old copy.

## File permissions

| | POSIX (Linux) | Windows |
|---|---|---|
| Directories Amphi creates (state, logs) | `0700` | Protected DACL: current user, SYSTEM, Administrators (Windows may add OWNER RIGHTS, which is the same user); no inheritance |
| State and log files (`daemon.json`, `amphi.lock`, `daemon.err.log`, `stop.request`, event and audit logs) | `0600` from creation, independent of the umask | Inherit the directory's DACL |
| Existing file with looser permissions | Tightened to `0600` | Left as is |
| Existing directory | Never changed; refused if a symlink, owned by another non-root user, or group/other-writable | Never changed; refused if a junction or link |
| Symlink at a state or log file path | Refused (`O_NOFOLLOW`); the target is not touched | Refused |

Permission failures stop the command with an error; they are never ignored. A user who
cannot read the daemon's state gets "Permission denied", not a false "stopped".
* Logs contain host names, process names, executable paths and user names. They contain no
  environment variables, command lines or credentials. They are not tamper-evident.

## Containment safety model

Containment is manual only; the daemon never suspends or kills anything. Before acting, Amphi:

1. identifies the target by PID **and** creation time (plus name as a consistency check);
2. refuses protected targets: PID 1 and 2 on Linux, PIDs 0–4 on Windows; the running daemon;
   any process running the daemon module; the CLI and all of its parent processes; built-in
   critical process names (refusal-only, because names can be spoofed); configured names and
   executables; Linux kernel threads; Windows processes owned by SYSTEM, LOCAL SERVICE or
   NETWORK SERVICE, or whose owner can't be read;
3. writes the audit `requested` record, and stops if that write fails;
4. re-verifies identity immediately before acting: on Linux via a pidfd, on Windows by reading
   creation time and image path from the same process handle that performs the action.

Known limitations are listed in [docs/security.md](docs/security.md). In short: suspension is
not isolation (children keep running, sockets stay open, the same user can resume it); there is
no authorization beyond OS permissions; logs are local and not tamper-evident.

## Testing

```bash
python -m pytest -v
ruff check . && ruff format --check .
mypy --platform linux && mypy --platform win32
```

Destructive tests only target child processes the suite starts itself.

| Platform | Result (16 Dec 2026) |
|---|---|
| Windows 11 Pro (local PC), Python 3.10, 3.11, 3.12, 3.13 | 99 passed, 18 skipped (POSIX-only tests) |
| Linux (cloud container), Python 3.10, 3.11, 3.12, 3.13, as root and non-root | 112 passed, 5 skipped (4 Windows-only; 1 root-only or non-root-only test) |
| Linux cross-user check (`scripts/cross_user_check.sh`, two real unprivileged users), Python 3.10–3.13 | 31 of 31 checks passed |
| GitHub Actions (`.github/workflows/python-tests.yml`) | Defined for Ubuntu and Windows × Python 3.10–3.13; not yet run |

## Repository layout

```text
cli/            Typer CLI: main.py, start.py (daemon control), isolate.py (audited containment)
daemon/         config.py, state.py (lock, PID metadata), run.py (daemon loop),
                logging_utils.py, watchdog/monitor.py, platform/{base,linux,windows}.py
config/         amphi.yaml (default configuration)
tests/          pytest suite
docs/           architecture.md, security.md, recovery-report.md, licensing.md, vision.md
assets/         logo.png
```

## License

No license has been chosen. Until the owner adds one, all rights are reserved by the author.
The options are summarised in [docs/licensing.md](docs/licensing.md).
