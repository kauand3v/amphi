# Repository forensics

Date: 23 Dec 2026; section "On the PC" updated 24 Dec. Repository: https://github.com/kauand3v/amphi.
All counts come from a script that read every tracked file. "Reported" marks facts recorded by
earlier project work that could not be checked again today.

## Result

The published `main` branch contains no working code. Of its 124 files, 120 are empty or hold only a
line break. Real code exists on GitHub, but on another branch: `windows-validation/runtime`.

## The first inspection, checked

| Observation | Verified? | Detail |
|---|---|---|
| README.md holds extensive documentation | Yes | 113,074 bytes, 1,638 lines |
| pyproject.toml, requirements.txt are empty | Yes | 0 bytes each |
| cli/start.py, cli/isolate.py, daemon/run.py, daemon/config.py are empty | Yes | 0 bytes each |
| cli/main.py is empty | Yes | 1 byte, a line break |
| daemon/watchdog/monitor.py is not Python | Yes | 5,038 bytes of editor (Pylance) error messages in JSON |
| amphi.yaml is not where the README says | Yes | There is none at the root. `config/amphi.yaml` exists and holds 1 byte |

One more wrong file: `tructure` followed by the character U+F022 (1,606 bytes) is the help screen of the
`less` program, saved by accident.

**These files were never complete on `main`.** The whole history was searched: no commit on `main` ever held
working versions of them. Nothing was lost by a bad merge or a deletion. The code was written on the PC and
never committed until 16 Dec 2026 (`5bc4976`), on the other branch.

## Counts

The recovered copy is counted as of 23 Dec, before the synchronized documentation was added.

| | `main` 41a0a61 | `windows-validation/runtime` 596d4cc | Recovered copy |
|---|---:|---:|---:|
| Total files | 124 | 41 | 54 |
| Empty (0 bytes) | 99 | 1 | 1 |
| Only whitespace | 21 | 0 | 0 |
| With content | 4 | 40 | 53 |
| Python files | 40 | 27 | 34 |
| Python modules with code | 0 | 24 | 31 |
| Python files with only a docstring | 0 | 2 | 2 |
| Empty Python files | 39 | 1 | 1 |
| Python files with wrong content | 1 | 0 | 0 |
| Python files with syntax errors | 0 | 0 | 0 |
| Test files (with tests) | 5 (0) | 11 (9) | 15 (13) |
| Configuration files (with content) | 23 (0) | 4 (4) | 4 (4) |
| Documentation files (with content) | 12 (1) | 6 (6) | 12 (12), including these 6 reports |
| Workflows (with content) | 3 (0) | 1 (1) | 1 (1) |

* `daemon/watchdog/monitor.py` on `main` can be parsed as Python, because JSON lists look like Python lists.
  It is still not a module, so it is counted as wrong content, not as valid.
* The one empty file left is `tests/__init__.py`, which only marks a package.
* In the recovered copy, 13 of the 15 test files hold tests. The others are `__init__.py` and `conftest.py`.

## Git state

| Item | Finding |
|---|---|
| GitHub branches | `main` (41a0a61, 27 Nov 2026) and `windows-validation/runtime` (596d4cc, 22 Dec 2026) |
| Relation | They split at d407a2a. The runtime branch has 20 commits that `main` lacks; `main` has 1 that the runtime branch lacks |
| The 1 commit only on `main` | 41a0a61 "Update README.md": the current DriftGuard text (+176, −20 lines). It would have been lost by simply replacing `main`; the recovery carries it over |
| Pull requests, releases, branch protection | None |
| Files removed by the runtime branch | 107: 87 empty, 19 with one line break, and the `less` help screen. No content is lost |
| GitHub Actions on `main` | Fails, because all 3 workflow files are empty |
| GitHub Actions on 596d4cc | 10 of 11 jobs pass. The Windows two-user job fails, see SECURITY_VALIDATION.md |
| Recovery working copy on 23 Dec | Branch `recovery/restore-main` from 596d4cc in a cloud container; all changes uncommitted; pushing disabled |

## On the PC

The PC was offline on 23 Dec. On 24 Dec separate, read-only work compared every copy there, file by file, with
the commits they came from. Its results are reported here, not repeated.

| Item | Finding (reported) |
|---|---|
| Uncommitted files in the Cursor, observe-only and console copies | Identical to commits 5bc4976 (128 of 128 files), 4077fb0 (127 of 127) and 9392b48 (65 of 65). Nothing unsaved in them |
| Branches that exist only on the PC | `archive/amphi-observe-only`, `archive/copilot-foundation-wip`, `feat/cli-ascii-logo`, and older steps contained in 596d4cc |
| Stash | One, with a single 4-line file with a broken name. No code |
| Loose folder `amphi` | 107 files, 93 of them empty. No Python code; its `monitor.py` holds two shell commands |
| Uncommitted work with real content | The Windows per-user fix and expansion v2, both contained in the recovery; the welcome screen, saved as a patch; the product experience build, saved **nowhere else** |
| Backup of 16 Dec | All 28 checksums match |

What could be checked from GitHub agrees: the number of files and empty files in 41a0a61, d407a2a, 5bc4976,
582098c, f4b68cb, 3c9cb3a and 596d4cc, and how far each is behind 596d4cc. The counts above do not include the
PC copies.

## Assets

`assets/logo.png` (357,641 bytes) is a valid image and the only one. It is the same file on both branches.
