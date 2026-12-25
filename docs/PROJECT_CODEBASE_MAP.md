# Codebase map

What is in the repository, read from the repository. Tables between `generated` markers are
written by `python scripts/check_docs.py --write` and must not be edited by hand. The rest is
written by hand and changes when the structure does.

* What each feature is made of: [PROJECT_FEATURE_INVENTORY.md](PROJECT_FEATURE_INVENTORY.md).
* How the parts work together: [PROJECT_ARCHITECTURE.md](PROJECT_ARCHITECTURE.md).

## Folders

| Folder | Holds |
|---|---|
| `cli/` | The `amphi` command: argument handling, daemon control, manual containment, inventory and drift. |
| `daemon/` | Configuration, state, logging and the monitoring loop, plus the inventory code the CLI uses. |
| `daemon/platform/` | Process identity and protection rules, one controller for each operating system, and the launch of the daemon. |
| `daemon/watchdog/` | Process sampling and thresholds. |
| `config/` | The default configuration, used when no other file is found. |
| `tests/` | The pytest suite. Destructive tests only target processes the suite starts. |
| `scripts/` | Tools that are not part of pytest: checks with two real users on Linux and on Windows, the documentation check, and the terminal recorder. |
| `docs/` | Documentation. [DOCUMENTATION_STATUS.md](DOCUMENTATION_STATUS.md) says which documents describe the present. |
| `reports/` | Dated reports. They are records, true on their date. |
| `assets/` | Images and terminal captures used by the documents. |
| `.claude/` | The maintenance skill for Claude Code. |

## Directory tree

Every tracked or new file that Git does not ignore.

<!-- generated:tree -->
```text
.
├── .claude/
│   └── skills/
│       └── project-maintenance/
│           └── SKILL.md
├── .github/
│   └── workflows/
│       └── python-tests.yml
├── assets/
│   ├── terminal-demos/
│   │   ├── containment.svg
│   │   ├── drift.svg
│   │   └── lifecycle.svg
│   └── logo.png
├── cli/
│   ├── __init__.py
│   ├── inventory.py
│   ├── isolate.py
│   ├── main.py
│   └── start.py
├── config/
│   └── amphi.yaml
├── daemon/
│   ├── platform/
│   │   ├── __init__.py
│   │   ├── base.py
│   │   ├── launch.py
│   │   ├── linux.py
│   │   ├── win_security.py
│   │   └── windows.py
│   ├── watchdog/
│   │   ├── __init__.py
│   │   └── monitor.py
│   ├── __init__.py
│   ├── config.py
│   ├── inventory.py
│   ├── logging_utils.py
│   ├── run.py
│   ├── secure_fs.py
│   └── state.py
├── docs/
│   ├── architecture.md
│   ├── DOCUMENTATION_STATUS.md
│   ├── licensing.md
│   ├── PROJECT_ARCHITECTURE.md
│   ├── PROJECT_CODEBASE_MAP.md
│   ├── PROJECT_FEATURE_INVENTORY.md
│   ├── recovery-report.md
│   ├── security.md
│   └── vision.md
├── reports/
│   ├── CI_RESULTS.md
│   ├── CI_RESULTS_2026-12-25.md
│   ├── DOCUMENTATION_SYNCHRONIZATION_REPORT.md
│   ├── IMPLEMENTATION_COMPARISON.md
│   ├── RECOVERY_REPORT.md
│   ├── REMAINING_BLOCKERS.md
│   ├── REPOSITORY_FORENSICS.md
│   ├── SECURITY_VALIDATION.md
│   └── TEST_RESULTS.md
├── scripts/
│   ├── check_docs.py
│   ├── cross_user_check.sh
│   ├── record_terminal.py
│   └── windows_cross_user_check.ps1
├── tests/
│   ├── __init__.py
│   ├── conftest.py
│   ├── test_check_docs.py
│   ├── test_cli.py
│   ├── test_config.py
│   ├── test_containment.py
│   ├── test_inventory.py
│   ├── test_launch.py
│   ├── test_lifecycle.py
│   ├── test_logging.py
│   ├── test_monitor.py
│   ├── test_operator_safety.py
│   ├── test_permissions.py
│   ├── test_runtime_robustness.py
│   ├── test_security_regressions.py
│   ├── test_start_failure.py
│   ├── test_state.py
│   └── test_windows_process_boundary.py
├── .gitattributes
├── .gitignore
├── CHANGELOG.md
├── CLAUDE.md
├── pyproject.toml
├── README.md
└── ROADMAP.md
```
<!-- /generated:tree -->

## Modules

<!-- generated:modules -->
| Module | Purpose | Public functions and classes |
| --- | --- | --- |
| `cli/__init__.py` | Amphi command-line interface. | — |
| `cli/inventory.py` | `amphi inventory` and `amphi drift`: read-only commands that change no process. | `inventory`, `drift`, `printable`, `register` |
| `cli/isolate.py` | Manual process suspend, resume, and terminate, with an audit trail. | `IsolationResult`, `is_elevated`, `actor_identity`, `build_policy`, `isolate_process` |
| `cli/main.py` | Amphi CLI: start, stop, status, and manual process containment. | `resolve_config`, `start`, `stop`, `status`, `isolate`, `main` |
| `cli/start.py` | Start and stop the detached monitoring daemon. | `DaemonControlError`, `start_daemon`, `stop_daemon`, `describe_status` |
| `daemon/__init__.py` | Local Amphi daemon package. | — |
| `daemon/config.py` | Load and validate the local Amphi YAML configuration. | `ConfigError`, `MonitorSettings`, `DaemonSettings`, `LoggingSettings`, `ContainmentSettings`, `AmphiConfig`, `load_config`, `normalize_executable` |
| `daemon/inventory.py` | Read-only inventory of this host, and its differences from an approved one. | `InventoryError`, `Difference`, `Comparison`, `collect`, `executable`, `stable_service_names`, `load`, `compare` |
| `daemon/logging_utils.py` | Structured JSONL logging with rotation. | `JsonlFormatter`, `PrivateRotatingFileHandler`, `StrictRotatingFileHandler`, `configure_logging`, `configure_audit_logging`, `shutdown_audit_logging`, `shutdown_logging`, `log_event` |
| `daemon/platform/__init__.py` | Platform adapters for manual process containment. | `Controller`, `get_controller` |
| `daemon/platform/base.py` | Process identity and protection checks used before any containment action. | `ContainmentError`, `ProtectedProcessError`, `AccessDeniedError`, `AuthorizationError`, `same_create_time`, `ProcessIdentity`, `ProtectionPolicy`, `actor_lineage`, `reject_protected_pid`, `assert_actionable`, `snapshot_identity`, `runs_amphi_daemon`, `read_identity`, `require_same_process` |
| `daemon/platform/launch.py` | Launch the daemon so that everything the launch created can be ended again. | `TerminationError`, `LaunchedProcess`, `LaunchedProcess` |
| `daemon/platform/linux.py` | Linux containment through signals bound to a pidfd when the kernel provides one. | `LinuxController` |
| `daemon/platform/win_security.py` | Windows user SIDs read from tokens, and a private DACL for Amphi's own processes. | `process_user_sid`, `effective_user_sid`, `private_process_creation`, `protect_current_process` |
| `daemon/platform/windows.py` | Windows containment through a single process handle that is verified before use. | `filetime_to_epoch`, `authorized_owner_sid`, `WindowsController` |
| `daemon/run.py` | Daemon entry point. | `serve`, `daemon_status`, `main` |
| `daemon/secure_fs.py` | Least-privilege creation of Amphi's state and log files. | `InsecurePathError`, `ensure_private_dir`, `open_private_file`, `private_opener`, `current_user_sid`, `restrict_windows_dir`, `check_windows_acl` |
| `daemon/state.py` | Daemon lock, PID metadata, and cross-platform stop requests. | `DaemonLockError`, `DaemonLock`, `metadata_path`, `stop_path`, `write_metadata`, `read_metadata`, `clear_metadata`, `clear_leftover_metadata`, `same_process`, `running_metadata`, `stale_metadata`, `request_stop`, `stop_requested`, `clear_stop_request` |
| `daemon/watchdog/__init__.py` | Process sampling and threshold detection. | — |
| `daemon/watchdog/monitor.py` | Cross-platform process sampling and resource-threshold events. | `ProcessSnapshot`, `ProcessMonitor` |
<!-- /generated:modules -->

The packages are called `cli` and `daemon`, which are generic top-level names. Renaming them is
planned in [ROADMAP.md](../ROADMAP.md).

## Entry points

| Entry point | Defined in | Starts |
|---|---|---|
| `amphi` | `pyproject.toml`, `[project.scripts]` | `cli/main.py::main` |
| `python -m daemon.run --config PATH` | `daemon/run.py::main` | The daemon in the foreground. `amphi start` runs the same module detached. |
| `python scripts/check_docs.py` | `scripts/check_docs.py::main` | The documentation check. |
| `python scripts/record_terminal.py` | `scripts/record_terminal.py::main` | New recordings for `assets/terminal-demos/`. |

## Commands

<!-- generated:cli -->
| Command | Argument or option | Meaning |
| --- | --- | --- |
| `amphi start` |  | Start the monitoring daemon in the background. |
|  | `--config, -c` | Path to amphi.yaml. |
| `amphi stop` |  | Ask the monitoring daemon to exit. This does not terminate other processes. |
|  | `--config, -c` | Path to amphi.yaml. |
| `amphi status` |  | Show configuration and whether the local daemon is the recorded process. |
|  | `--config, -c` | Path to amphi.yaml. |
| `amphi isolate` |  | Manually suspend, resume, or terminate one process. Every attempt is audited. |
|  | `PID` | Process ID to contain. |
|  | `--action` | suspend, resume, or kill. kill terminates the process and needs confirmation. |
|  | `--reason` | Why this action is taken. Recorded in the audit log. |
|  | `--yes` | Confirm a kill without prompting. |
|  | `--dry-run` | Validate and audit the request without acting. |
|  | `--config, -c` | Path to amphi.yaml. |
| `amphi inventory` |  | Record this host, its running programs, services (Windows) and chosen files. |
|  | `--file, -f` | Also record this file's hash. Repeatable. |
|  | `--output, -o` | Save as JSON. An existing file is never replaced. |
|  | `--hash, --no-hash` | Hash the executable file of every program. |
|  | `--json` | Print JSON instead of text. |
| `amphi drift` |  | Compare this host with an approved inventory. Exit code 3 means it differs. |
|  | `APPROVED` | An inventory saved with --output. |
|  | `--json` | Print JSON instead of text. |
<!-- /generated:cli -->

| Exit code | Meaning | Decided in |
|---|---|---|
| 0 | Success. For `amphi drift`, the host matches. | |
| 1 | Containment refused or failed, unsupported action, or a kill that was not confirmed. | `cli/main.py::isolate` |
| 2 | Wrong usage, configuration error, daemon-control error or inventory error. | `cli/main.py::_fail` |
| 3 | `amphi drift` found differences. | `cli/inventory.py::DRIFT_EXIT_CODE` |

## Configuration

Loaded and validated by `daemon/config.py::load_config`. Unknown sections and keys are errors.
Relative paths start at the configuration file's folder, which is why the shipped
`config/amphi.yaml` sets paths that begin with `../`.

<!-- generated:config -->
| Key | Type | Default when left out |
| --- | --- | --- |
| `monitor.interval_seconds` | `float` | `2.0` |
| `monitor.cpu_percent_threshold` | `float \| None` | `85.0` |
| `monitor.memory_percent_threshold` | `float \| None` | `80.0` |
| `monitor.monitored_processes` | `tuple[str, ...]` | `[]` |
| `monitor.exclude_processes` | `tuple[str, ...]` | `[]` |
| `monitor.alert_cooldown_seconds` | `float` | `30.0` |
| `monitor.collect_open_files_on_alert` | `bool` | `true` |
| `daemon.state_dir` | `Path` | `.amphi` |
| `logging.file` | `Path` | `logs/amphi.jsonl` |
| `logging.level` | `str` | `"INFO"` |
| `logging.max_bytes` | `int` | `10485760` |
| `logging.backup_count` | `int` | `5` |
| `logging.audit_file` | `Path \| None` | `null` |
| `containment.protected_names` | `tuple[str, ...]` | `[]` |
| `containment.protected_executables` | `tuple[str, ...]` | `[]` |
<!-- /generated:config -->

`logging.audit_file` left out means `audit.jsonl` beside `logging.file`.

## Files written at run time

With the default configuration, Git ignores the state and log files. It does not ignore an inventory.

| File | Written by | Holds |
|---|---|---|
| `daemon.json` in `daemon.state_dir` | `daemon/state.py::write_metadata` | PID, creation time, configuration path and start time of the running daemon. |
| `amphi.lock` in `daemon.state_dir` | `daemon/state.py::DaemonLock` | One placeholder byte; the lock on it keeps a second daemon out. |
| `stop.request` in `daemon.state_dir` | `daemon/state.py::request_stop` | The request to exit that the daemon polls for. |
| `daemon.err.log` in `daemon.state_dir` | `cli/start.py::start_daemon` | The daemon's standard output and error. One old copy is kept. |
| `logging.file` | `daemon/logging_utils.py::configure_logging` | Lifecycle, monitoring and error events. |
| `logging.audit_file` | `daemon/logging_utils.py::configure_audit_logging` | One or two records for each containment attempt. |
| The `--output` of `amphi inventory` | `cli/inventory.py::inventory` | An inventory. An existing file is never replaced. |

## Dependencies

<!-- generated:dependencies -->
| Package | Version | Needed for |
| --- | --- | --- |
| `Python` | `>=3.10` | runtime |
| `psutil` | `>=5.9` | runtime |
| `PyYAML` | `>=6.0` | runtime |
| `typer` | `>=0.12` | runtime |
| `pytest` | `>=8.0` | `dev` extra |
| `ruff` | `>=0.6` | `dev` extra |
| `mypy` | `>=1.10` | `dev` extra |
| `types-PyYAML` | `any` | `dev` extra |
| `types-psutil` | `any` | `dev` extra |
<!-- /generated:dependencies -->

`pyproject.toml` is the only place where dependencies are declared. There is no lock file, no
requirements file and no container image. The version number is only in `daemon/__init__.py`, and
packaging reads it from there.

## Tests

<!-- generated:tests -->
| File | Covers |
| --- | --- |
| `tests/conftest.py` | Shared fixtures. Destructive tests only ever target processes spawned here. |
| `tests/test_check_docs.py` | The documentation check: this repository passes it, and it notices drift that is put in. |
| `tests/test_cli.py` | The amphi command: help, configuration lookup, exit codes and kill confirmation. |
| `tests/test_config.py` | Which configuration files are accepted, and what is refused. |
| `tests/test_containment.py` | Process identity, protection and containment. |
| `tests/test_inventory.py` | Host inventory and drift against an approved inventory. Everything here is read-only. |
| `tests/test_launch.py` | A launch is one unit: the launched process and what it creates end together, or not at all. |
| `tests/test_lifecycle.py` | End-to-end daemon lifecycle with a real detached daemon process. |
| `tests/test_logging.py` | The JSONL envelope, rotation, and the separate strict audit log. |
| `tests/test_monitor.py` | Threshold detection with fake processes. No host process is touched. |
| `tests/test_operator_safety.py` | Failure messages and configuration lookup that an operator, or an administrator, relies on. |
| `tests/test_permissions.py` | Least-privilege permissions for state, lock and log files. |
| `tests/test_runtime_robustness.py` | Lifecycle and containment robustness with real processes. |
| `tests/test_security_regressions.py` | Attacks and accidents that once got past Amphi's own checks, run end to end. |
| `tests/test_start_failure.py` | `amphi start` that fails must leave no process behind, and must harm no other one. |
| `tests/test_state.py` | Lock and PID-metadata behaviour, without starting a daemon. |
| `tests/test_windows_process_boundary.py` | Windows per-user boundary: SID authorization and the daemon's process DACL. |
<!-- /generated:tests -->

Two checks need temporary operating-system users, so they are scripts and not part of pytest:

| Script | Needs | CI job |
|---|---|---|
| `scripts/cross_user_check.sh` | root on Linux | `cross-user-linux` |
| `scripts/windows_cross_user_check.ps1` | an elevated administrator on Windows | `cross-user-windows` |

## Continuous integration

| Workflow | Jobs |
|---|---|
| `.github/workflows/python-tests.yml` | `lint` (ruff, mypy for Linux and Windows), `test` (pytest and a CLI smoke test on Ubuntu and Windows with each supported Python), `package` (builds a wheel and runs it without the checkout), `cross-user-linux`, `cross-user-windows` |

The documentation check has no job of its own. The pytest suite in `test` includes it.

## Branches

Checked on 2026-12-25 against `origin`:

* `windows-validation/start-lifecycle` has the newest code, which this page describes. It is
  `recovery/restore-main` and the change to `amphi start`, and is not merged yet.
* `recovery/restore-main` (`9869932`) has the recovered code, as tested on `92612d2`.
* `windows-validation/runtime` (`596d4cc`) has the version before the recovery.
* `main` (`41a0a61`) still has the original placeholder tree: 124 files, of which 99 are empty and
  21 hold one byte. None of it is described here.
