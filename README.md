<p align="center">
  <img src="assets/logo.png" alt="Amphi logo" width="360">
</p>

# Amphi

Amphi (K3V Labs) is a **local process resource monitor with manual, audited process
containment**. It is a Phase-0 MVP: a single-host lab tool for one trusted administrator.

> **Pre-alpha. Nothing shows that it is ready for production.** Amphi is not an EDR, not an
> enterprise security platform and not a critical-infrastructure protection product. A resource-threshold event is a
> resource signal, never a malware verdict. The long-term product vision is in
> [docs/vision.md](docs/vision.md); none of it exists unless the tables below say so.

## Status

Each capability has one of five labels:

| Label | Meaning |
|---|---|
| **VALIDATED** | TESTED, and also run on a real machine of that platform, the way it is meant to be used |
| **TESTED** | Working code, and its automated tests ran and passed on that platform with this version. A container or a CI runner counts |
| **IMPLEMENTED** | Working code, but the evidence for that platform is older than this version or incomplete. The note says what is missing |
| **PLANNED** | The direction is defined. There is no code |
| **RESEARCH** | Whether and how to build it is still open. There is no code |

Every TESTED below comes from a Linux container, not from a real server, so nothing is VALIDATED yet.
[The feature inventory](docs/PROJECT_FEATURE_INVENTORY.md) traces each feature to its source, tests and
evidence. Not proven for this version:

* that it works on **Windows**. The evidence there is from earlier versions;
* that it passes in **GitHub Actions**;
* that it runs well on a real Linux server, or for a long time on a busy host.

| Capability | Linux | Windows | Notes |
|---|---|---|---|
| CLI `start`, `stop`, `status`, `isolate` | TESTED | IMPLEMENTED ¹ | Typer, `amphi` entry point |
| Detached daemon: one instance, PID and creation-time metadata, stale-state cleanup, clean stop | TESTED | IMPLEMENTED ¹ | `amphi stop` leaves a stop request in the state directory. On Linux, SIGTERM and SIGINT also stop it cleanly |
| Strict YAML configuration | TESTED | IMPLEMENTED ¹ | Unknown keys and unusable values are errors |
| CPU and memory thresholds per process, with alert cooldown | TESTED | IMPLEMENTED ¹ | Polling with psutil. Processes shorter than the interval are missed |
| Open-file count on alert | TESTED | IMPLEMENTED ¹ | Only for processes that crossed a threshold |
| JSONL logs with rotation | TESTED | IMPLEMENTED ¹ | Streams `monitoring`, `lifecycle`, `error`; schema `amphi.event.v0` |
| Manual suspend, resume and kill, with `--dry-run` | TESTED | IMPLEMENTED ¹ | Never automatic. Kill needs `--yes` or a prompt |
| Separate audit log for containment | TESTED | IMPLEMENTED ¹ | No action if the request can't be recorded |
| Protection against PID reuse | TESTED | IMPLEMENTED ¹ | Linux: pidfd. Windows: one verified process handle |
| Refusal to act on Amphi itself, the caller and critical processes | TESTED | IMPLEMENTED ¹ | |
| Private state and log files | TESTED | IMPLEMENTED ¹ | See [File permissions](#file-permissions) |
| Another user can't control the daemon, or use Amphi on your processes | TESTED | IMPLEMENTED ² | Tested with two real unprivileged accounts |
| Host inventory and drift (`amphi inventory`, `amphi drift`) | TESTED | IMPLEMENTED ¹ | This host, on demand. Services on Windows only |
| macOS | Not supported | | Monitoring may work; containment refuses |

¹ The Windows tests last passed in full in GitHub Actions on commit `596d4cc` (22 Dec 2026, Python
3.10 to 3.13). Inventory, drift and the later security fixes are newer than that, and are not
proven on Windows.

² That GitHub Actions run also showed that, at `596d4cc`, a second Windows user could end the daemon
and kill processes through Amphi. The fix is in this version. It passed 71 of 71 checks on one
Windows 11 PC with Python 3.12 on 22 Dec 2026, and has not run in GitHub Actions yet.

### Vision areas

The long-term vision is in [docs/vision.md](docs/vision.md). This is how much of each area exists.

| Area | In this version | The rest of the area |
|---|---|---|
| Advanced System Monitoring | TESTED on Linux, IMPLEMENTED on Windows: CPU, memory and open files per process, and an on-demand inventory | PLANNED: storage, temperature, service health, history, native collectors (eBPF, ETW) |
| Threat Detection | None. A threshold event says that a process uses many resources, not that it is a threat | PLANNED: rules, behavioral baselines, correlation |
| Controlled Response | TESTED on Linux, IMPLEMENTED on Windows: manual, audited suspend, resume and kill | PLANNED: policies, approvals, rollback. Nothing is automatic |
| Forensics | TESTED on Linux, IMPLEMENTED on Windows: local JSONL events and audit records, not tamper-evident | PLANNED: evidence store, timelines, export. RESEARCH: replay |
| Database Guardian | None | PLANNED |
| Device Security | None | PLANNED |
| Platform Observability | None | PLANNED: OpenTelemetry ingestion |
| DriftGuard | None. `amphi drift` only compares one host with a saved inventory; it is not DriftGuard | PLANNED: statistical baselines. RESEARCH: machine learning, cause analysis |
| Built Environment | None | PLANNED: read-only sensor data. Amphi will not judge structural safety |
| Infrastructure Intelligence | None | RESEARCH: not described in the vision document yet |

Also PLANNED, with no code here: service installers (systemd, Windows Service), console, IPC, control
plane, agent identity, policy engine. A demo-data console exists on a separate, unmerged branch. Also
RESEARCH: Ghost, Cerberus-Core, MorphBPF, AmphiLang, Swarm Intelligence.

## Install

Requires Python 3.10 or newer on Linux or Windows.

```bash
git clone https://github.com/kauand3v/amphi.git
cd amphi
python -m venv .venv
# Linux:   . .venv/bin/activate
# Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"
amphi --help
```

On Linux, use `python3` for the first command if there is no `python`. Debian and Ubuntu also need
the `python3-venv` package.

To only run Amphi, `python -m pip install -e .` is enough; `[dev]` adds the test and lint tools.
There is no `requirements.txt`: `pyproject.toml` is the only list of dependencies.

An editable install is the supported way to run Amphi today. It registers the `amphi`
command and lets it find the bundled `config/amphi.yaml`; no `PYTHONPATH` changes are needed.
An installed wheel works too, but contains no configuration: copy
[config/amphi.yaml](config/amphi.yaml) and pass it with `--config`.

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

The commands above take `--config/-c PATH`. Without it, Amphi looks for `./amphi.yaml`, then
`./config/amphi.yaml`, then the checkout's `config/amphi.yaml`. A missing or empty file is an
error; defaults are never substituted silently. As root or administrator, a file found through
the current directory is refused: pass `--config` to use it. The configuration decides which
files Amphi writes to, so another user must not be able to choose it by planting a file.

![Terminal recording: starting the daemon, a refused second start, status and stop](assets/terminal-demos/lifecycle.svg)

The recordings on this page show the real output of real commands. `python scripts/record_terminal.py`
makes them again.

Exit codes: `0` success, `1` containment refused or failed, `2` configuration, daemon-control or
inventory error, `3` drift found.

### Inventory and drift

Both commands only read. They start, stop and change nothing.

```bash
amphi inventory --file /etc/nginx/nginx.conf --output approved.json   # review it, then keep it
amphi drift approved.json          # exit code 0: matches, 3: differences to review
amphi drift approved.json --json   # the same, for scripts
```

![Terminal recording: an approved inventory, a changed file and the reported difference](assets/terminal-demos/drift.svg)

* An inventory holds the host's operating system, running programs grouped by executable (with
  SHA-256, users and instance count), Windows services with their configured command, account and
  start type, and the hash of each `--file`. `--no-hash` skips hashing programs. It holds no
  process command lines or environment variables, which can contain passwords.
* An existing file is never overwritten. Saving prints the file's SHA-256 and `drift` prints it
  again. Keep a copy elsewhere: Amphi does not sign the file, so only you can tell if it changed.
* Reported as drift: a program that was not running when approved, a changed executable, a program
  running as an additional user, a service that was added, removed, reconfigured or can no longer
  be read, an automatic service that stopped, and a tracked file that changed, disappeared or can
  no longer be read. A difference is a fact to review, not proof of a problem.
* Approved programs that are not running are counted but are not drift. On a desktop, tools that
  come and go appear as added programs; hosts with a stable workload give clearer results.
* Take both inventories with the same rights. An unprivileged user sees fewer programs, and
  Amphi says so when the rights differ. On Linux, a process whose program the kernel hides from
  the current user is listed as unidentified, never under the name it gives itself. Scripts run
  by one interpreter look like one program.

Containment needs OS permission over the target: the same user, or root on Linux. On Windows
Amphi acts only on processes of the same user, even when it runs as Administrator.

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
  `schema_version`, `event_id`, `timestamp` (UTC), `level`, `stream`, `event`, `message`, `host`,
  `logger`.
  Events: `daemon_started`, `daemon_stopped`, `daemon_failed` (lifecycle),
  `resource_threshold_exceeded` (monitoring), `internal_error` (error).
* `logging.audit_file` (default `logs/audit.jsonl`): containment audit. An `isolate` call writes
  `containment_requested` once the target is identified and allowed, and then one of
  `containment_completed`, `containment_refused`, `containment_access_denied`,
  `containment_failed` or `containment_dry_run`, sharing an `action_id`. A target refused while it
  is identified leaves only the refusal. A kill that you don't confirm, an invalid option and a
  configuration error stop before the audit log and leave no record. Fields: actor user, PID, host
  and elevation; target PID, name, creation time,
  executable, owner and parent PID; requested action; reason; result; error. A denial
  records in `denied_by` whether Amphi or the operating system refused. On Windows the actor's
  SID is recorded too, and the target owner's SID when known.
* Both files rotate at `max_bytes`, keeping `backup_count` old files. `.amphi/daemon.err.log`
  holds daemon stderr and keeps one old copy.
* Logs contain host names, process names, executable paths and user names. They contain no
  environment variables, command lines or credentials. They are not tamper-evident.

## File permissions

| | POSIX (Linux) | Windows |
|---|---|---|
| Directories Amphi creates (state, logs) | `0700` | Protected DACL: current user, SYSTEM, Administrators (Windows may add OWNER RIGHTS, which is the same user); no inheritance |
| State and log files (`daemon.json`, `amphi.lock`, `daemon.err.log`, `stop.request`, event and audit logs) | `0600` from creation, independent of the umask | Inherit the directory's DACL |
| Existing file with looser permissions | Tightened to `0600`; refused if another user owns it | Refused if its ACL grants anyone else access |
| Existing directory | Never changed; refused if a symlink, owned by another non-root user, or group/other-writable | Never changed; refused if a junction or link, or if its ACL grants anyone else access |
| Symlink at a state or log file path | Refused (`O_NOFOLLOW`); the target is not touched | Refused |

Permission failures stop the command with an error; they are never ignored. A user who
cannot read the daemon's state gets "Permission denied", not a false "stopped". A link above the
configured directories, such as a home directory that is itself a link, is followed as usual.

## Containment safety model

Containment is manual only; the daemon never suspends or kills anything. Before acting, Amphi:

1. identifies the target by PID **and** creation time (plus name as a consistency check);
2. refuses protected targets: PID 1 and 2 on Linux, PIDs 0–4 on Windows; the running daemon;
   any process running the daemon module; the CLI and all of its parent processes; built-in
   critical process names (refusal-only, because names can be spoofed); configured names and
   executables; Linux kernel threads; Windows processes owned by SYSTEM, LOCAL SERVICE or
   NETWORK SERVICE, or whose owner can't be read. On Windows it also refuses processes of any
   other user, compared by token SID, even for administrators;
3. writes the audit `requested` record, and stops if that write fails;
4. re-verifies identity immediately before acting: on Linux via a pidfd, on Windows by reading
   creation time and image path from the same process handle that performs the action.

![Terminal recording: dry run, suspend, resume and kill of a sleep process, a refusal, and the audit events](assets/terminal-demos/containment.svg)

Known limitations are listed in [docs/security.md](docs/security.md). In short: suspension is
not isolation (children keep running, sockets stay open, the same user can resume it); there is
no authorization beyond OS permissions and the Windows same-user rule; logs are local and not
tamper-evident. On a Windows PC with many processes one scan can take longer than the interval, and
`amphi stop` can then give up after 15 seconds although the daemon stops later.

## Testing

```bash
python -m pytest -v
ruff check . && ruff format --check .
mypy --platform linux && mypy --platform win32
python scripts/check_docs.py      # the documentation still matches the code
```

Destructive tests only target child processes the suite starts itself. The two-account tests
create and delete temporary users, so run them only on a disposable machine:

```bash
sudo PYTHON=python3.12 bash scripts/cross_user_check.sh       # Linux
```

On Windows, `scripts/windows_cross_user_check.ps1` does the same from an elevated PowerShell.

| Platform | Version | Result |
|---|---|---|
| Linux container, Python 3.10 to 3.14, as root; 3.11 to 3.13 also as a normal user | This one, 24 Dec 2026 | 222 passed, 21 skipped on each (mostly Windows-only tests). 46 of the 222 test the documentation check |
| Linux, two real unprivileged users | This one, 24 Dec 2026 | 31 of 31 checks passed |
| Windows, all tests | This one | **Not proven**: no complete run yet |
| GitHub Actions, all jobs | This one | **Not proven**: this version was published without a result |
| GitHub Actions, Windows, Python 3.10 to 3.13 | `596d4cc`, 22 Dec 2026 | 122 passed, 17 skipped on each (POSIX-only tests) |
| GitHub Actions, Windows, two real users | `596d4cc`, 22 Dec 2026 | **Failed**: 7 checks. See note ² under [Status](#status) |
| Windows 11 PC, two real users, Python 3.12 | `596d4cc` with the fix, 22 Dec 2026 | 71 of 71 checks passed |

What was skipped and why, test by test, and what has not run is in
[reports/TEST_RESULTS.md](reports/TEST_RESULTS.md).

Run `python scripts/check_docs.py` by hand after a change. Nothing runs it before a commit. The pytest
suite runs it too.

## Documentation

| Document | For |
|---|---|
| [Architecture](docs/PROJECT_ARCHITECTURE.md) | How it works, in ten diagrams |
| [Codebase map](docs/PROJECT_CODEBASE_MAP.md) | Every module, command, setting and test |
| [Feature inventory](docs/PROJECT_FEATURE_INVENTORY.md) | Each feature from source to evidence |
| [Security notes](docs/security.md) | Trust model, boundaries and remaining risks |
| [Changelog](CHANGELOG.md) and [roadmap](ROADMAP.md) | What changed, and what comes next |
| [Documentation status](docs/DOCUMENTATION_STATUS.md) | Which documents are current, and how that is checked |

## Repository layout

```text
cli/            Typer CLI: main.py, start.py (daemon control), isolate.py (audited containment),
                inventory.py (inventory and drift)
daemon/         config.py, state.py (lock, PID metadata), run.py (daemon loop),
                secure_fs.py (private files and directories), logging_utils.py,
                inventory.py, watchdog/monitor.py,
                platform/{base,linux,windows,win_security}.py
config/         amphi.yaml (default configuration)
tests/          pytest suite
scripts/        two-account permission tests, documentation check, terminal recorder
docs/           current documentation, plan and vision
reports/        dated reports: repository recovery and documentation audit, December 2026
assets/         logo and terminal recordings
```

The complete tree is in the [codebase map](docs/PROJECT_CODEBASE_MAP.md#directory-tree).

## License

No license has been chosen. Until the owner adds one, all rights are reserved by the author.
The options are summarised in [docs/licensing.md](docs/licensing.md).
