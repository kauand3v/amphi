# Remaining blockers

Date: 23 Dec 2026, updated 24 Dec.

**Is the repository ready for public release? No.** The recovered code is ready to be tested on its own branch,
`recovery/restore-main`. It is not ready for `main` yet, and not ready for a release.

## Before anything is merged into `main`

| | Blocker | Who | What closes it |
|---|---|---|---|
| B1 | The recovered version is **not proven on Windows or in GitHub Actions** | Engineering | All Windows jobs green on the new branch, including the two-user test |
| B3 | The product experience build exists **only on the PC**, without a backup, and is still being changed | Owner, or the work on that build | A copy outside that folder |
| B4 | **On Windows the daemon is too slow on a PC with many processes.** One scan of 409 processes takes 3.5 to 5.5 seconds, with an interval of 2. The daemon uses most of one processor core, and `amphi stop` can give up after 15 seconds although the daemon stops later (reported; the cause was confirmed in the code) | Engineering; a fix is being prepared | The fix with its tests, then a full Windows run without this failure |

**Closed:** B2, the baseline. The copies on the PC were compared on 24 Dec. None should replace it
(IMPLEMENTATION_COMPARISON.md).

## Before a public release

| | Blocker | Who |
|---|---|---|
| P1 | No license. Without one, nobody else may use the code (`docs/licensing.md` compares three options) | Owner decides |
| P2 | No address for security reports | Owner decides |
| P3 | `main` has no protection: anyone with write access can overwrite it | Owner, in the GitHub settings |
| P4 | The package installs modules with the names `cli` and `daemon`, which can collide with other software | Engineering |

## Before a stable MVP

| | Work | Why |
|---|---|---|
| M1 | Services for systemd and Windows, with their own low-privilege account | Nothing starts the daemon again after a restart or a crash |
| M2 | Decide what root may do on Linux | On Windows Amphi refuses other users' processes even for administrators. On Linux root may act on them. It should be a deliberate choice |
| M3 | Record the person behind `sudo` in the audit log | Today it names root |
| M4 | Logs that show later changes, or are sent to another machine | Today their owner can edit them |
| M5 | Rename the modules to `amphi.*` | See P4 |
| M6 | Test on real Linux servers and on Windows Server | Only containers, CI machines and one PC so far |
| M7 | Measure CPU and memory use on a busy host for days | Only single scans were measured. The first measurement on a real PC found B4 |
| M8 | Drop Python 3.10 | It has had no security updates since October 2026 |
| M9 | Fix the rare Windows start fault (exit code 0xc000013a) | 1 of 217 starts on one PC (reported). Starting again works |
| M10 | Decide on the welcome screen and the product experience build | Both add features that this recovery leaves out. The build must first take over the fixes R1 to R5 and the current two-user test script |

## Not started: the vision

Database Guardian, Device Security, Platform Observability, DriftGuard, Built Environment and Infrastructure
Intelligence have no code. Threat Detection has none either: a CPU or memory alert is not a detected threat.
The README labels each of them PLANNED or RESEARCH.
