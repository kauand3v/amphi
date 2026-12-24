# Security validation

Date: 23 Dec 2026, updated 24 Dec. Code: the recovered copy. "Shown" means that a test or a reproduction ran; the platform is
named. No existing protection or test was weakened. Amphi is a lab tool for one trusted administrator and is not
ready for production.

## The most important fact

**The code on GitHub (596d4cc) lets a second Windows user stop your monitoring.** GitHub Actions run 50966548768,
job 157341484563, shows it: 7 checks failed. Two are the hole itself: the second user ended the owner's daemon,
and `amphi isolate --action kill` ended the owner's process. Four follow from those two. One was a mistake in
the test script, which looked for an audit log that did not exist yet; the script has been rewritten since.

The cause is that two users started from one Windows session share a session identifier, which Windows lets end
each other's processes. The recovered copy closes both ways: Amphi compares the owner of the target with the
caller, and the daemon runs with a private permission list. That passed 71 of 71 checks on one Windows 11 PC on
22 Dec (reported by earlier work; its output was read, not repeated). **It has not run in GitHub Actions.**

## New faults found and fixed

All were reproduced on Linux before the fix, and exist in 596d4cc and in the expansion patch.

| | Fault | Proof before the fix | Effect |
|---|---|---|---|
| R1 | `amphi start` loaded Python code from the current folder | A planted `daemon/run.py` ran as uid 0 when root typed `amphi start` there | High for root or administrator, otherwise code runs with your own rights. Also, `amphi start` broke in any project with a `yaml.py` |
| R2 | Links at configured paths were followed, although the documentation promised refusal | Log lines were appended to another file and its mode changed from 644 to 600; also for the audit file, state folder and log folder | Medium. Needs write access to the folder that holds the link |
| R3 | `.nan` and `.inf` accepted as numbers | Thresholds never fired, or the daemon never scanned again | Monitoring silently off |
| R4 | One error while counting open files ended the scan | The alert was lost for the whole cooldown time | Missed alerts |
| R5 | Reused PID reported as the old process | Alert carried the dead process's start time, or was suppressed | Wrong or missed alerts |

## Boundary by boundary

| Area | Linux | Windows | Evidence |
|---|---|---|---|
| Process ownership | Kernel decides; shown with two real users | Same user only, by SID, also for administrators; reported, 71 of 71 | `cross_user_check.sh`, `windows_cross_user_check.ps1`, `test_windows_process_boundary.py` |
| Another user controls the daemon | Refused; shown | Refused; reported | Same |
| Administrator limits | **Root may act on any user's process that is not protected** | Refused even for administrators; simulated in tests | `test_containment.py`; decision needed, see REMAINING_BLOCKERS.md |
| Critical processes, own daemon, own parents | Refused; shown | Refused; passed in GitHub Actions at 596d4cc | `test_containment.py` |
| Daemon started with another configuration | Refused; shown | Not run | `test_daemon_is_refused_when_the_cli_uses_another_state_dir` |
| File permissions | 0700 / 0600, independent of umask; shown | Private ACL; passed in GitHub Actions at 596d4cc | `test_permissions.py` |
| Links and paths | Refused; shown | Junctions refused, passed at 596d4cc | `test_security_regressions.py`, `test_permissions.py` |
| Configuration planted in the current folder | Refused as root; shown | Refused as administrator; simulated only | `test_operator_safety.py` |
| PID reuse, containment | Action refused; shown | Same handle for check and action; passed at 596d4cc | `test_pid_reuse_simulation_refuses_action` |
| PID reuse, monitoring | Shown with a really reused PID | Simulated in a test that has not run there | `test_monitor_reports_the_process_that_really_has_a_reused_pid` |
| Process ends in between | Clear error, no action; shown | Passed at 596d4cc | `test_process_exiting_between_read_and_action` |
| Concurrent starts | One daemon wins; shown | Passed at 596d4cc | `test_concurrent_start_attempts_produce_one_daemon` |
| Suspend, resume, terminate | Shown on own child processes | Passed at 596d4cc | `test_suspend_and_resume_child`, `test_kill_child` |
| Denials are recorded | Shown, two real users | Reported: 6 of 6 recorded | `cross_user_check.sh`, two-user output |
| No action without an audit record | Shown | Passed at 596d4cc | `test_no_action_without_audit_log` |
| Configuration validation | Shown | Partly: the new cases have not run | `test_config.py` |
| Lock and crash recovery | Shown | Passed at 596d4cc | `test_state.py`, `test_runtime_robustness.py` |
| Safe shutdown | Stop request, SIGTERM and SIGINT; shown | Stop request, passed at 596d4cc. On a PC with many processes `amphi stop` can give up first, see below | `test_lifecycle.py` |

"Passed at 596d4cc" is not proof for the recovered copy: some of that code has changed since.

## Known limits, not fixed

* On Windows with many processes, a scan takes longer than the interval (reported: 3.5 to 5.5 seconds with 409
  processes). Alerts come later than configured. `amphi stop` can give up after 15 seconds, although the daemon does
  stop later. A fix is being prepared.
* A kill that is not confirmed, an invalid option and a configuration error leave no audit record.
* `amphi stop` and `amphi status` refused by file permissions leave no audit record either.
* Logs and the audit log are not tamper-evident; their owner can edit them. Old records rotate away.
* Under `sudo`, the audit log names root, not the person.
* Links above a configured folder are followed. A duplicate key in `amphi.yaml` is not reported.
* Suspending is not isolating: children keep running and connections stay open.
* On Windows, ordinary processes of one user can still be ended by another user with other tools when both
  were started from one session. Amphi protects only its own daemon from that.

The full list is in `docs/security.md`.

## Not tested at all

Real elevated Windows administrator; Windows users signed in separately or by remote desktop; Windows Server
with the fixes; Linux on a real server, with SELinux or AppArmor, or on kernels older than 5.3 (without pidfd).
