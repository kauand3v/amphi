# Amphi security notes (Phase 0.5)

Scope: the code in this repository as of 25 Dec 2026, which is `92612d2` and the change to `amphi start`.
Amphi is a single-host lab tool for one trusted administrator. It is not production-ready and must not be
exposed to other users.

## Trust model

* The operator who runs `amphi` is trusted, and is limited by OS permissions. On Windows
  Amphi also refuses to suspend, resume or kill a process of another user (see below).
* Anyone who can write to the state directory can stop monitoring (stop-request file) and
  can plant PID metadata. Keep `daemon.state_dir` private to the operator.
* There is no network listener, IPC endpoint or remote control of any kind.

## What was fixed in the recovery

| Audit ID | Issue | Fix | Test |
|---|---|---|---|
| S1 | No audit trail for suspend/kill | Separate JSONL audit log, written before and after every attempt; no action if the first write fails | `test_audit_records_contain_required_fields`, `test_no_action_without_audit_log`, `test_refusal_is_audited` |
| S2 | The CLI could suspend the daemon | Daemon (PID + create_time from metadata), any `daemon.run` process, and the CLI with all its ancestors are refused | `test_daemon_self_protection`, `test_daemon_cannot_be_suspended_via_isolate`, `test_any_process_running_the_daemon_module_is_protected`, `test_cli_process_and_ancestors_are_protected` |
| S3 | Protection relied on names only | Names are refusal-only; added executable-path list, Linux kernel-thread check, Windows service-account check | `test_protected_executable_from_config`, `test_windows_service_accounts_refused`, `test_linux_kernel_threads_refused` |
| S4 | Windows PID-reuse race | One `OpenProcess` handle; creation time and image path read from it; action on the same handle | `test_pid_reuse_simulation_refuses_action` (on Windows), `test_name_mismatch_refuses_action` |
| S7 | Kill without confirmation or reason | `--yes` or interactive confirm, `--reason`, `--dry-run` | `test_kill_requires_confirmation`, `test_kill_flags` |
| S8 (part) | Symlink-following state writes; default umask; lock file and daemon stderr log 0644 | `daemon/secure_fs.py`: files `0600` at creation with `O_NOFOLLOW`, owner check, tightening of loose existing files; dirs `0700`; unsafe existing dirs refused; Windows private DACL, and existing dirs or files granting other principals refused | `tests/test_permissions.py`, `scripts/cross_user_check.sh` (two real users) |

Found and fixed in the review of 23 Dec 2026. Each was reproduced on Linux first; the tests are in
`tests/test_security_regressions.py` unless noted.

| ID | Issue | Fix | Test |
|---|---|---|---|
| R1 | `amphi start` ran `python -m daemon.run` in the caller's directory, which Python puts first on its module search path. A `daemon/run.py` or `yaml.py` planted there ran with the caller's rights; for root, as root | The daemon starts in its state directory, which was just checked to be private | `test_daemon_does_not_import_code_from_the_current_directory`, `test_daemon_works_in_its_private_state_directory` |
| R2 | The configuration loader replaced symbolic links by their targets, so the link checks in `daemon/secure_fs.py` never saw a link at a configured path. The target was appended to and its mode changed | Configured paths are made absolute without following links | `test_start_refuses_a_link_at_the_configured_log_file`, `test_isolate_refuses_a_link_at_the_configured_audit_file`, `test_a_link_at_a_configured_directory_is_refused` |
| R3 | `.nan` and `.inf` were accepted for intervals and thresholds and silently disabled monitoring | Numbers must be finite | `test_invalid_monitor_values_are_rejected` (`tests/test_config.py`) |
| R4 | An operating-system error while counting a process's open files ended the scan of all other processes and lost the alert | The count is reported as unknown and the scan goes on | `test_alert_survives_a_failing_open_file_count` (`tests/test_monitor.py`) |
| R5 | After a PID was reused, an alert could name the creation time of the dead process, or be suppressed by its cooldown | The sample is dropped and the next scan starts afresh | `test_monitor_reports_the_process_that_really_has_a_reused_pid`, `test_sample_of_a_reused_pid_is_not_reported` (`tests/test_monitor.py`) |

<!-- docs-ignore: yaml.py -->

## Ending a failed start

`amphi start` is the one place where Amphi ends a process without being told which one. It is limited to
what that same command created (`daemon/platform/launch.py`):

* **No lookup.** The process is the one that the command launched and still holds. PID files, names and
  command lines play no part, so a stale or planted `daemon.json` cannot redirect it.
* **No PID reuse.** On Linux the daemon leads its own process group, and the group is signalled only while
  its leader is an unreaped child with the recorded creation time. Until it is reaped, the kernel gives its
  PID to nobody else. On Windows the daemon is created suspended, put into a new unnamed job object and
  then resumed. The job is ended, not a PID.
* **No other daemon.** A failed start writes no stop request. That request is addressed to whichever daemon
  runs in the state folder, so it could stop one that another start had launched.
* **No other user.** The rights are those of the caller. The process DACL on Windows is applied at creation
  as before, and the job object is created with the same one.
* **State only under the lock.** `daemon.json` is removed only while the command holds the daemon lock,
  which proves that no daemon is running.
* **No false success.** If a process cannot be ended within 10 seconds, or the system refuses, the error
  says that it may still be running and names its PID.

The tests are in `tests/test_start_failure.py` and `tests/test_launch.py`.

## Administrator and root contexts

* **Configuration lookup.** Amphi creates, appends to and tightens the files its configuration
  names. As root or administrator it therefore refuses an `amphi.yaml` found through the current
  directory and asks for `--config`; before, root running `amphi` in a directory someone else can
  write to used that person's file. Tests: `test_elevated_run_refuses_a_config_from_the_current_directory`,
  `test_elevated_run_still_finds_the_bundled_config` (elevation is simulated). Confirmed with real
  root in a Linux container on 23 Dec 2026; not tried with a real elevated Windows administrator.
* **Whose processes.** Windows: only the caller's own, also for administrators (next section).
  Linux: whatever the kernel allows, so root can suspend, resume or kill any user's process that
  is not protected. That is audited, but there is no ownership rule like the one on Windows.
* **Who asked.** Under `sudo` the audit record names root, not the person who ran `sudo`.
* **An action that happened is reported as such.** If the final audit record cannot be written
  after an action, the error says that the action was applied. Test:
  `test_applied_action_is_not_reported_as_undone_when_its_audit_record_fails`.

## Windows per-user boundary

**Why Windows permissions alone were not enough.** A process created without an explicit
security descriptor gets the default DACL of its creator's token. Besides the user and `SYSTEM`,
that DACL grants the *logon session SID* `0x121411`, which includes `PROCESS_TERMINATE` but not
`PROCESS_SUSPEND_RESUME`. Any token that holds the same logon session SID can terminate the
process, whoever its user is. Processes started with `Start-Process -Credential` carry the
logon session SID of the caller, so two users started that way from one session share it. The
two-account test measured this on Windows 11 on 2026-12-22.

**Layer 1, Amphi's ownership check** (`daemon/platform/windows.py`). `suspend`, `resume` and
`kill` share one rule: the user SID of the target's process token must equal the effective user
SID of the caller (thread token when impersonating, otherwise process token). It is checked when
the target is read, so `--dry-run` is covered too, and again on the handle that performs the
action. An unreadable SID is a refusal. There is no exemption for administrators. `SYSTEM`,
`LOCAL SERVICE` and `NETWORK SERVICE` targets are refused by SID; account names are localized.

Denials are audited as `containment_access_denied`. `denied_by` is `amphi` for this check and
`operating_system` when Windows refused the handle; `actor_sid` and, when known,
`target_owner_sid` are recorded.

**Layer 2, the daemon's process DACL** (`daemon/platform/win_security.py`). The daemon, its
virtual-environment launcher and their threads are created with full access for the current user,
`SYSTEM` and `Administrators`, and nobody else. `amphi start` sets this as its own token's default
DACL around process creation, so it applies from the first instant; if it cannot be set, nothing
is started. `python -m daemon.run` started directly applies it to itself during startup, which
leaves a short window.

**Limits**

* A caller with `SeDebugPrivilege` (an elevated administrator) bypasses process DACLs, and
  `SYSTEM` and `Administrators` are granted access anyway. This boundary is between standard users.
* The daemon has the rights of its user. Any process of the same user can terminate it.
* Only the daemon gets the private DACL. Other processes of the user, including those Amphi
  suspends, keep the DACL they were created with. Amphi refuses to act on them for another user,
  but if they share a logon session SID, Windows still lets that user terminate them with other
  tools and open them to read their memory.

## Remaining risks

**Blockers before any shared, pilot or production use**

1. No authorization beyond OS permissions and the Windows ownership check, no least-privilege
   service account, no service installers, no signed builds (audit S12).
2. Logs and audit records are local, not tamper-evident and not forwarded. A local admin can
   edit or delete them.
3. Nothing has been tested on a real server or fleet host. The evidence is from GitHub Actions and
   containers. [Run 51477347609](https://github.com/kauand3v/amphi/actions/runs/51477347609)
   (commit `92612d2`, 24 Dec 2026) passed all 15 jobs, with fixes R1 to R5 and the per-user boundary
   above. Its Windows cross-user job passed 71 of 71 checks. The same job had failed 7 checks in run
   50966548768 (commit `596d4cc`, 22 Dec 2026), before the boundary was written: the second user ended
   the owner's daemon and killed the owner's process with `amphi isolate`. On Windows the tests of R2,
   which need a symbolic link, were skipped; junctions are tested. The change to `amphi start` of
   25 Dec 2026 is newer than that run and has been tested on Linux only.

**Acceptable Phase-0 limitations (documented, not fixed)**

4. Suspension is not isolation: SIGSTOP / NtSuspendProcess can be undone by any process with
   the same rights, children keep running, sockets stay open (S6).
5. Polling monitor: processes shorter than `interval_seconds` are invisible; thresholds are
   resource signals only.
6. Linux without pidfd (kernel < 5.3) falls back to `psutil.send_signal`, which checks
   creation time but leaves a small race.
7. Protected identities for the daemon come from the configured state directory. A daemon
   started with a different config is still refused through the `daemon.run` command-line
   check, but that check can be defeated by a process that hides its command line.
8. The built-in protected-name list is not exhaustive. Add database servers and other
   critical workloads to `containment.protected_executables`.
9. The Windows path uses the undocumented `NtSuspendProcess` / `NtResumeProcess` exports
   (as psutil does).
10. Windows: directories Amphi creates get the private DACL. An existing directory, or
    existing file, whose ACL grants anyone other than the user, SYSTEM and Administrators
    is refused (files would inherit it) and left unchanged. Administrators and SYSTEM keep
    access by design. The DACL decides who else can read; the restricted-token test
    (`test_state_files_are_denied_to_a_principal_without_the_user_sid`) checks this with a
    real OS access check, but it is not a second account. The real two-account test is
    `scripts/windows_cross_user_check.ps1` (CI job `cross-user-windows`). It passed on one
    Windows 11 PC on 2026-12-22 and in GitHub Actions on 2026-12-24, both with Python 3.12.
11. Whoever can write the state directory can stop the daemon (S8). Amphi now refuses a
    group- or world-writable state directory, so on POSIX that is the owner and root.
12. The real cross-user tests (`scripts/cross_user_check.sh`,
    `scripts/windows_cross_user_check.ps1`) need root or an elevated administrator to create
    temporary users, so they run only in a disposable machine or CI, not in the normal
    pytest run.
13. Package names `cli` and `daemon` are generic top-level names and could clash with other
    installed packages. Renaming to an `amphi` package is a Phase-1 task.
14. Audit logs rotate: once `backup_count` files are full, the oldest records are deleted. The
    user who runs Amphi can also edit or delete them.
15. Windows, virtual environments: rarely, a daemon dies during `amphi start` with exit code
    `0xc000013a` and no output. A trivial program started the same way did so in 1 of 217 launches
    on one busy Windows 11 PC, so the cause is in how the detached interpreter gets its console,
    not in the daemon. Nothing is left behind and starting again works. `CREATE_NO_WINDOW` is the
    likely fix; it changes process creation, so the two-account test must be repeated with it.
16. An approved inventory is not signed, and `amphi drift` reads whatever the current user can
    see. It shows accidental and ordinary changes; it is not protection against an attacker who
    controls the host or the approved file.
17. Links above a configured directory are followed, as they must be for a linked home directory.
    Whoever can replace a parent directory can therefore redirect Amphi's files. Keep the
    configuration and its parent directories writable only by the operator.
18. A key that appears twice in `amphi.yaml` is not reported; the last value wins.

**Open fault of `amphi start` (not fixed)**

19. Windows, virtual environments: `amphi start` opens a visible terminal window that hosts the daemon
    and stays open after the daemon ends. Found on a Windows 11 PC. GitHub Actions does not look for
    windows, so its result says nothing about this.

**Limits of the cleanup after a failed start**

20. The cleanup runs in `amphi start`. If that command is ended by force (SIGKILL, Task Manager) or its
    Windows terminal is closed during the start, nothing is cleaned up and the daemon may still come up.
    `amphi status` shows it and `amphi stop` ends it.
21. On Linux the cleanup ends the daemon's process group. A child that moved to a session of its own
    would survive. The daemon starts no processes on Linux. On Windows a job object holds every
    descendant, so there is no such gap.

## Reporting

There is no security contact yet. Do not file sensitive reports in public issues.
