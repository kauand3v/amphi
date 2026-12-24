# Comparison of Amphi implementations

Date: 23 Dec 2026, updated 24 Dec with the copies on the PC. No candidate was changed or deleted.

The copies on the PC were compared on 24 Dec by separate, read-only work, while this report was made from GitHub
and the shared patches. Those results are marked "PC comparison" and were not repeated here.

## Answers

1. **Most complete tested code:** 596d4cc plus the expansion v2 patch. The product experience build on the PC has
   more features, but it is unfinished, still changing, and has the five faults that the recovery fixed.
2. **Most secure:** the same, 596d4cc plus expansion v2. It is the only version tested here with both the Windows
   per-user fix and the protection against a planted configuration. The review still found five faults in it, now fixed.
3. **Most reliable test baseline:** 596d4cc. It is the only version whose tests ran in GitHub Actions on both
   systems. Its Linux tests were repeated here with the same result.

**No copy on the PC should replace the recommended baseline** (PC comparison).

## Candidates

| | Candidate | Where | Inspected |
|---|---|---|---|
| M | `main` 41a0a61 | GitHub | 23 Dec |
| A | `cursor/quality-and-hardening` | PC, `~/amphi/cursor-quality-and-hardening`; same files as commit 5bc4976 on GitHub (128 of 128) | 23 Dec as 5bc4976; PC comparison |
| R | `windows-validation/runtime` 596d4cc | GitHub | 23 Dec |
| S | R + Windows per-user fix, uncommitted | Project file `boundary-20261222T125133-8494.patch`; PC, `amphi-recovery\windows-validation` | 23 Dec, the patch |
| E | S + inventory, drift, operator safety, uncommitted | Project file `amphi-expansion-v2-on-596d4cc.patch`; PC, `amphi\engineering-expansion` | 23 Dec, the patch |
| W | Logo, welcome screen, command prompt, uncommitted | Project file `amphi-cli-welcome-on-582098c.patch`; PC, `amphi-recovery\cli-logo` | 23 Dec, the patch |
| B | Observe-only rewrite | PC, `~/amphi/Amphi`; the same files as local branch `archive/amphi-observe-only` (4077fb0) | PC comparison |
| C | React console with demo data | PC, `kauand3v-amphi-foundation-agent`; the same files as local branch `archive/copilot-foundation-wip` (9392b48) | PC comparison |
| L | Loose folder | PC, `~/amphi` | PC comparison |
| P | Product experience: Command Center, terminal console, local API, desktop app | PC, `amphi\product-experience`; 17 changed and 157 new files on 596d4cc | PC comparison, code read but not run |
| – | Older steps `phase-0.5` (3c9cb3a) and `hardening` (f4b68cb) | PC, `amphi-recovery` | Commits checked, contained in R |
| K | Backups of 16 Dec | PC, `amphi-recovery-backups\20261216` | PC comparison: 28 of 28 checksums match |

Five earlier commits were also shared as Git bundles (07cf113, 538ef20, e8eebb1, 0ee819c, 582098c). All five are
intact, and all are ancestors of R, so they hold nothing that R lacks.

## Candidates tested here

| | M | A | R | S | E | Recovered |
|---|---|---|---|---|---|---|
| Lines of code (`cli`, `daemon`) | 0 | 1,037 | 2,056 | 2,379 | 2,894 | 2,922 |
| Test functions | 0 | 0 | 109 | 121 | 143 | 155 |
| Installs with `pip install -e .` | No | No packaging | Yes | Yes | Yes | Yes |
| Starts with its default configuration | No | No, the file is empty | Yes | Yes | Yes | Yes |
| Configuration | None | Strict | Strict | Strict | Strict, accepts NaN | Strict |
| Daemon: lock, PID identity, clean stop | None | Yes, `stop` included | + concurrent start, crash recovery | = R | + clear start errors | + safe working directory |
| Monitoring | None | CPU, memory, open files, cooldown | + excludes itself | = R | = R | + survives read errors and PID reuse |
| Containment | None | Suspend, resume, kill; **can suspend its own daemon** | Protected targets, confirmation, dry run | + same-user rule on Windows | = S | = S |
| Audit log for containment | None | **None** | Yes | + who denied, owner | + tells when an action happened but was not recorded | = E |
| Private files | None | Folder 0755, files 0644 | 0700 / 0600, Windows ACLs | = R | = R | + links really refused |
| Second Windows user can end the daemon | – | Not tested | **Yes** (GitHub Actions) | No (71 of 71, one PC) | Same code as S | Same code as S |
| Root uses a configuration planted in the current folder | – | Not tested | **Yes** | **Yes** | No | No |
| Host inventory and drift | None | None | None | None | Yes | Yes |
| Linux tests here, Python 3.10 to 3.13 | – | None exist | 120 pass, 19 skip | 120 pass, 20 skip (3.12 only) | 151 pass, 21 skip | 176 pass, 21 skip |
| Windows tests | – | None exist | 122 pass, 17 skip (GitHub, 3.10 to 3.13) | Reported: 143 pass, 18 skip | Reported, 3.10 to 3.13: 695 pass, 1 fails (slow process scan, see TEST_RESULTS.md) | Not proven |

The slow process scan on Windows (REMAINING_BLOCKERS.md, B4) is in R, S, E and the recovered copy, which share that
code. R accepts NaN and has all five faults listed in SECURITY_VALIDATION.md too, because E did not change that code.

**W** adds a logo, a welcome screen, an interactive `amphi >` prompt and `--version`. Like P, it has
features that the recovered copy lacks. It applies cleanly on top of the recovery, and the
combination passes 231 tests with 21 skipped (Linux, Python 3.12). It is left out because it is new product
behavior, not recovery. An older logo-only patch is contained in W.

## Candidates that exist only on the PC, as reported

| | What it is | Reported state | Recommendation |
|---|---|---|---|
| B | Pydantic rewrite that only observes | Imports broken modules, 3 files with syntax errors; monitor never sees CPU load. Four useful design documents | Keep as archive. Do not merge code: it would add a second configuration format and event vocabulary |
| C | React/Vite console | Builds, 4 tests pass, **shows demo data only** | Keep as archive until an authenticated local API exists |
| L | Fragments of another console, broken `monitor.py` | Cannot build | Keep as archive |
| P | 14 Command Center modules, terminal console, local API, recovery, voice alerts, Windows desktop app | 290 passed, 19 skipped on Windows; 45 web tests. Security check and final test run not done. **Still has faults R1 to R5.** Its Windows boundary code is identical to the recovery's, but its two-user test script is an older one (803 lines, not the 1,036 of the run that passed). Contains a fix for a false alert about the Windows idle process, which the recovery **lacks** | Back it up now. Merge it later onto the recovery, as its own step after its own review. It adds a local API, which this version deliberately does not have |
| K | Full bundle of all branches, archives and checksums | Verified on 16 and 24 Dec. Covers A, B, C and L. **Older than S, E, W and P** | Keep |

## Possible regressions if the wrong version is chosen

* Publishing **R** as it is on GitHub publishes the known Windows hole.
* Publishing **S** drops the protection of root and administrator against a planted configuration.
* Replacing `main` with any candidate drops the newest vision text (commit 41a0a61). The recovery includes it.
* Merging **B** next to R gives two configuration formats and two command sets.
* Merging **P** carelessly brings back R1 to R5 and an outdated security test. A trial merge conflicts in 7 files:
  `scripts/windows_cross_user_check.ps1`, `docs/security.md`, `cli/main.py`, `daemon/watchdog/monitor.py`,
  `README.md`, `cli/isolate.py` and `cli/start.py`. Keep the recovery's version of the script. In `monitor.py`, keep
  the recovery's fixes and P's handling of the idle process (PC comparison).
