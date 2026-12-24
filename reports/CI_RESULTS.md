# GitHub Actions results, 24 December 2026

One run, read from its job list and its logs on 24 Dec 2026. GitHub deletes logs after a while, so the
numbers are kept here.

| | |
|---|---|
| Run | [51477347609](https://github.com/kauand3v/amphi/actions/runs/51477347609), workflow `python-tests`, first attempt |
| Commit | `92612d2` on `recovery/restore-main` |
| Time | 24 Dec 2026, 00:54 to 00:57 UTC |
| Machines | Ubuntu 26.04 and Windows Server 2025, provided by GitHub |
| Result | 15 of 15 jobs passed |

## Jobs

| Job | Python | Result |
|---|---|---|
| Lint: `ruff check`, `ruff format --check`, `mypy` for Linux and for Windows | 3.12 | Passed |
| Tests and command-line smoke test, Ubuntu, five jobs | 3.10, 3.11, 3.12, 3.13, 3.14 | 222 passed, 21 skipped, 0 failed in each |
| Tests and command-line smoke test, Windows, five jobs | 3.10, 3.11, 3.12, 3.13, 3.14 | 238 passed, 26 skipped, 0 failed in each |
| A built wheel installs and runs without the checkout, Ubuntu and Windows | 3.12 | Passed |
| Two real unprivileged users, Linux | 3.12 | 31 of 31 checks passed |
| Two real standard users, Windows | 3.12 | 71 of 71 checks passed |

The smoke test starts the daemon, checks that a second start is refused, reads its status and stops it.

The Windows job with two users had failed 7 checks on `596d4cc`
([run 50966548768](https://github.com/kauand3v/amphi/actions/runs/50966548768), 22 Dec 2026). The second
user could then end the owner's daemon and kill the owner's process through Amphi. In this run both were
refused, every refusal was in the audit log, and the daemon and the process survived.

## Skipped tests

A skipped test proves nothing. The counts are the same for each Python version.

| System | Count | Why |
|---|---|---|
| Ubuntu | 19 | They test Windows access lists or call Windows functions |
| Ubuntu | 1 | Creating a file owned by another user needs root |
| Ubuntu | 1 | Choosing the next PID needs an administrative capability. This is the test in which the monitor meets a PID that was really reused |
| Windows | 21 | They test Linux only: file modes, signals, `/proc` or zombie processes. Access-list tests replace the file-mode ones |
| Windows | 5 | Creating a symbolic link needs a privilege. These tests put a link at a configured log, audit or state path. The tests with a junction passed |

## What this run does not show

* Whether `amphi start` opens a window on the screen, or leaves a daemon behind after a start that takes
  longer than 15 seconds. Both are open faults: see
  [Known limitations](../README.md#known-limitations).
* How Amphi behaves on Windows 10 or 11, on a real server, on a busy host or over a long time.
* That Amphi is ready for production.
