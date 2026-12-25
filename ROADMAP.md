# Roadmap

The state of the work. Why the order is what it is, and what each step contains, is in
[docs/architecture.md](docs/architecture.md). The long-term product is in
[docs/vision.md](docs/vision.md).

An item moves to *Completed* when its code exists, its tests pass and, where it depends on a real
machine, it has been run on one. An item that is dropped stays here with the reason.

## Completed

* Recover the working code from the placeholder tree, with packaging and strict configuration.
* Audited manual containment that protects itself and the system.
* Private state and log files on Linux and Windows.
* Host inventory and drift from an approved inventory.
* Protection between standard users on Windows. It passed 71 of 71 checks with two real users in GitHub
  Actions on `92612d2`, where the same job had failed on `596d4cc`.
* Every GitHub Actions job on `92612d2`, 24 Dec 2026: [15 of 15 passed](https://github.com/kauand3v/amphi/actions/runs/51477347609).
  They are lint, types, tests on Ubuntu and Windows with Python 3.10 to 3.14, a built wheel on both, and
  the check with two real users on both.
* A failed `amphi start` leaves nothing running, on Linux and Windows. Every GitHub Actions job
  [passed on `c744e24`](https://github.com/kauand3v/amphi/actions/runs/51821231589), 25 Dec 2026.
* A complete test run on a Windows 11 PC, with Python 3.12, 25 Dec 2026.

## In progress

* Windows: `amphi start` opens a visible terminal window when Amphi is installed in a virtual
  environment. Not fixed.
* Windows: make a scan faster on a PC with many processes, so that it fits in the interval and
  `amphi stop` does not give up too early.
* Amphi Product Experience: the welcome screen and the product build. Its final tests are incomplete. The
  build and its only backup are on the owner's PC, not in this repository.
* The final recovery report. It is incomplete, and not in this repository.
* Replace the placeholder tree on `main` with the working code, which is on `recovery/restore-main`.
* Keep documentation and code in sync ([status](docs/DOCUMENTATION_STATUS.md)).

## Planned

In dependency order. The first nine numbers are the steps in [docs/architecture.md](docs/architecture.md).

1. Finish the core: `amphi.*` package names, systemd and Windows service installers with a
   least-privilege account, the rare Windows start fault (exit code 0xc000013a), the person behind
   `sudo` in the audit log, and the cost of the daemon measured on a busy host.
2. Versioned telemetry and event contract, with host and agent identity.
3. Detection rules and declarative policy.
4. Append-only evidence storage, export and SIEM forwarding.
5. Policy-gated response with rate limits, rollback and a kill switch.
6. Agent identity and authenticated communication.
7. Control plane and console.
8. OTLP, database and read-only sensor integrations.
9. eBPF and ETW collectors.
10. DriftGuard's statistical baselines, after steps 2, 4 and 8.

The seven capability pillars, the customer profiles and the built-environment work in
[docs/vision.md](docs/vision.md) build on these steps and have not started.

## Blocked

| Item | Waiting for |
|---|---|
| Validation on a real Linux server | A server to run it on |
| A check as a real elevated Windows administrator | An elevated session on a Windows machine |
| Public distribution | The owner's choice of a [license](docs/licensing.md), and an address for security reports |
| What root may do to other users' processes on Linux | The owner's decision. Windows refuses, Linux allows |
| Dropping Python 3.10, which has had no security updates since October 2026 | The owner's decision |
| Publishing the Amphi Product Experience | Its final tests, the PC that holds the build, and the owner's decision |

Running the documentation check in its own CI job, or before each commit, is a separate decision for the
owner. Neither is set up.

## Under research

DriftGuard's machine learning and cause analysis, Ghost, Swarm Intelligence, MorphBPF, Cerberus-Core and
AmphiLang. None has code here, and [docs/architecture.md](docs/architecture.md) lists what each one needs
first. `amphi drift` is not DriftGuard: it compares two inventories when asked.
