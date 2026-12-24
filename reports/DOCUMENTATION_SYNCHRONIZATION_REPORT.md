# Documentation synchronization report

Date: 23 Dec 2026, updated 24 Dec. Full audit. Version audited: `596d4cc` plus the recovery, plus the
documentation system that this report introduces. This audit committed and pushed nothing.

**Result:** the drift that was found is corrected, and a check looks for new drift when it is run. What is still
missing is evidence, not text: this version is not proven on Windows, on a real Linux server or in
GitHub Actions.

## Repository structure

* Working code: `cli/` and `daemon/`, one default configuration, a pytest suite, two checks with real
  users, and one CI workflow.
* The tree, modules, commands, settings, dependencies and tests are generated from the source into
  [PROJECT_CODEBASE_MAP.md](../docs/PROJECT_CODEBASE_MAP.md).
* `main` on GitHub (`41a0a61`) still holds the placeholder tree: 124 files, 99 empty and 21 with one
  byte. None of it is documented as existing.
* This audit moved and renamed no module and created no empty folder.

## Documentation coverage

| Area | State |
|---|---|
| Modules | Every module with code belongs to a feature |
| Commands | 6 of 6, with every option, in the README and the codebase map |
| Settings | 15 of 15 in the README, the codebase map and `config/amphi.yaml` |
| Diagrams | 10 of the 10 required, as Mermaid text |
| Recordings | 3, covering `start`, `stop`, `status`, `isolate`, `inventory` and `drift` |

## README accuracy

The audit found seven statements that the code or the evidence contradicted: old test counts, "GitHub
Actions not yet run", a wrong Windows column under *File permissions*, a promise that every `isolate`
call writes `containment_requested`, modules missing from the layout, a missing log field, and two
version numbers. The recovery patch corrected them. This audit then changed:

* **Status words.** The README called features VALIDATED that had only run in a Linux container. They
  are now TESTED. VALIDATED needs a real machine, so no feature has it today.
* Links to the architecture, inventory, changelog and roadmap; three recordings; new test counts.

## Architecture accuracy

* The ten diagrams were written from the code as read on this day. Mermaid 12 drew all of them without
  an error, and each was looked at. The import diagram is generated from the import statements.
* [architecture.md](../docs/architecture.md) had an outdated diagram of the present. It now links to
  [PROJECT_ARCHITECTURE.md](../docs/PROJECT_ARCHITECTURE.md) and keeps the plan and its reasons.

## Feature inventory

11 features, each traced from source to interface, configuration, tests, documentation, recording,
evidence and limits. 10 are TESTED on Linux and IMPLEMENTED on Windows. The Windows per-user boundary is
IMPLEMENTED: it passed on one real PC, before the daemon's start was changed.

## Broken links

None now. One was found, in the [vision](../docs/vision.md), and corrected in the recovery patch.
Addresses on other sites were not checked.

## Screenshots and diagrams

* Before: no recording and no Mermaid diagram. No image was missing or broken.
* Now: three recordings with the unchanged output of real commands in a Linux container.
* Missing: a recording on Windows. Amphi has no graphical interface in this repository, so there is
  nothing to take a screenshot of.

## Dependencies

No inconsistency was found between `pyproject.toml`, the README and CI. There is no lock file,
requirements file or container image. The version number is now in one place.

## Installation

| Step | Result |
|---|---|
| README install commands in a new folder and environment, Linux, normal user, Python 3.13 | PASSED |
| The same installation with Python 3.10, 3.11, 3.12 and 3.14 | PASSED |
| README install commands on Windows | NOT EXECUTED for this version |

## Tests of this version

| Check | Result |
|---|---|
| pytest, Linux container, Python 3.10 to 3.14 as root; 3.11, 3.12 and 3.13 also as a normal user | PASSED 222, FAILED 0, SKIPPED 21 on each |
| `scripts/cross_user_check.sh`, two real users, Python 3.12 | PASSED 31, FAILED 0 |
| ruff, mypy for Linux and for Windows, documentation check, in all eight environments | PASSED |
| Anything on Windows | NOT EXECUTED by this audit |
| GitHub Actions | NOT EXECUTED: it needs this version on GitHub |

Most of the 21 skipped tests need Windows. They say nothing about this version.
[TEST_RESULTS.md](TEST_RESULTS.md) lists the reasons.

## The maintenance system

| Part | What was checked | What was not |
|---|---|---|
| `scripts/check_docs.py` | 46 tests. 39 of them put one kind of drift into a copy of the project and expect it to be reported | Windows: no complete result |
| `/project-maintenance` | Its author followed the steps on a prepared change in a copy. They led to every document that had to change | Whether another Claude session does as well with it |

The check does **not** run by itself before a commit. This audit first wrote a Claude Code hook and a
separate CI workflow. On 24 Dec the owner decided against installing hooks and wants to consider CI
separately, so both were left out. The `--hook` option is still in the script, was only tried with
recorded input, and nothing in the repository starts it.

On 24 Dec the check wrongly reported `python -m pip` in an environment without pip. It no longer looks
at what is installed, and a test covers this.

## Remaining documentation debt

1. The slow Windows scan and the `amphi stop` timeout are listed as limitations. They were reported from
   one Windows PC; this audit did not measure them.
2. When this version passes on Windows, the README *Status* table and the feature inventory need new
   statuses and dates.
3. [vision.md](../docs/vision.md) repeats a status section and a roadmap from before the recovery. It is
   marked as vision. The owner decides whether to shorten it.
4. No document gives the CPU and memory use of the daemon on a server, because it was never measured.
5. The product build that exists only on the owner's PC is not described, because it is not in this repository.
6. A recording can become outdated without being reported. The skill asks for it.
7. There is no license and no address for security reports.
