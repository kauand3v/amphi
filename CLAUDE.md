# Amphi

Local process monitor with manual, audited containment. Python 3.10 or newer, Linux and Windows.
Pre-alpha, for one trusted operator. The README says what works;
[docs/vision.md](docs/vision.md) says what does not exist yet.

## Before editing

* Read [docs/PROJECT_ARCHITECTURE.md](docs/PROJECT_ARCHITECTURE.md) and the module you will change.
  [docs/PROJECT_CODEBASE_MAP.md](docs/PROJECT_CODEBASE_MAP.md) says where things are.
* Trust the code over any document. If they disagree, say so and correct the document.

## Decisions to keep

* The daemon observes and never acts on a process. Containment is a command a person runs.
* Refuse when unsure: identity, owner, configuration or audit log. Never add a silent fallback.
* A target is PID plus creation time, checked again on the pidfd or handle that is acted on.
* No action without an audit record written first.
* State and log files are private, and links are refused. The daemon works in its private state folder,
  never in the caller's.
* No network listener and no IPC endpoint.

Do not weaken a security check, remove a feature or rename a module without the owner's agreement.

## Checks

```bash
python -m pytest
ruff check . && ruff format --check .
mypy --platform linux && mypy --platform win32
python scripts/check_docs.py --write
```

## Documentation is part of the change

* Update the README, diagrams, feature inventory and changelog that the change affects, in the same
  change. `/project-maintenance` has the steps.
* Describe only what the source does. Planned work goes in [ROADMAP.md](ROADMAP.md).
* Report only tests that ran, with date and environment. A skipped test proves nothing.
* Run an install or usage command before documenting it.
* Do not create an empty module, folder or badge to satisfy a document.
* Do not commit, push or publish unless the user asks.
