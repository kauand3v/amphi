# Amphi security notes (Phase 0.5)

Scope: the code on branch `recovery/amphi-phase-0.5`. Amphi is a single-host lab tool for one
trusted administrator. It is not production-ready and must not be exposed to other users.

## Trust model

* The operator who runs `amphi` is trusted, and is limited only by OS permissions.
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

## Remaining risks

**Blockers before any shared, pilot or production use**

1. No authorization beyond OS permissions, no least-privilege service account, no service
   installers, no signed builds (audit S12).
2. Logs and audit records are local, not tamper-evident and not forwarded. A local admin can
   edit or delete them.
3. The GitHub Actions matrix has not run, because nothing has been pushed. Linux was tested
   only in a container; Windows only on one Windows 11 PC. Neither on a real fleet host.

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
    real OS access check, but it is not a second account. A real two-account test exists
    (`scripts/windows_cross_user_check.ps1`, CI job `cross-user-windows`) but has not run yet.
11. Whoever can write the state directory can stop the daemon (S8). Amphi now refuses a
    group- or world-writable state directory, so on POSIX that is the owner and root.
12. The real cross-user tests (`scripts/cross_user_check.sh`,
    `scripts/windows_cross_user_check.ps1`) need root or an elevated administrator to create
    temporary users, so they run only in a disposable machine or CI, not in the normal
    pytest run.
13. Package names `cli` and `daemon` are generic top-level names and could clash with other
    installed packages. Renaming to an `amphi` package is a Phase-1 task.

## Reporting

There is no security contact yet. Do not file sensitive reports in public issues.
