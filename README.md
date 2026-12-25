<p align="center">
  <img src="assets/logo.png" alt="Amphi logo" width="360">
</p>

# Amphi

Amphi (K3V Labs) is a **local process resource monitor with manual, audited process
containment**, for Linux and Windows. A background daemon records processes that cross a CPU or
memory threshold. An operator can suspend, resume or kill a process by hand, and each action is
written to an audit log. Amphi can also save an inventory of the host and show what changed since.

> **Pre-alpha. Nothing shows that it is ready for production.** Amphi is a single-host lab tool for
> one trusted administrator. It is not an EDR, not an enterprise security platform and not a
> critical-infrastructure protection product. A resource-threshold event is a resource signal, never
> a malware verdict. The long-term product vision is in [docs/vision.md](docs/vision.md); none of it
> exists unless the tables below say so.

[Status](#status) · [Install](#install) · [Use](#use) · [Architecture](#architecture) ·
[Security model](#security-model) · [Known limitations](#known-limitations) ·
[Development](#development) · [Roadmap](#roadmap)

## Status

Checked on 24 Dec 2026:

* **Where the code is.** On the branch `recovery/restore-main`. Three commits (`bc706dc`, `001d1e6`
  and `92612d2`) restored it on that day, pushed without force. The default branch `main` was not
  changed. It is still at `41a0a61`, an older tree in which almost every source file is empty, so a
  plain `git clone` does not give you a working Amphi.
* **What was checked.** All 15 GitHub Actions jobs
  [passed on `92612d2`](https://github.com/kauand3v/amphi/actions/runs/51477347609), on Ubuntu and on
  Windows Server. One of them uses two real accounts to check that a Windows user cannot control the
  daemon and processes of another. It had failed on an earlier version, `596d4cc`.
* **What changed after that run.** A failed `amphi start` no longer leaves a daemon running. See
  [When a start fails](#when-a-start-fails). This change passed all tests in a Linux container on
  25 Dec 2026. It has not run on Windows or in GitHub Actions yet.
* **What is still broken.** `amphi start` opens a visible terminal window on Windows. See
  [Known limitations](#known-limitations).
* **What is not finished.** The Amphi Product Experience and the final recovery report. Neither is in
  this repository.

The labels in this README mean:

| Label | Meaning |
|---|---|
| **IMPLEMENTED** | The code exists in this repository |
| **TESTED** | It also passed a documented test |
| **CI-VERIFIED** | Its tests also passed in the GitHub Actions run above, on that platform |
| **IN PROGRESS** | Partly implemented, or waiting for validation |
| **PLANNED** | Not implemented |

CI-VERIFIED does not mean ready for production. A CI machine is new and lives for minutes. Amphi has
not been run on a real server, or for a long time on a busy host.

| Capability | Linux | Windows | Notes |
|---|---|---|---|
| CLI `start`, `stop`, `status`, `isolate` | TESTED ¹ | IMPLEMENTED ¹, one open fault in `start` | Typer, `amphi` entry point |
| Detached daemon: one instance, PID and creation-time metadata, stale-state cleanup, clean stop, nothing left after a failed start | TESTED ¹ | IMPLEMENTED ¹ | `amphi stop` leaves a stop request in the state directory. On Linux, SIGTERM and SIGINT also stop it cleanly |
| Strict YAML configuration | CI-VERIFIED | CI-VERIFIED | Unknown keys and unusable values are errors |
| CPU and memory thresholds per process, with alert cooldown | CI-VERIFIED | CI-VERIFIED | Polling with psutil. Processes shorter than the interval are missed |
| Open-file count on alert | CI-VERIFIED | CI-VERIFIED | Only for processes that crossed a threshold |
| JSONL logs with rotation | CI-VERIFIED | CI-VERIFIED | Streams `monitoring`, `lifecycle`, `error`; schema `amphi.event.v0` |
| Manual suspend, resume and kill, with `--dry-run` | CI-VERIFIED | CI-VERIFIED | Never automatic. Kill needs `--yes` or a prompt |
| Separate audit log for containment | CI-VERIFIED | CI-VERIFIED | No action if the request can't be recorded |
| Protection against PID reuse | CI-VERIFIED | CI-VERIFIED | Linux: pidfd. Windows: one verified process handle |
| Refusal to act on Amphi itself, the caller and critical processes | CI-VERIFIED | CI-VERIFIED | |
| Private state and log files | CI-VERIFIED | CI-VERIFIED ² | See [File permissions](#file-permissions) |
| Another standard user can't control the daemon, or use Amphi on your processes | CI-VERIFIED | CI-VERIFIED | Checked with two real unprivileged accounts |
| Host inventory and drift (`amphi inventory`, `amphi drift`) | CI-VERIFIED | CI-VERIFIED | This host, on demand. Services on Windows only |
| macOS | Not supported | | Monitoring may work; containment refuses |

¹ CI-VERIFIED on `92612d2`. `amphi start` was changed after that run, so it needs a new one. No test
looks for a window on the screen.

² On Windows the tests that put a symbolic link at a configured path were skipped, because creating
one needs a privilege. The tests with a junction and with unsafe access lists passed.

[The feature inventory](docs/PROJECT_FEATURE_INVENTORY.md) traces each feature to its source, tests and
evidence.

### Platform support

| Platform | Evidence for this version | Missing |
|---|---|---|
| Linux | GitHub Actions on Ubuntu 26.04 and a container, Python 3.10 to 3.14 | A real server |
| Windows Server 2025 | GitHub Actions, Python 3.10 to 3.14 | A real server |
| Windows 11 | None complete. An earlier version passed the two-user check on one PC on 22 Dec 2026 | A full test run, and the terminal window that `amphi start` opens fixed |
| macOS | None | Not supported |

The numbers are under [Testing](#testing).

### Vision areas

The long-term vision is in [docs/vision.md](docs/vision.md). This is how much of each area exists.

| Area | In this version | The rest of the area |
|---|---|---|
| Advanced System Monitoring | CI-VERIFIED: CPU, memory and open files per process, and an on-demand inventory | PLANNED: storage, temperature, service health, history, native collectors (eBPF, ETW) |
| Threat Detection | None. A threshold event says that a process uses many resources, not that it is a threat | PLANNED: rules, behavioral baselines, correlation |
| Controlled Response | CI-VERIFIED: manual, audited suspend, resume and kill | PLANNED: policies, approvals, rollback. Nothing is automatic |
| Forensics | CI-VERIFIED: local JSONL events and audit records, not tamper-evident | PLANNED: evidence store, timelines, export, replay |
| Database Guardian | None | PLANNED |
| Device Security | None | PLANNED |
| Platform Observability | None | PLANNED: OpenTelemetry ingestion |
| DriftGuard | None. `amphi drift` only compares one host with a saved inventory; it is not DriftGuard | PLANNED: statistical baselines, machine learning, cause analysis |
| Built Environment | None | PLANNED: read-only sensor data. Amphi will not judge structural safety |
| Infrastructure Intelligence | None | PLANNED: not described in the vision document yet |

## Install

Requires Python 3.10 or newer on Linux or Windows. Name the branch: the default branch does not
contain the working code yet.

```bash
git clone --branch recovery/restore-main https://github.com/kauand3v/amphi.git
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

### When a start fails

`amphi start` waits up to 15 seconds for the daemon to report its PID. If the daemon exits, does not
report in time, or anything else goes wrong while the command waits, the command:

1. ends the process that it started, and every process which that one started. It waits up to
   10 seconds until they are gone;
2. removes what they left in the state folder: `daemon.json` and its unfinished copies. The operating
   system releases the lock;
3. prints the reason and exits with `2`. You can start again at once.

Ctrl+C during the start cleans up in the same way, and so do SIGTERM and SIGHUP on Linux and Ctrl+Break
on Windows. The exit code is then 128 plus the number of the signal, so 130 for Ctrl+C. A signal that
is ignored, as under `nohup`, stays ignored.

Only processes of this start are ended. The command knows them because it created them, never by a name
or by a PID in a file. A daemon that was already running, or that another `amphi start` launched at the
same moment, is not touched, and neither is a process that got the PID of an old daemon.

If a process can't be ended, the error says so and names its PID. Look at that process before you start
again. What is not covered: if `amphi start` itself is killed with `kill -9` or Task Manager, or its
window is closed on Windows, nobody is left to clean up. The daemon may then still come up.
`amphi status` shows it, and `amphi stop` ends it.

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

## Architecture

Amphi is a command and one background process, both in Python. There is no server, no network
listener and no way to control it from another machine.

| Part | What it does |
|---|---|
| `cli/` | The `amphi` command. It starts and stops the daemon, and does containment, inventory and drift itself |
| `daemon/run.py` | The detached daemon. It scans the processes at every interval and writes events. It never acts on a process |
| `daemon/platform/` | What differs between Linux and Windows when a process is suspended, resumed or killed, and when the daemon is launched |
| `daemon/secure_fs.py` | Creates private files and folders, and refuses unsafe ones |
| State folder | One lock, the PID and creation time of the daemon, and the stop request. The command and the daemon communicate only through it |

Ten diagrams, from the start of the daemon to errors and recovery, are in
[docs/PROJECT_ARCHITECTURE.md](docs/PROJECT_ARCHITECTURE.md). Every module is in the
[codebase map](docs/PROJECT_CODEBASE_MAP.md).

## Security model

The operator who runs `amphi` is trusted and is limited by the permissions of the operating system.
Amphi refuses when it is unsure: about who a process is, who owns it, the configuration or the audit
log.

**Between users of one machine.** Another standard user can't stop your daemon, read its state or
logs, or use Amphi on your processes:

* On Windows, Amphi acts only on processes whose owner is the same user as the caller, also for
  administrators. The daemon runs with an access list that names only its user, SYSTEM and
  Administrators. Without it, Windows can let another user of the same logon session end the daemon.
* On Linux, the kernel already refuses to signal another user's process, and the state and log files
  are private. Root can act on any user's process that is not protected.

GitHub Actions checks this on both systems with two temporary users. On `92612d2` all 71 checks passed
on Windows and all 31 on Linux. On `596d4cc`, before the fix, 7 of the Windows checks failed.

**What it does not protect against.** An administrator, root or SYSTEM, and any other program that
runs as the same user. Amphi is not a defence against someone who already controls the machine.

The trust model, the boundaries and the known risks are in [docs/security.md](docs/security.md).

### File permissions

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

### Containment safety model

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

## Known limitations

### Open faults

None of these is fixed.

1. **`amphi start` opens a visible terminal window on Windows.** It happens when Amphi is installed in
   a virtual environment, as described under [Install](#install). The window hosts the daemon, and
   stays open after the daemon ends. It was found on a Windows 11 PC.
2. **`amphi stop` can give up too early on a Windows PC with many processes.** One scan can take
   longer than the interval there. The command then fails after 15 seconds, although the daemon stops
   later.
3. **`amphi start` rarely fails on Windows with exit code `0xc000013a`.** Nothing is left behind, and
   starting again works.

### Unfinished work

* **The Amphi Product Experience is IN PROGRESS.** Its final tests are incomplete. The build and its
  only backup are on the owner's computer, not in this repository, so nothing here describes or
  proves it.
* **The final recovery report is incomplete** and not in this repository. The dated reports in `reports/`
  are, but all except [CI_RESULTS.md](reports/CI_RESULTS.md) were written before the GitHub Actions run,
  so where they call Windows or CI unproven, they are out of date.

### Limits of this version

* Suspension is not isolation: children keep running, sockets stay open, and the same user can resume
  the process.
* There is no authorization beyond the permissions of the operating system and the Windows same-user
  rule. There are no roles, approvals or policies.
* Logs are local. They are not tamper-evident and are not sent anywhere, and nobody is notified.
* Monitoring polls. A process that lives shorter than the interval is not seen.
* There is no systemd unit or Windows service. Nothing starts the daemon at boot or restarts it.
* A start that needs more than 15 seconds fails, and its daemon is ended. The limit can't be configured.
* There is no release, no license and no security contact yet.

The full list, with the reasons, is in [docs/security.md](docs/security.md#remaining-risks).

## Development

Install with `[dev]` as shown under [Install](#install).

### Testing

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

| Where | Version | Result |
|---|---|---|
| [GitHub Actions](https://github.com/kauand3v/amphi/actions/runs/51477347609), Ubuntu 26.04, Python 3.10 to 3.14 | `92612d2`, 24 Dec 2026 | 222 passed, 21 skipped on each |
| The same run, Windows Server 2025, Python 3.10 to 3.14 | `92612d2`, 24 Dec 2026 | 238 passed, 26 skipped on each |
| The same run, two real users, Python 3.12 | `92612d2`, 24 Dec 2026 | Linux: 31 of 31 checks passed. Windows: 71 of 71 |
| The same run, lint, types, and a built wheel on both systems | `92612d2`, 24 Dec 2026 | Passed |
| Linux container, Python 3.10 to 3.14, as root; 3.11 to 3.13 also as a normal user | The same code, 24 Dec 2026 | 222 passed, 21 skipped on each |
| Linux container, Python 3.10 to 3.14, as root | With the change to `amphi start`, 25 Dec 2026 | 257 passed, 24 skipped on each |
| Linux container, Python 3.12, as a normal user | The same code, 25 Dec 2026 | 256 passed, 25 skipped |
| Linux container, two real users, Python 3.12 | The same code, 25 Dec 2026 | 31 of 31 checks passed |
| Windows, all tests | With the change to `amphi start` | **Not proven**: not run yet |
| Windows 11 PC, all tests | `92612d2` | **Not proven**: no complete run yet |
| Windows 11 PC, two real users, Python 3.12 | `596d4cc` with the fix, 22 Dec 2026 | 71 of 71 checks passed |
| GitHub Actions, Windows, two real users | `596d4cc`, 22 Dec 2026 | **Failed**: 7 checks. Fixed since |

46 of the tests are about the documentation check, not about Amphi. Most skipped tests belong to the
other operating system. What was skipped on each system and why is in
[reports/CI_RESULTS.md](reports/CI_RESULTS.md), and the container runs are in
[reports/TEST_RESULTS.md](reports/TEST_RESULTS.md).

Run `python scripts/check_docs.py` by hand after a change. Nothing runs it before a commit. The pytest
suite runs it too, and with it GitHub Actions.

### Contributing

Correctness, safety, portability and tests are the most useful areas;
[docs/vision.md](docs/vision.md#contributing) has a longer list. Before a large change, open an issue to
discuss it. A change should:

* pass the checks above, on Linux and on Windows;
* update the documents it affects, and call nothing implemented or tested that is not;
* keep the decisions in [CLAUDE.md](CLAUDE.md), such as that the daemon never acts on a process.

There is no [license](#license) yet, so the terms for outside contributions are not settled. There is
no private address for security reports either: do not put sensitive details in a public issue.

## Roadmap

[ROADMAP.md](ROADMAP.md) has the full state of the work.

* **Completed:** the recovered core (monitoring, manual containment with its audit log, private files,
  inventory and drift), the protection between users on Windows, and a GitHub Actions run in which
  every job passed.
* **IN PROGRESS:** the terminal window that `amphi start` opens on Windows, the first Windows run of the
  change to `amphi start`, a faster scan on Windows, a full test run
  on Windows 11, the Amphi Product Experience, the final recovery report, and replacing the old tree
  on `main`.
* **PLANNED:** service installers, a versioned event format, detection rules and policies, tamper-evident
  evidence, response with approvals, agent identity, a control plane and console, integrations, and
  native collectors. A console with demonstration data exists on a
  branch that is not published here.
* **PLANNED, and still a research question:** DriftGuard's machine learning, Ghost, Cerberus-Core,
  MorphBPF, AmphiLang and Swarm Intelligence.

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
