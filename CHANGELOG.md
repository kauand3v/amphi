# Changelog

What changed in Amphi, for the people who run it. Only changes that are in the source are listed.
No version has been released; the source says `0.1.0.dev0`.

Groups: Added, Changed, Deprecated, Removed, Fixed, Security. `scripts/check_docs.py` asks for an
entry when `cli/`, `daemon/`, `config/` or `pyproject.toml` changes.

## Unreleased

On `92612d2` all 15 GitHub Actions jobs [passed](https://github.com/kauand3v/amphi/actions/runs/51477347609),
on Ubuntu and Windows Server. The change to `amphi start` listed under *Fixed* is newer: it was tested on
Linux only. There is no complete test run on a Windows 11 PC yet. One fault of `amphi start` on Windows is
open: see [Known limitations](README.md#known-limitations).

### Added

* `amphi inventory` records the host, its running programs, its Windows services and chosen files.
* `amphi drift` compares the host with an approved inventory and exits with 3 when they differ.
* The audit log says in `denied_by` whether Amphi or the operating system refused, and on Windows
  records the SIDs of the actor and of the target's owner.
* Terminal recordings of real sessions in `assets/terminal-demos/`, made by
  `scripts/record_terminal.py`.
* `scripts/check_docs.py` finds documentation that no longer matches the code. It is run by hand,
  and by the test suite.

### Changed

* The version number comes only from `daemon/__init__.py`. Before, two files disagreed.
* CI also tests Python 3.14 and a built wheel.
* `amphi start` prints only what the daemon wrote during this start, and the exit code when the
  daemon wrote nothing.

### Fixed

* A failed or interrupted `amphi start` leaves no daemon behind. Before, a daemon that was too slow came
  up after the error and kept running.
* A start that timed out could stop the daemon that another `amphi start` had launched at the same
  moment.
* A `daemon.json` that cannot be read, and unfinished copies of it, are removed by the next start.
* When an action succeeds but its final audit record cannot be written, the error now says that the
  action was applied.
* `.nan`, `.inf` and numbers too large for a float are configuration errors. Before, they silently
  switched monitoring off.
* An operating-system error on one process no longer ends the scan of all others.
* After a PID was reused, an alert could name the process that had it before, or be left out.

### Security

* Windows: `amphi isolate` refuses a process of another user, also for administrators. The owner is
  read from the process token and checked again on the handle that performs the action.
* Windows: the daemon starts with an access list for the current user, `SYSTEM` and
  Administrators only. Before, another user who shared the logon session could terminate it.
* The daemon starts in its private state folder. Before, Python code planted in the folder where
  `amphi start` was run could run with the caller's rights.
* A link at a configured state or log path is refused. Before, it was followed.
* As root or administrator, a configuration found through the current folder is refused. Pass
  `--config` to use it.

## Phase 0.5, 2026-12-16 to 2026-12-22

Commits `5bc4976` to `596d4cc`, on the branch `windows-validation/runtime`.

### Added

* The working code: the `amphi` command with `start`, `stop`, `status` and `isolate`, the detached
  monitoring daemon, and strict YAML configuration.
* Packaging in `pyproject.toml` with the `amphi` command, and a default `config/amphi.yaml`.
* A separate audit log for containment, and `--reason`, `--dry-run` and `--yes` for `amphi isolate`.
* `containment.protected_names` and `containment.protected_executables`.
* A pytest suite, checks with two real users on Linux and on Windows, and GitHub Actions.

### Changed

* The monitoring event `threat_detected` is now `resource_threshold_exceeded`: it reports a
  resource signal, not a verdict.
* Every log record has the same envelope, `amphi.event.v0`.
* The README describes what exists. The previous one is the [vision](docs/vision.md).

### Removed

* 107 empty placeholder files, which held no code.

### Fixed

* A daemon that had exited but was not yet reaped counted as running, so `amphi stop` timed out.
* The daemon reported its own load as an anomaly.
* Windows: a start or stop could fail while another process read the daemon's metadata.

### Security

* Amphi refuses to act on its own daemon, on itself, on its parent processes and on protected system
  processes.
* The target's identity is PID, creation time and name, checked again immediately before acting:
  through a pidfd on Linux and through a single handle on Windows.
* No action is taken if the audit record cannot be written first.
* State, lock and log files are private from the moment they are created. Links, and folders that
  others can write to, are refused.
