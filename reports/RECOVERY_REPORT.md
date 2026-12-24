# Recovery report

Date: 23 Dec 2026, updated 24 Dec. Status: the owner approved publishing it on the branch `recovery/restore-main`
on 24 Dec, together with the synchronized documentation. **It is not merged into `main`, and it is pre-alpha.**

## Recommended baseline

**`windows-validation/runtime` at 596d4cc, plus the expansion v2 patch, plus the fixes of this review.**

The copies on the PC were compared on 24 Dec, and none of them should replace this baseline
(IMPLEMENTATION_COMPARISON.md). One, the product experience build, should be added to it later.

**Why this one**

* It is the only line with working code, tests, packaging and CI together, and with a clean history from the
  original Cursor code (5bc4976) to today.
* 596d4cc was already accepted as the basis for further work, so nothing has to be rewritten.
* It is the only version tested here with the Windows per-user fix and the configuration protection for root.

**What it contains:** command line (`start`, `stop`, `status`, `isolate`, `inventory`, `drift`), background
daemon, strict configuration, process monitoring, Linux and Windows containment, JSONL and audit logs, private
state files, lock and PID identity, packaging, CI.

**What supports it:** 176 tests pass in a Linux container on each Python version from 3.10 to 3.14, and 31 checks with two
real users (TEST_RESULTS.md). On Windows the newest complete evidence is for expansion v2, without the fixes of this
review: 695 tests passed and 1 failed, because scanning all processes is slow there (REMAINING_BLOCKERS.md, B4).

## What was recovered

| Needed on `main` | State on `main` | Recovered from |
|---|---|---|
| Command line, daemon, configuration loader, monitoring, Linux and Windows adapters, containment, logs, state, lock | Empty files | 596d4cc |
| Windows per-user protection, `win_security.py`, two-user Windows test | Missing | Expansion v2 patch (first written as the boundary patch) |
| Host inventory and drift, safer behavior as root | Missing | Expansion v2 patch |
| `pyproject.toml`, `config/amphi.yaml`, `.gitignore`, CI workflow | Empty files | 596d4cc |
| Vision document with the DriftGuard text of 27 Nov | Only in the old README | `main` 41a0a61, ported to `docs/vision.md` |

## What was repaired

| | Change | Files |
|---|---|---|
| Security | Daemon no longer loads code from the folder where `amphi start` is typed | `cli/start.py` |
| Security | Symbolic links at configured paths are really refused | `daemon/config.py` |
| Reliability | NaN, infinite and huge numbers, non-UTF-8 files and mixed key types give a clear error | `daemon/config.py` |
| Reliability | One unreadable process no longer ends the scan of all others | `daemon/watchdog/monitor.py` |
| Reliability | Alerts name the right process after a PID is reused | `daemon/watchdog/monitor.py` |
| Tests | 25 new test cases, among them clean stop on SIGTERM and SIGINT. A test that failed at random under load is fixed | `tests/` |
| Packaging | One version number instead of two that disagreed | `pyproject.toml`, `daemon/__init__.py` |
| CI | Python 3.14 added; new job that installs the built package and runs it | `python-tests.yml` |
| Documentation | README, security notes and vision match the code. Every capability is labelled TESTED, IMPLEMENTED, PLANNED or RESEARCH. Nothing is VALIDATED, because nothing ran on a real Linux server or, in this version, on Windows | `README.md`, `docs/` |

## What is not carried over

* The 106 empty placeholder files and the saved `less` help screen. They made the repository look larger than it is.
* `requirements.txt`. `pyproject.toml` lists the dependencies; a second list would only drift apart.
* The old README sections about status, installation and usage. They described files that were empty. The vision
  parts are all in `docs/vision.md`.
* The welcome screen patch, and all code from copies B, C, L and P. See IMPLEMENTATION_COMPARISON.md.

## Recovery plan

| Step | Needs | Can be undone |
|---|---|---|
| 1. Commit the recovery on a new branch, `recovery/restore-main`, and push it | Approved on 24 Dec | Yes, delete the branch |
| 2. GitHub Actions runs the tests on Linux and Windows, including the two-user tests | Step 1 | – |
| 3. Fix what Windows shows, with the slow process scan first; update the Windows column of the README | Step 2 | Yes |
| 4. Compare the copies on the PC. **Done on 24 Dec: the baseline stands** | – | – |
| 5. Tag today's `main` as `archive/main-2026-11-27`, so the old state stays reachable | Owner's approval | Yes |
| 6. Open a pull request into `main`. A trial merge has one conflict, in `README.md`. Resolve it in favor of the branch, because the text that `main` added is already in `docs/vision.md` | Step 3 | Yes, close it |
| 7. Merge. History is kept, nothing is force-pushed | Owner's approval | Yes, by a revert |
| 8. Decide on the welcome screen and the product experience build, one at a time | Step 7 | Yes |

**Backups that exist:** both GitHub branches; the bundles and patches in the project files; and, as reported, a
full bundle of every local branch and archives of each folder on the PC, from 16 Dec, whose checksums still
match. The product experience build is newer than that backup and exists **only on the PC**. Back it up now.

## The files

The patches are kept outside this repository, with the project files. They hold the recovery without the
synchronized documentation.

* `amphi-recovery-on-596d4cc.patch`: apply to 596d4cc. This is the change to review.
* `amphi-recovery-on-main-41a0a61.patch`: the same result starting from `main`.
* Both give exactly the same files. This was checked on clean copies.
