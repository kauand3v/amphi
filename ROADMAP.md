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
* Lint, types and tests on Ubuntu and Windows with Python 3.10 to 3.13 in GitHub Actions, passed on
  `596d4cc`. Python 3.14 and the wheel job were added later and have not run there.

## In progress

* Prove the work under *Unreleased* in the [changelog](CHANGELOG.md) on Windows and in GitHub Actions. It
  is tested on Linux in a container only.
* Windows: make a scan faster on a PC with many processes, so that it fits in the interval and
  `amphi stop` does not give up too early.
* Windows per-user boundary: written, and passed once with two real users on one Windows 11 PC. It must
  pass in GitHub Actions, where the job failed on `596d4cc`.
* Replace the placeholder tree on `main` with the working code.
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
| This version on Windows, and `cross-user-windows` in GitHub Actions | Results from the Windows PC, and from GitHub after this version is pushed |
| A check as a real elevated Windows administrator | An elevated session on a Windows machine |
| Public distribution | The owner's choice of a [license](docs/licensing.md), and an address for security reports |
| What root may do to other users' processes on Linux | The owner's decision. Windows refuses, Linux allows |
| Dropping Python 3.10, which has had no security updates since October 2026 | The owner's decision |
| The welcome screen and the product build, which are not in this repository | The owner's decision, and the PC that holds the build |

Running the documentation check in its own CI job, or before each commit, is a separate decision for the
owner. Neither is set up.

## Under research

DriftGuard's machine learning and cause analysis, Ghost, Swarm Intelligence, MorphBPF, Cerberus-Core and
AmphiLang. None has code here, and [docs/architecture.md](docs/architecture.md) lists what each one needs
first. `amphi drift` is not DriftGuard: it compares two inventories when asked.
