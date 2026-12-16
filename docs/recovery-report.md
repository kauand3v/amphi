# Amphi recovery report — Phase 0.5 (16 Dec 2026)

## Sources inventoried

All local Git trees are worktrees of one repository (common `.git` in `~/amphi/Amphi`).

| Label | Location | Branch / HEAD | Working copy |
|---|---|---|---|
| G | github.com/kauand3v/Amphi (public) | `main` @ `41a0a61` | — |
| A | `~/amphi/cursor-quality-and-hardening` | `cursor/quality-and-hardening` @ `d407a2a` | 14 modified, 4 deleted, 8 untracked (all Python) |
| B | `~/amphi/Amphi` | `main` @ `d407a2a` | 15 modified, 3 untracked |
| C | `~/copilot-worktrees/Amphi/kauand3v-fantastic-parakeet` | `kauand3v-amphi-foundation-agent` @ `db89e88` (`4fef4b8`, `db89e88`) | 7 modified, 12 untracked |
| C2 | `~/copilot-worktrees/Amphi/copilot-prewarm-expert-bassoon` | detached @ `981e05a` | clean |
| L | `~/amphi` (loose copy) | not its own repo; tracked by the home-directory repository, branch `feat/amphi-foundation` @ `9047df9` | 2 modified, 2 deleted, 6 untracked console files |

Also preserved: `stash@{0}` ("backup before syncing with GitHub", one file) and 12
`refs/copilot/checkpoints/*` refs.

## Comparative matrix

✔ = present and verified, ✘ = broken, — = absent. "Runs" was checked on Windows 11 in this recovery.

| Component | G | A | B | C (committed) | C (uncommitted) | L |
|---|---|---|---|---|---|---|
| CLI | — (empty) | ✔ start/stop/status/isolate | ✘ imports broken modules | — | ✔ validate-config/scan/run/authorize (copy of B, fixed) | — |
| Daemon lifecycle | — | ✔ detach, lock, PID+create_time, stop file | — (single-process loop only) | — | — | — |
| Process monitoring | ✘ (Pylance JSON in `monitor.py`) | ✔ priming, cooldown with pruning | ✘ no priming (scan never sees CPU), unbounded cooldown | — | same code as B | — |
| Process identity | — | ✔ PID + create_time, Linux pidfd | — | — | — | — |
| Containment | — | ✔ manual, Linux pidfd; Windows race | dry-run authorizer only (PID numbers) | — | same as B | — |
| Configuration | empty | ✔ strict dataclasses; empty default file | Pydantic, strict | — | Pydantic, strict; valid default | — |
| Logging / evidence | — | ✔ rotating JSONL | append-only JSONL, no rotation | — | same as B | — |
| Packaging | empty | — | ✔ `pyproject.toml` | — | ✔ same as B | — |
| Console | 42 empty files | — | — | ✔ React/Vite, **demo data only**, 4 tests pass, builds | — | fragments of a different (TanStack/h3) app; imports a missing module; `package.json` is empty, so it cannot build |
| IPC / control plane | empty | — | docs only | docs only | docs only | `live.ts` fetch stub, unauthenticated |
| Tests | empty | — | ✘ syntax error + 2 failing | 4 vitest | ✔ 15 pytest pass | 1 routing test, unrunnable |
| CI | 3 empty workflows | — | — | — | — | — |
| Phase | — | 0 | 0 ideas | 1+ (after IPC contract) | superseded | discard |

Other findings:

* B's uncommitted rewrite is a broken copy of the same Pydantic code that sits uncommitted in
  C; C's copy works and has the working tests. B adds syntax-error stubs in
  `daemon/platform/{linux,windows}.py` and a broken `tests/python/` tree.
* `~/amphi/monitor.py` is not Python: it holds two PowerShell lines that `pip install psutil`
  and run `monitor.py` itself. It is broken, not malicious. It was not executed.
* G's `tructure<U+F022>` file is pager help output committed by accident.

## Baseline and what was adopted

Baseline: **A**, transferred byte-for-byte (127 files, 0 mismatches) as commit
`chore: recover Amphi Phase 0 implementation`.

| Adopted | Source | How |
|---|---|---|
| `pyproject.toml` layout (setuptools, `amphi` script, package include) | B/C | Rewritten for A's dependencies; Pydantic not added |
| Dry-run authorization concept | B/C | Re-implemented as `isolate --dry-run` on A's identity checks, not PID numbers |
| Config search in `./config/amphi.yaml` | B/C | Added to A's resolver |
| Console–agent security stance (no unauthenticated privileged endpoint, authenticated IPC first) | B/C docs | Summarised in `docs/architecture.md` step 6–7 |

Not adopted: B/C's Pydantic config (A's schema is equally strict and avoids a dependency; one
schema only), B/C's event model and CLI (would create a second vocabulary), B/C's monitor (CPU
priming bug), the console (no API/IPC contract yet), L's files.

## Removed from the recovery copy

107 empty or single-newline placeholder files (empty `core/`, `control_plane/`, `ipc/`,
`domains/`, `integrations/`, `apps/`, `service/`, `deploy/`, `profiles/`, `scripts/`,
`examples/`, tests, docs and three empty workflows), the `tructure<U+F022>` pager file and the
unused `cli/commands/` re-export shims. The old README moved to `docs/vision.md`; its status,
install, usage, configuration and layout sections were replaced with pointers to the README.

## Preservation

* Originals A, B, C, C2 and L were not modified (only read). Git state was captured first.
* Backups in `~/amphi-recovery-backups/20261216/`: a full `git bundle --all` (all branches,
  stash, Copilot checkpoint refs; verified), tar archives of each tree including `.git`,
  untracked files and `node_modules` (entry counts match the source trees), per-tree
  `git status`, staged/unstaged patches and untracked lists, and `SHA256SUMS` (all verify).
* Local archive branches (not pushed): `archive/amphi-observe-only` (B's working copy,
  verbatim) and `archive/copilot-foundation-wip` (C's uncommitted work on top of `db89e88`).

## Test results (commit `538ef20`)

| Platform | pytest | Ruff | Mypy |
|---|---|---|---|
| Windows 11 Pro (local PC), Python 3.10.20, 3.11.15, 3.12.13, 3.13.5 | 95 passed, 0 failed, 4 skipped (POSIX permissions ×2, symlink not permitted, zombie test) | clean | clean (`--platform win32` and `--platform linux`) |
| Linux (cloud container), Python 3.10–3.13, root and non-root | 99 passed, 0 failed, 0 skipped | clean | clean (`--platform linux`) |
| Fresh clone on Windows (`git clone`, `pip install -e .[dev]`, default config) | start, duplicate start refused (exit 2), status, stop all as expected | | |

The first Linux run (commit `07cf113`) had 2 failures: a stopped daemon left as an unreaped
zombie was treated as still running, so `stop` timed out in long-lived parents. Fixed in
`538ef20`, which also stops the daemon reporting its own CPU use.
