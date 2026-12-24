---
name: project-maintenance
description: Use when finishing a change to Amphi's code, configuration, tests, CI or file layout, before committing or releasing, or when the README, diagrams, feature inventory, changelog or roadmap may no longer match the code.
---

# Project maintenance

Make the documentation true again with the smallest edits that do it. The source decides what is
true. The result is a short synchronization report. This skill never commits or pushes.

## 1. See what changed

```bash
git status --short
git diff HEAD --stat
git log --oneline -15
```

* Uncommitted changes: the scope is `git diff HEAD` plus untracked files.
* Clean tree: the scope is the commits since the newest *Last verified* date in
  `docs/PROJECT_FEATURE_INVENTORY.md`.
* Asked for a full audit: the scope is every module.

## 2. Find what it affects

Read the changed code, not only its diff. Then take the *Source* rows in
`docs/PROJECT_FEATURE_INVENTORY.md` that name a changed file: those features, their *Documentation*
links and their tests are the affected set. A changed file that no feature names needs a new feature
or a place in an existing one.

## 3. Find the drift

```bash
python scripts/check_docs.py
```

It reports names, links, commands, keys, versions and generated blocks. It cannot judge meaning, so
also compare the affected set with the code:

| If this changed | Read this again |
|---|---|
| A command, option, message or exit code | README *Use*, exit codes in the codebase map, `assets/terminal-demos/` |
| A configuration key, default or range | README *Configuration*, comments in `config/amphi.yaml` |
| An order of steps, a failure rule, a new process or file | The matching diagram in `docs/PROJECT_ARCHITECTURE.md` |
| A permission, identity, audit or protection rule | `docs/security.md`, README *Containment safety model* |
| An event or audit field | README *Logs and evidence* |
| A dependency, Python version or install step | README *Install*, CI workflows |
| A test added, removed or skipped | *Tests* and *Limitations* of the feature |
| Planned work started or finished | `ROADMAP.md` |

## 4. Update

* Edit the sentence that is wrong. Do not rewrite a page to fix a line.
* Generated blocks: `python scripts/check_docs.py --write`. Never edit them by hand.
* `CHANGELOG.md`, under *Unreleased*: one line on what a user notices, not on how it was done.
* Changed output in a capture: `python scripts/record_terminal.py NAME`, on Linux as a normal user,
  then its date in `docs/DOCUMENTATION_STATUS.md`. If it cannot be recorded, say so in the report.
* A new document or image: its row in `docs/DOCUMENTATION_STATUS.md`.
* A document that contradicts the code may be right about the intention. If the code looks wrong,
  report it and leave both as they are.

Choose the status for each platform from evidence, and give the README *Status* table and the
feature inventory the same one:

| Status | Requires |
|---|---|
| IMPLEMENTED | The code exists |
| TESTED | Its tests passed on that platform against this source. A container or CI runner counts |
| CI-VERIFIED | TESTED, in a GitHub Actions run of this source on that platform. In the inventory it goes in the row *CI*, because the check does not know it as a *Status* |
| IN PROGRESS | Partly implemented, or waiting for validation |
| PLANNED | There is no code |

No status says that a feature is ready for production. Known faults go in README *Known limitations* and
`docs/security.md`, also when every test passes.

When the source of a feature changes, its older evidence no longer counts: a platform where the tests
have not run again goes back to IMPLEMENTED, and CI-VERIFIED needs a new run.

## 5. Check

```bash
python scripts/check_docs.py
python -m pytest
ruff check . && ruff format --check .
mypy --platform linux && mypy --platform win32
```

For a change to documents only, the first command is enough. Set *Last verified* only for features
whose tests ran now. Copy the counts of passed, failed and skipped from the output.

## 6. Report

Answer with this, and nothing that was not checked:

```text
Changed:       files and features in scope
Updated:       each document, and what was corrected
Checks:        each command with its result; PASSED, FAILED, SKIPPED, NOT EXECUTED or BLOCKED
Contradictions: where code and documents disagree and the owner must decide
Still open:    documentation debt, evidence that is missing
```

After a full audit, also rewrite `reports/DOCUMENTATION_SYNCHRONIZATION_REPORT.md`.
