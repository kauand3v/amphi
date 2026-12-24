# Test results

Date: 23 Dec 2026, updated 24 Dec. The published version, with the documentation check, is in the next section;
the rest is about the recovery alone. A clean checkout of 596d4cc plus the recovery patch was tested, each run in a fresh copy
and a fresh environment. Linux: cloud container, kernel 6.18, x86_64, psutil 7.2.2, pytest 9.2.0.

## Published version, 24 Dec

The code of Amphi is the same as in the runs of 23 Dec. Added are the documentation check and its 46 tests.

| Check, in a Linux container | Passed | Failed | Skipped |
|---|---:|---:|---:|
| pytest as root, on each of Python 3.10, 3.11, 3.12, 3.13 and 3.14 | 222 | 0 | 21 |
| pytest as a normal user, on each of Python 3.11, 3.12 and 3.13 | 222 | 0 | 21 |
| `scripts/cross_user_check.sh`, two real users, Python 3.12 | 31 | 0 | 0 |

Ruff, mypy for Linux and for Windows, and `python scripts/check_docs.py` are clean. The check was also tried on a
prepared error: it reported a command that does not exist, and passed again once the file was restored.

Without the documentation check 176 tests pass, as below. An earlier build of the same day had 221, because one
test was added when the check wrongly reported a missing `pip`.

**Not proven:** Windows and GitHub Actions. The 21 skipped tests are listed under
[Every skipped test](#every-skipped-test).

## Summary

| | Result |
|---|---|
| **Passed** | Linux: 176 tests on each of Python 3.10, 3.11, 3.12, 3.13, 3.14 as root, and on 3.11, 3.12, 3.13 as a normal user. 31 of 31 two-user checks. Lint, format and types. Install commands and built package |
| **Failed** | None in the final run. Two tests failed in earlier runs, see below |
| **Skipped** | 21 per run, listed below |
| **Not executed** | GitHub Actions with this version. Windows: no complete result for this version |
| **Environment blocked** | On 23 Dec: GitHub Actions needed a push, and the PC was offline |

## Recovered copy on Linux

| Python | User | Passed | Failed | Skipped |
|---|---|---:|---:|---:|
| 3.10.20 | root | 176 | 0 | 21 |
| 3.11.18 | root | 176 | 0 | 21 |
| 3.12.3 | root | 176 | 0 | 21 |
| 3.13.18 | root | 176 | 0 | 21 |
| 3.14.6 | root | 176 | 0 | 21 |
| 3.11.18 | uid 65534, no privileges | 176 | 0 | 21 |
| 3.12.3 | uid 65534, no privileges | 176 | 0 | 21 |
| 3.13.18 | uid 65534, no privileges | 176 | 0 | 21 |
| 3.15.0b4 (beta, for information only) | root | 176 | 0 | 21 |

| Other check | Result |
|---|---|
| `scripts/cross_user_check.sh`, two real users, Python 3.12.3 | 31 passed, 0 failed |
| `ruff check`, `ruff format --check` | Clean, 40 files |
| `mypy` for Linux and for Windows | Clean, 19 files each. This checks types of the Windows code; it does not run it |
| README commands from a clean copy, Python 3.12 and 3.13: venv, install, `start`, second `start`, `status`, `isolate` (4 forms), `inventory`, `drift`, `stop` | All behaved as documented. Exit codes 0, 1, 2 and 3 seen |
| Wheel built, installed elsewhere, daemon run with `--config` | Works. Without a configuration it stops with a clear error |
| The CI job `package`, run by hand on Linux | Works |
| Recovery plus welcome screen patch, Python 3.12 | 231 passed, 21 skipped (before the last two test changes) |

## Skipped on Linux

| Skipped | Reason | Did it run elsewhere? |
|---:|---|---|
| 13 | Windows file permissions (`test_permissions.py`) | GitHub, Windows, at 596d4cc |
| 5 | Windows access rights (`test_runtime_robustness.py`) | GitHub, Windows, at 596d4cc |
| 1 | The whole file `test_windows_process_boundary.py` | Reported on one PC, 22 Dec |
| 2 | Depend on the user: two need a normal user; as a normal user, one needs root and one a special privilege | Yes. Each ran in the runs of the other user |

### Every skipped test

Skipped is not passed. All of them are limits of the environment; none waits for a missing feature.
`P` is `tests/test_permissions.py`, `R` is `tests/test_runtime_robustness.py`.

| Test | Counted as | Reason | Kind |
|---|---:|---|---|
| `tests/test_windows_process_boundary.py`, the whole file | 1 | Windows-only API | Needs Windows |
| P `test_new_dir_gets_private_dacl` | 1 | Windows file permissions (DACL) | Needs Windows |
| P `test_real_daemon_files_inherit_private_dacl` | 1 | Windows file permissions | Needs Windows |
| P `test_existing_dir_acl_is_not_changed` | 1 | Windows file permissions | Needs Windows |
| P `test_junction_state_dir_is_refused` | 1 | Windows file permissions | Needs Windows |
| P `test_existing_dir_granting_others_is_refused_and_unchanged` | 3 | Windows file permissions | Needs Windows |
| P `test_daemon_refuses_broad_existing_state_dir` | 1 | Windows file permissions | Needs Windows |
| P `test_existing_dir_with_null_dacl_is_refused` | 1 | Windows file permissions | Needs Windows |
| P `test_acl_helpers_ignore_an_inherited_powershell_7_module_path` | 1 | Windows file permissions | Needs Windows |
| P `test_windows_powershell_helper_reports_errors` | 1 | Windows file permissions | Needs Windows |
| P `test_inherit_only_creator_owner_is_accepted` | 1 | Windows file permissions | Needs Windows |
| P `test_existing_file_granting_others_is_refused` | 1 | Windows file permissions | Needs Windows |
| R `test_restricted_principal_holds_no_principal_trusted_by_the_private_dacl` | 1 | Windows-only API | Needs Windows |
| R `test_state_files_are_denied_to_a_principal_without_the_user_sid` | 1 | Windows-only API | Needs Windows |
| R `test_real_os_access_denied_is_reported_and_audited` | 2 | Windows-only API | Needs Windows |
| R `test_real_system_processes_are_refused_without_acting` | 1 | Windows-only API | Needs Windows |
| `tests/test_inventory.py`: `test_unreadable_linux_process_is_unidentified` | 1, as root | Needs a process the user may not inspect | Passed as a normal user |
| P `test_unreadable_metadata_is_an_error_not_stopped` | 1, as root | root ignores file permissions | Passed as a normal user |
| P `test_file_owned_by_another_user_is_refused` | 1, as a normal user | Making another user's file needs root | Passed as root |
| `tests/test_security_regressions.py`: `test_monitor_reports_the_process_that_really_has_a_reused_pid` | 1, as a normal user | Choosing the next PID needs a privilege | Passed as root |

**The number 21 hides tests.** pytest counts `tests/test_windows_process_boundary.py` as one, but it holds 12 test
functions with 22 cases. They check the boundary between users on Windows.

## Failures seen on 23 Dec, and why they are gone

| Test | What happened | Cause | Fix |
|---|---|---|---|
| `test_a_termination_signal_is_a_clean_stop` (new) | Failed in 5 of 12 executions while three test runs shared the machine | The test expected exactly two log entries; the daemon also logged real alerts about the busy machine | The test now checks the first and last entry |
| `test_any_process_running_the_daemon_module_is_protected` (**older, also in 596d4cc**) | Failed once; 10 of 100 repetitions under load | For up to 17 ms after a start, Linux shows an empty command line. The test looked too early | The helper that starts test processes waits for it. Then 100 of 100 passed |
| `test_monitor_reports_the_process_that_really_has_a_reused_pid` (new) | Failed as a normal user | The test needs a privilege that its skip condition did not check | It is skipped without that privilege |

None was a fault in Amphi itself. After the last change, all runs in the table above were made again.

## Earlier versions, for comparison

| Version | Where | Result | Source |
|---|---|---|---|
| 596d4cc | GitHub, Ubuntu, 3.10 to 3.13 | 120 passed, 19 skipped each | Logs read |
| 596d4cc | GitHub, Windows, 3.10 to 3.13 | 122 passed, 17 skipped each | Logs read |
| 596d4cc | GitHub, two users, Linux | 31 passed | Log read |
| 596d4cc | GitHub, two users, **Windows** | **Failed, 7 checks** | Log read |
| 596d4cc | Linux container, 3.10 to 3.13 | 120 passed, 19 skipped each | Run today |
| + boundary patch | Linux container, 3.12 | 120 passed, 20 skipped | Run today |
| + boundary patch | Windows 11 PC, 3.10 to 3.13 | 143 passed, 18 skipped each | Reported |
| + boundary patch | Windows 11 PC, two users, 3.12 | 71 passed | Output read |
| + expansion v2 | Linux container, 3.10 to 3.13 | 151 passed, 21 skipped each | Run today |
| + expansion v1 | Windows 11 PC, 3.10 | 173 passed, 18 skipped | Reported |
| + expansion v2 | Windows 11 PC, 3.10 to 3.13 | 695 passed, **1 failed**. The failure was on 3.12: 173 passed, 1 failed, 19 skipped | Reported |

The Windows failure is a real weakness, not a random one. On that PC one scan of 409 processes takes 3.5 to 5.5
seconds, so the daemon answers a stop request late. The recovered copy has the same code, so the same test can
fail there. The cause was checked in psutil 7.2.2: for a process that the user may not open, it reads the whole
process list again for each value. In the Linux container, 90 processes take less than 0.01 seconds.

## Where each required area is tested

| Area | File in `tests/` |
|---|---|
| Configuration | `test_config.py` |
| Command line | `test_cli.py`, `test_operator_safety.py` |
| Daemon lifecycle, duplicate daemon | `test_lifecycle.py`, `test_runtime_robustness.py` |
| Lock, state | `test_state.py` |
| PID reuse | `test_containment.py`, `test_state.py`, `test_monitor.py`, `test_security_regressions.py` |
| Monitoring, thresholds, cooldown | `test_monitor.py` |
| JSONL logs | `test_logging.py` |
| Permission denial | `test_containment.py`, `test_permissions.py`, `test_runtime_robustness.py` |
| Second user | `scripts/cross_user_check.sh`, `scripts/windows_cross_user_check.ps1` |
| Suspend, resume, terminate | `test_containment.py` |
| Windows only | `test_windows_process_boundary.py`, parts of `test_permissions.py`, `test_runtime_robustness.py` |
| Linux only | Parts of `test_permissions.py`, `test_lifecycle.py`, `test_security_regressions.py` |
| Security regressions | `test_security_regressions.py` |
| Inventory and drift | `test_inventory.py` |

CI (`.github/workflows/python-tests.yml`) runs lint, types, the tests on Ubuntu and Windows with Python 3.10 to
3.14, the built package, and the two-user tests on both systems. Python 3.14 and the package job are new and have
not run on GitHub yet.
