# Amphi architecture and dependency-ordered roadmap

This describes the code that exists and the order in which the rest should be built. It is a
plan, not a claim of implementation. The product vision is in [vision.md](vision.md).

## Current architecture (Phase 0.5)

```text
amphi CLI (cli/main.py)
 ├─ start/stop/status ─► cli/start.py ─► spawns `python -m daemon.run --config …`
 │                                         daemon/run.py
 │                                          ├─ daemon/state.py   lock, PID+create_time metadata, stop file
 │                                          ├─ daemon/watchdog/monitor.py  psutil polling, thresholds, cooldown
 │                                          └─ daemon/logging_utils.py     JSONL (monitoring, lifecycle, error)
 └─ isolate ──────► cli/isolate.py (audit log, policy) ─► daemon/platform/{linux,windows}.py
```

* One configuration schema (`daemon/config.py`, dataclasses, strict, no extra dependency).
* One event envelope (`schema_version = amphi.event.v0`, see README).
* One safety model: containment is manual, identity is PID + creation time, protection is
  conservative and refusal-only for names, every attempt is audited.
* The daemon never acts on processes. There is no IPC and no network surface.

## Dependency order

Each step depends on the ones before it. Do not start a later step to make the project look
bigger.

1. **Stable core engine.** Done in Phase 0.5 except: run the CI matrix on GitHub, validate on
   real Linux hosts, rename packages to `amphi.*`, add systemd and Windows Service installers
   with a least-privilege account.
2. **Normalized telemetry and event contracts.** A versioned schema (`amphi.event.v1`) for all
   streams, aligned with OCSF or ECS. Required fields: host identity (stable host ID, hostname,
   OS), agent identity (agent ID, version), process identity (PID, creation time, executable
   path and hash), event type, timestamp, schema version, user and parent-process context where
   available. Process start/exit diffing between scans. Capability reporting.
3. **Detection and declarative policy foundations.** A YAML rule format evaluated over v1
   events; per-process baselines; policy profiles (`observe`, `alert`, `approval_required`).
   The dry-run idea from the observe-only rewrite belongs here, keyed on process identity, not
   PID numbers.
4. **Evidence storage.** Append-only local store (hash-chained SQLite or signed JSONL),
   retention, export, SIEM forwarding.
5. **Safe response engine.** Policy-gated actions, protected workloads by executable path and
   signature, rate limits, action journal, rollback, kill switch; cgroup v2 freeze on Linux.
   Automatic containment only after 2–4 exist.
6. **Agent identity and authenticated communication.** Enrolment, per-agent keys, mTLS or
   OS-mediated authenticated local IPC. Read-only telemetry methods separated from any response
   method.
7. **Control plane and console integration.** The console (currently demo data only, on the
   unmerged `kauand3v-amphi-foundation-agent` branch) connects only after 6 provides an
   authenticated API. No privileged action from a browser build.
8. **OTLP and infrastructure integrations.** OTLP ingestion (read-only shadow mode first),
   database connectors, read-only OT/sensor ingestion (Modbus, MQTT, OPC UA).
9. **eBPF and ETW collectors.** Native collectors (C/Rust/C#) feeding v1 events over a local
   channel, not embedded in the Python loop.
10. **Research track.** Kept out of the code base until their prerequisites exist:

| Research item | Depends on |
|---|---|
| DriftGuard | 2, 4, 8 (OTLP ingestion and evidence storage) |
| Ghost (deception / moving target) | 5, 6, 7 |
| Swarm Intelligence | 6, 7 (identity, signing, control plane) |
| MorphBPF | 9 (a working eBPF collector) |
| Cerberus-Core | 1, 5 (overlaps self-protection and the response engine) |
| AmphiLang | 3 (a stable rule model and engine; start with YAML rules) |
