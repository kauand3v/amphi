# Feature inventory

Every feature, traced from source to evidence. `scripts/check_docs.py` checks that the files,
symbols and tests named here exist, and that no module or command is left out. It cannot check
that a sentence is true: that is reviewed with `/project-maintenance`.

## Status words

The README uses the same words, except that it writes CI-VERIFIED in place of TESTED.

| Status | Meaning |
|---|---|
| IMPLEMENTED | The code exists. |
| TESTED | It also passed a documented test on that platform with this source. A container or a CI runner counts. |
| CI-VERIFIED | Its tests also passed in the relevant GitHub Actions run on that platform. It does not show that a feature is ready for production. |
| IN PROGRESS | Partly implemented, or waiting for validation. |
| PLANNED | There is no code. |

`scripts/check_docs.py` does not know CI-VERIFIED yet, so it has a row of its own, *CI*, next to *Status*.
All of them come from one run: [51477347609](https://github.com/kauand3v/amphi/actions/runs/51477347609),
commit `92612d2`, on Ubuntu 26.04 and Windows Server 2025.

*Last verified* is the day the tests last ran against the source as it is now. The runs are listed
in the README under [Testing](../README.md#testing). What was skipped and why is in
[CI_RESULTS.md](../reports/CI_RESULTS.md) and, for the containers, in
[TEST_RESULTS.md](../reports/TEST_RESULTS.md).

## Built

### F-01 Background daemon

| Field | Value |
|---|---|
| Status | TESTED (Linux), IMPLEMENTED (Windows) |
| CI | On `92612d2`. The change to `amphi start` of 2026-12-25 needs a new run |
| Source | `cli/{main,start}.py`, `daemon/{run,state}.py`, `daemon/platform/launch.py` |
| Interface | `amphi start`, `amphi stop`, `amphi status`, `python -m daemon.run --config PATH` |
| Configuration | `daemon.state_dir` |
| Tests | `tests/test_lifecycle.py::test_start_duplicate_status_stop_restart`, `tests/test_runtime_robustness.py::test_concurrent_start_attempts_produce_one_daemon`, `tests/test_runtime_robustness.py::test_hard_killed_daemon_does_not_block_restart`, `tests/test_state.py::test_lock_is_exclusive_and_released`, `tests/test_security_regressions.py::test_daemon_does_not_import_code_from_the_current_directory`, `tests/test_operator_safety.py::test_silent_startup_failure_reports_the_exit_code`, `tests/test_start_failure.py::test_timeout_ends_a_daemon_that_is_only_slow`, `tests/test_start_failure.py::test_failed_start_does_not_stop_another_starts_daemon`, `tests/test_launch.py::test_terminate_ends_the_whole_family_and_nothing_else` |
| Documentation | [README](../README.md#use), [when a start fails](../README.md#when-a-start-fails), [daemon lifecycle](PROJECT_ARCHITECTURE.md#4-daemon-lifecycle), [security notes](security.md#ending-a-failed-start) |
| Demonstration | [Recording](../assets/terminal-demos/lifecycle.svg) |
| Validation | Linux: a container, 2026-12-25; GitHub Actions for the version before the change to `amphi start`; never a real server. Windows: GitHub Actions for the version before that change, and an earlier one on one Windows 11 PC, 2026-12-22. |
| Limitations | No systemd unit or Windows service, and nothing restarts it. One open fault: on Windows, from a virtual environment, `amphi start` opens a visible terminal window. A start that is itself killed cannot clean up. On Windows a start rarely fails with exit code 0xc000013a; starting again works. On a Windows PC with many processes `amphi stop` can give up after 15 seconds although the daemon stops later. |
| Last verified | 2026-12-25 |

### F-02 Resource monitoring

| Field | Value |
|---|---|
| Status | TESTED (Linux), TESTED (Windows) |
| CI | CI-VERIFIED (Linux, Windows) |
| Source | `daemon/watchdog/monitor.py` |
| Interface | `resource_threshold_exceeded` events in the event log |
| Configuration | `monitor.*` |
| Tests | `tests/test_monitor.py::test_cpu_threshold`, `tests/test_monitor.py::test_memory_threshold`, `tests/test_monitor.py::test_cooldown_suppresses_repeats_then_allows`, `tests/test_monitor.py::test_exclude_and_monitored_filters`, `tests/test_monitor.py::test_sample_of_a_reused_pid_is_not_reported`, `tests/test_monitor.py::test_real_host_scan_does_not_raise` |
| Documentation | [README](../README.md#configuration), [monitoring pipeline](PROJECT_ARCHITECTURE.md#5-monitoring-pipeline) |
| Demonstration | None |
| Validation | Linux: GitHub Actions and containers, never a real server. Windows: GitHub Actions, and an earlier version on one Windows 11 PC, 2026-12-22. |
| Limitations | Polling: a process that lives shorter than the interval is not seen. A threshold is a resource signal, not a malware verdict. Nobody is notified; events only go to the log. One scan of 409 processes took 3.5 to 5.5 seconds on a Windows PC (2026-12-24, code of `596d4cc`), longer than the default interval of 2. |
| Last verified | 2026-12-24 |

### F-03 Configuration file

| Field | Value |
|---|---|
| Status | TESTED (Linux), TESTED (Windows) |
| CI | CI-VERIFIED (Linux, Windows) |
| Source | `daemon/config.py`, `cli/main.py::resolve_config` |
| Interface | `--config`, `-c`, `amphi.yaml` |
| Configuration | `config/amphi.yaml` |
| Tests | `tests/test_config.py::test_bundled_default_config_is_valid`, `tests/test_config.py::test_unknown_keys_are_rejected`, `tests/test_config.py::test_empty_config_is_rejected_not_defaulted`, `tests/test_operator_safety.py::test_elevated_run_refuses_a_config_from_the_current_directory` |
| Documentation | [README](../README.md#configuration), [configuration lifecycle](PROJECT_ARCHITECTURE.md#9-configuration-lifecycle), [every key](PROJECT_CODEBASE_MAP.md#configuration) |
| Demonstration | None |
| Validation | Linux: GitHub Actions and containers, never a real server. Windows: GitHub Actions. The refusal as administrator was never tried with a real elevated administrator. |
| Limitations | Read once at start; a change needs `amphi stop` and `amphi start`. No command validates a file without using it. A key written twice is not reported; the last value wins. |
| Last verified | 2026-12-24 |

### F-04 Structured event log

| Field | Value |
|---|---|
| Status | TESTED (Linux), TESTED (Windows) |
| CI | CI-VERIFIED (Linux, Windows) |
| Source | `daemon/logging_utils.py` |
| Interface | JSON lines, schema `amphi.event.v0` |
| Configuration | `logging.file`, `logging.level`, `logging.max_bytes`, `logging.backup_count` |
| Tests | `tests/test_logging.py::test_jsonl_envelope_and_streams`, `tests/test_logging.py::test_rotation`, `tests/test_logging.py::test_level_filtering` |
| Documentation | [README](../README.md#logs-and-evidence), [audit logging](PROJECT_ARCHITECTURE.md#8-audit-logging) |
| Demonstration | None |
| Validation | Linux: GitHub Actions and containers, never a real server. Windows: GitHub Actions, and an earlier version on one Windows 11 PC, 2026-12-22. |
| Limitations | Local only, not signed, not forwarded. Rotation deletes the oldest records. |
| Last verified | 2026-12-24 |

### F-05 Manual process containment

| Field | Value |
|---|---|
| Status | TESTED (Linux), TESTED (Windows) |
| CI | CI-VERIFIED (Linux, Windows) |
| Source | `cli/isolate.py`, `daemon/platform/{__init__,base,linux,windows}.py` |
| Interface | `amphi isolate PID` with `--action`, `--reason`, `--yes`, `--dry-run` |
| Configuration | `containment.protected_names`, `containment.protected_executables` |
| Tests | `tests/test_containment.py::test_suspend_and_resume_child`, `tests/test_containment.py::test_kill_child`, `tests/test_containment.py::test_pid_reuse_simulation_refuses_action`, `tests/test_containment.py::test_daemon_self_protection`, `tests/test_containment.py::test_cli_process_and_ancestors_are_protected`, `tests/test_cli.py::test_kill_requires_confirmation` |
| Documentation | [README](../README.md#containment-safety-model), [process containment](PROJECT_ARCHITECTURE.md#7-process-containment), [security notes](security.md) |
| Demonstration | [Recording](../assets/terminal-demos/containment.svg) |
| Validation | Linux: GitHub Actions and containers, never a real server. Windows: GitHub Actions, and an earlier version on one Windows 11 PC, 2026-12-22. |
| Limitations | Suspension is not isolation: children keep running and sockets stay open. One process at a time. On Linux root can act on any user's unprotected process. Linux without pidfd keeps a small race. |
| Last verified | 2026-12-24 |

### F-06 Containment audit log

| Field | Value |
|---|---|
| Status | TESTED (Linux), TESTED (Windows) |
| CI | CI-VERIFIED (Linux, Windows) |
| Source | `cli/isolate.py::isolate_process`, `daemon/logging_utils.py::StrictRotatingFileHandler` |
| Interface | JSON lines, `containment_*` events that share an `action_id` |
| Configuration | `logging.audit_file` |
| Tests | `tests/test_containment.py::test_audit_records_contain_required_fields`, `tests/test_containment.py::test_refusal_is_audited`, `tests/test_containment.py::test_no_action_without_audit_log`, `tests/test_operator_safety.py::test_applied_action_is_not_reported_as_undone_when_its_audit_record_fails` |
| Documentation | [README](../README.md#logs-and-evidence), [audit logging](PROJECT_ARCHITECTURE.md#8-audit-logging) |
| Demonstration | [Recording](../assets/terminal-demos/containment.svg) |
| Validation | Linux: GitHub Actions and containers, never a real server. Windows: GitHub Actions, and an earlier version on one Windows 11 PC, 2026-12-22. |
| Limitations | The user who runs Amphi can edit or delete it. Under `sudo` it names root, not the person. |
| Last verified | 2026-12-24 |

### F-07 Private state and log files

| Field | Value |
|---|---|
| Status | TESTED (Linux), TESTED (Windows) |
| CI | CI-VERIFIED (Linux, Windows). On Windows the tests with a symbolic link were skipped; those with junctions and access lists passed. |
| Source | `daemon/secure_fs.py` |
| Interface | Applies to every state, lock, event-log and audit-log file |
| Configuration | None |
| Tests | `tests/test_permissions.py::test_real_daemon_state_and_log_modes`, `tests/test_permissions.py::test_symlink_at_state_file_is_refused`, `tests/test_security_regressions.py::test_start_refuses_a_link_at_the_configured_log_file`, `tests/test_permissions.py::test_group_or_world_writable_dir_is_refused`, `tests/test_permissions.py::test_existing_dir_granting_others_is_refused_and_unchanged`, `scripts/cross_user_check.sh` |
| Documentation | [README](../README.md#file-permissions), [security notes](security.md) |
| Demonstration | None |
| Validation | Two real users on Linux and on Windows, in GitHub Actions. Windows also on one Windows 11 PC, 2026-12-22, with an earlier version. |
| Limitations | Administrators, `SYSTEM` and root keep access. An existing unsafe folder is refused, not repaired. A link above a configured folder is followed. |
| Last verified | 2026-12-24 |

### F-08 Windows per-user boundary

| Field | Value |
|---|---|
| Status | TESTED (Windows) |
| CI | CI-VERIFIED (Windows) |
| Source | `daemon/platform/{win_security,windows}.py` |
| Interface | `amphi isolate` refuses another user's process; other standard users cannot open the daemon |
| Configuration | None |
| Tests | `tests/test_windows_process_boundary.py::test_other_users_process_is_denied_and_audited`, `tests/test_windows_process_boundary.py::test_daemon_and_launcher_dacl_grant_only_user_system_administrators`, `scripts/windows_cross_user_check.ps1` |
| Documentation | [Security notes](security.md#windows-per-user-boundary) |
| Demonstration | None |
| Validation | GitHub Actions with two real standard users: 71 of 71 checks. The same on one Windows 11 PC, 2026-12-22, with an earlier version. The job had failed on `596d4cc`, before this feature. |
| Limitations | Windows only. It separates standard users: administrators and `SYSTEM` are not kept out, and only the daemon gets the private access list. |
| Last verified | 2026-12-24 |

### F-09 Host inventory

| Field | Value |
|---|---|
| Status | TESTED (Linux), TESTED (Windows) |
| CI | CI-VERIFIED (Linux, Windows) |
| Source | `cli/inventory.py::inventory`, `daemon/inventory.py::collect` |
| Interface | `amphi inventory` with `--file`, `--output`, `--hash`, `--no-hash`, `--json` |
| Configuration | None |
| Tests | `tests/test_inventory.py::test_real_collection_finds_a_known_process_and_no_command_lines`, `tests/test_inventory.py::test_linux_never_records_the_path_a_process_claims`, `tests/test_inventory.py::test_cli_text_output_neutralizes_terminal_escapes` |
| Documentation | [README](../README.md#inventory-and-drift) |
| Demonstration | [Recording](../assets/terminal-demos/drift.svg) |
| Validation | Linux: GitHub Actions and containers, never a real server. Windows: GitHub Actions, and an earlier version on one Windows 11 PC. |
| Limitations | Services on Windows only. An unprivileged user sees fewer programs. Scripts run by one interpreter look like one program. |
| Last verified | 2026-12-24 |

### F-10 Drift from an approved inventory

| Field | Value |
|---|---|
| Status | TESTED (Linux), TESTED (Windows) |
| CI | CI-VERIFIED (Linux, Windows) |
| Source | `cli/inventory.py::drift`, `daemon/inventory.py::compare` |
| Interface | `amphi drift APPROVED` with `--json`; exit code 3 when the host differs |
| Configuration | None |
| Tests | `tests/test_inventory.py::test_new_changed_and_stopped_programs`, `tests/test_inventory.py::test_service_configuration_changes`, `tests/test_inventory.py::test_files_changed_missing_and_unreadable`, `tests/test_inventory.py::test_cli_round_trip_detects_a_configuration_change`, `tests/test_inventory.py::test_damaged_approved_inventory_is_refused` |
| Documentation | [README](../README.md#inventory-and-drift) |
| Demonstration | [Recording](../assets/terminal-demos/drift.svg) |
| Validation | Linux: GitHub Actions and containers, never a real server. Windows: GitHub Actions, and an earlier version on one Windows 11 PC. |
| Limitations | Runs when asked, not continuously. The approved file is not signed. Programs that come and go on a desktop appear as differences. |
| Last verified | 2026-12-24 |

### F-11 Documentation drift check

| Field | Value |
|---|---|
| Status | TESTED (Linux), TESTED (Windows) |
| CI | CI-VERIFIED (Linux, Windows) |
| Source | `scripts/check_docs.py` |
| Interface | `python scripts/check_docs.py` with `--write`, `--base`, `--hook` |
| Configuration | `docs/DOCUMENTATION_STATUS.md` |
| Tests | `tests/test_check_docs.py::test_the_project_has_no_documentation_drift` |
| Documentation | [Documentation status](DOCUMENTATION_STATUS.md), [maintenance skill](../.claude/skills/project-maintenance/SKILL.md) |
| Demonstration | None |
| Validation | Runs as part of the test suite, in containers and in GitHub Actions on both systems. `--hook` was tried with recorded input only. |
| Limitations | Finds what a program can decide: names, links, commands, keys, versions. It does not judge whether a description is right. Nothing runs it before a commit. |
| Last verified | 2026-12-24 |

## Not built

Named in [vision.md](vision.md) or [architecture.md](architecture.md) and absent from the code.
The full list, in order, is in [ROADMAP.md](../ROADMAP.md).

The Amphi Product Experience is IN PROGRESS and is not in this table: its build is not in this repository,
and its final tests are incomplete.

| Capability | Status |
|---|---|
| systemd and Windows service installers, `amphi.*` package names | PLANNED |
| Versioned telemetry contract, host and agent identity | PLANNED |
| Detection rules and policy profiles | PLANNED |
| Tamper-evident evidence store and SIEM forwarding | PLANNED |
| Policy-gated or automatic response, cgroup freeze | PLANNED |
| Agent enrolment, remote control plane, web console | PLANNED |
| OTLP, database and sensor integrations | PLANNED |
| eBPF and ETW collectors | PLANNED |
| Database Guardian, device security, built-environment data | PLANNED |
| DriftGuard: statistical baselines | PLANNED |
| DriftGuard: machine learning and cause analysis. Ghost, Swarm Intelligence, MorphBPF, Cerberus-Core, AmphiLang | PLANNED, still a research question |
