# Test results of the `amphi start` fix, 25 December 2026

A failed `amphi start` could leave a daemon running. These are the runs that tested the fix. GitHub
deletes logs after a while, so the numbers are kept here.

## GitHub Actions

| Run | Commit | Result |
|---|---|---|
| [51818962579](https://github.com/kauand3v/amphi/actions/runs/51818962579) | `6952a12`, the fix | 15 of 15 jobs passed |
| [51819657946](https://github.com/kauand3v/amphi/actions/runs/51819657946) | `e68ef69`, one test added | 14 of 15 jobs passed |
| [51821231589](https://github.com/kauand3v/amphi/actions/runs/51821231589) | `c744e24`, tests corrected | 15 of 15 jobs passed |

The code of Amphi is the same in all three. The branch is `windows-validation/start-lifecycle`, and the
machines are Ubuntu 26.04 and Windows Server 2025.

In the second run one test failed on Windows with Python 3.10. It had ended a process and waited for it,
and psutil still listed the PID. Windows can keep the PID of an ended process in its list for a moment.
The test now asks for the state of the process itself. The cleanup in Amphi already did.

The last run in detail:

| Job | Python | Result |
|---|---|---|
| Lint: `ruff check`, `ruff format --check`, `mypy` for Linux and for Windows | 3.12 | Passed |
| Tests and command-line smoke test, Ubuntu, five jobs | 3.10, 3.11, 3.12, 3.13, 3.14 | 257 passed, 25 skipped, 0 failed in each |
| Tests and command-line smoke test, Windows, five jobs | 3.10, 3.11, 3.12, 3.13, 3.14 | 269 passed, 34 skipped, 0 failed in each |
| A built wheel installs and runs without the checkout, Ubuntu and Windows | 3.12 | Passed |
| Two real unprivileged users, Linux | 3.12 | 31 of 31 checks passed |
| Two real standard users, Windows | 3.12 | 71 of 71 checks passed |

## Windows 11 PC

Windows 11 Pro, build 26300, Python 3.12.13, not as administrator. The old and the new code ran the same
tests, one after the other.

| Code | Tests | Result |
|---|---|---|
| `9869932`, before the fix | `tests/test_start_failure.py` | **14 failed**, 7 passed, 6 skipped |
| `e68ef69`, with the fix | The same file and `tests/test_launch.py` | 30 passed, 8 skipped |
| `e68ef69`, with the fix | All tests but one | 267 passed, 35 skipped |
| `e68ef69`, with the fix | The remaining one: a start from a virtual environment | Passed |

On the old code the daemon, or its child process, was still running after the failed start in 10 of the
14 failures. In one more, the failed start had stopped the daemon of another start.

## Skipped tests

A skipped test proves nothing. The counts are the same for each Python version.

| System | Count | Why |
|---|---|---|
| Ubuntu | 22 | They test Windows access lists or call Windows functions |
| Ubuntu | 2 | They need root: a file owned by another user, and a cleanup that the system refuses. Both passed as root in a Linux container |
| Ubuntu | 1 | Choosing the next PID needs an administrative capability. Passed as root in the same container |
| Windows Server | 29 | They test Linux only: file modes, signals, process groups, `/proc` or zombie processes |
| Windows Server | 5 | Creating a symbolic link needs a privilege. The tests with a junction passed |
| Windows 11 PC | 35 | 29 as above, and 6 that need the privilege to create a symbolic link |

## What these runs do not show

* Whether `amphi start` opens a window on the screen. No test looks for one, and that fault is open: see
  [Known limitations](../README.md#known-limitations).
* The check with two users on Windows 11 with this version. It ran on Windows Server only.
* What happens on a real server, on a busy host or over a long time.
* That Amphi is ready for production.
