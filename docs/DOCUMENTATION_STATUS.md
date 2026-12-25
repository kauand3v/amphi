# Documentation status

Which documents describe the present, and how they are kept true.

## Documents

`scripts/check_docs.py` reads this table. A new document must be added to it.

* **living**: describes the code as it is now, or tells people what to do with it. Every check applies.
* **record**: true on its date. Not updated; only links are checked.
* **vision**: intended direction. Only links are checked.

| Document | Class | Covers | Update when |
|---|---|---|---|
| [README](../README.md) | living | What Amphi does, install, use, configuration, limits | Anything a user sees changes |
| [CHANGELOG](../CHANGELOG.md) | living | What changed | The same change |
| [ROADMAP](../ROADMAP.md) | living | The state of planned work | An item starts, ends or is blocked |
| [CLAUDE](../CLAUDE.md) | living | Rules for work done with Claude Code | The rules change |
| [Maintenance skill](../.claude/skills/project-maintenance/SKILL.md) | living | The steps of `/project-maintenance` | The steps change |
| [Codebase map](PROJECT_CODEBASE_MAP.md) | living | Structure, modules, commands, keys, dependencies, tests | Files, commands, keys or dependencies change |
| [Feature inventory](PROJECT_FEATURE_INVENTORY.md) | living | Each feature from source to evidence | A feature, its tests or its evidence changes |
| [Architecture](PROJECT_ARCHITECTURE.md) | living | How the parts work together, ten diagrams | A flow, an import or a failure rule changes |
| [Documentation status](DOCUMENTATION_STATUS.md) | living | This page | A document or an image is added or removed |
| [Architecture plan](architecture.md) | living | The order of future work and why | The plan changes |
| [Security notes](security.md) | living | Trust model, boundaries, remaining risks | A security property or a risk changes |
| [Licensing](licensing.md) | living | License options for the owner | A license is chosen |
| [Vision](vision.md) | vision | The long-term product | The owner changes the direction |
| [Recovery report](recovery-report.md) | record | How the code was recovered, 2026-12-16 | Never |
| [Recovery, 2026-12-23](../reports/RECOVERY_REPORT.md) | record | What was recovered and repaired, updated 2026-12-24 | Never |
| [Repository forensics](../reports/REPOSITORY_FORENSICS.md) | record | What each copy and branch held, 2026-12-23 and 24 | Never |
| [Implementation comparison](../reports/IMPLEMENTATION_COMPARISON.md) | record | Why this baseline was chosen, 2026-12-23 and 24 | Never |
| [Security validation](../reports/SECURITY_VALIDATION.md) | record | Security review of 2026-12-23 and 24 | Never |
| [Test results](../reports/TEST_RESULTS.md) | record | Every run of 2026-12-23 and 24, and what was skipped | Never; a new run gets a new report |
| [CI results](../reports/CI_RESULTS.md) | record | The GitHub Actions run of 2026-12-24, and what it skipped | Never; a new run gets a new report |
| [CI results, 2026-12-25](../reports/CI_RESULTS_2026-12-25.md) | record | The runs that tested the `amphi start` fix, on GitHub and on a Windows 11 PC | Never; a new run gets a new report |
| [Remaining blockers](../reports/REMAINING_BLOCKERS.md) | record | What stood between the code and a release, 2026-12-24 | Never; [ROADMAP](../ROADMAP.md) has the current state |
| [Synchronization report](../reports/DOCUMENTATION_SYNCHRONIZATION_REPORT.md) | record | The last full documentation audit | Rewritten by the next full audit |

## Visual assets

| Asset | Kind | Shows | Made from |
|---|---|---|---|
| [logo.png](../assets/logo.png) | branding | The logo | Supplied by the owner |
| [lifecycle.svg](../assets/terminal-demos/lifecycle.svg) | capture | `amphi start`, a refused second start, `amphi status`, `amphi stop` | `python scripts/record_terminal.py lifecycle`, Linux container, 2026-12-23 |
| [containment.svg](../assets/terminal-demos/containment.svg) | capture | Dry run, suspend, resume and kill of a `sleep` process, a refusal, and the audit events | `python scripts/record_terminal.py containment`, Linux container, 2026-12-23 |
| [drift.svg](../assets/terminal-demos/drift.svg) | capture | An inventory, a match, a changed file, exit code 3 | `python scripts/record_terminal.py drift`, Linux container, 2026-12-23 |

Kinds: **branding**; **capture**, real output of a real run, drawn as an image without changes;
**diagram**; **simulated**, which must also say so where it is shown. A mock-up is never used to
show a feature. The diagrams are Mermaid text inside the documents, so there are no diagram images.
There are no screenshots, because Amphi has no graphical interface in this repository.

## What the check covers

`python scripts/check_docs.py` runs in seconds, needs no network, and exits with 1 on a problem.

| Drift | How it is found |
|---|---|
| Broken links, anchors and images | Every local target in every document is resolved |
| Files, folders and symbols that are gone | Names in code spans, trees and diagrams are looked up in Git and in the syntax tree. `<!-- docs-ignore: NAME -->` allows a name that is not meant to exist |
| Commands and options that do not exist | Shell examples are compared with the real Typer application |
| Undocumented commands, options and keys | Every one must be in the README; keys also in `config/amphi.yaml` |
| Examples the loader rejects | YAML examples are loaded |
| Python versions, extras and requirement files | Compared with `pyproject.toml` and the CI matrix |
| Untraceable features | Every module and command belongs to a feature with a status, tests and a date |
| Missing changelog entry | Asked for when product files differ from the base commit |
| Stale tree, tables and import diagram | Generated again and compared; `--write` refreshes them |
| Placeholder files | Empty files and Python files that do not parse |

Not covered, and reviewed by a person or with `/project-maintenance`: whether a description, a
diagram's meaning, a limitation or a validation claim is right; addresses on other sites; and whether
an old capture still looks like today's output.

## When it runs

* By hand: `python scripts/check_docs.py`, as `/project-maintenance` asks.
* In the test suite: `tests/test_check_docs.py` runs it on the project, so every pytest run includes it.

Nothing runs it before a commit. Its `--hook` option is meant for a Claude Code hook, but this project
installs none, and the option has only been tried with recorded input. It has no CI job of its own.
