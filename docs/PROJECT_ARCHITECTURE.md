# Architecture

How the code works today. Every box is a file, a process or an object that exists. The intended
order of future work is in [architecture.md](architecture.md) and its state in
[ROADMAP.md](../ROADMAP.md).

Facts that hold everywhere:

* One host. No network listener, no IPC endpoint and no remote control.
* The daemon observes and records. It never acts on a process.
* Containment happens only when an operator runs `amphi isolate`, and is audited.
* Refuse when unsure: an unreadable identity, owner, configuration or audit log stops the action.

## 1. System overview

```mermaid
flowchart TB
  operator(["Operator"])
  subgraph cli["amphi command (cli/)"]
    main["cli/main.py"]
    control["cli/start.py<br/>start, stop, status"]
    contain["cli/isolate.py<br/>isolate"]
    inv["cli/inventory.py<br/>inventory, drift"]
  end
  subgraph service["Detached process: python -m daemon.run"]
    run["daemon/run.py"]
    monitor["daemon/watchdog/monitor.py"]
  end
  config[("amphi.yaml")]
  state[("State folder<br/>daemon.json, amphi.lock,<br/>stop.request, daemon.err.log")]
  events[("Event log<br/>logging.file")]
  audit[("Audit log<br/>logging.audit_file")]
  approved[("Inventory file")]
  controller["daemon/platform/<br/>Linux or Windows controller"]
  collector["daemon/inventory.py"]
  host["Processes, services and files of this host"]

  operator --> main
  main --> control & contain & inv
  main -- "finds and loads" --> config
  control -- "starts" --> run
  control -- "reads, writes stop request" --> state
  run --> monitor
  run --> state
  monitor -- "reads with psutil" --> host
  monitor -- "threshold events" --> events
  run -- "lifecycle and error events" --> events
  contain -- "one record before, one after" --> audit
  contain --> controller
  controller -- "suspend, resume, kill" --> host
  inv --> collector
  collector -- "reads only" --> host
  inv -- "--output, or the approved file" --> approved
```

## 2. Module dependencies

Generated from the import statements. A solid arrow is imported when the module loads; a dotted
arrow is imported inside a function or for one platform only.

<!-- generated:imports -->
```mermaid
flowchart LR
  subgraph folder0["cli/"]
    cli_inventory["inventory.py"]
    cli_isolate["isolate.py"]
    cli_main["main.py"]
    cli_start["start.py"]
  end
  subgraph folder1["daemon/"]
    daemon_config["config.py"]
    daemon_inventory["inventory.py"]
    daemon_logging_utils["logging_utils.py"]
    daemon_run["run.py"]
    daemon_secure_fs["secure_fs.py"]
    daemon_state["state.py"]
  end
  subgraph folder2["daemon/platform/"]
    daemon_platform["__init__.py"]
    daemon_platform_base["base.py"]
    daemon_platform_launch["launch.py"]
    daemon_platform_linux["linux.py"]
    daemon_platform_win_security["win_security.py"]
    daemon_platform_windows["windows.py"]
  end
  subgraph folder3["daemon/watchdog/"]
    daemon_watchdog_monitor["monitor.py"]
  end
  cli_inventory --> cli_isolate
  cli_inventory --> daemon_inventory
  cli_isolate --> daemon_config
  cli_isolate --> daemon_logging_utils
  cli_isolate --> daemon_platform
  cli_isolate --> daemon_platform_base
  cli_isolate -.-> daemon_platform_win_security
  cli_isolate --> daemon_state
  cli_main --> cli_inventory
  cli_main --> cli_isolate
  cli_main --> cli_start
  cli_main --> daemon_config
  cli_main --> daemon_platform_base
  cli_start --> daemon_config
  cli_start --> daemon_platform_launch
  cli_start --> daemon_secure_fs
  cli_start --> daemon_state
  daemon_inventory --> daemon_config
  daemon_logging_utils --> daemon_config
  daemon_logging_utils --> daemon_secure_fs
  daemon_platform --> daemon_platform_base
  daemon_platform -.-> daemon_platform_linux
  daemon_platform -.-> daemon_platform_windows
  daemon_platform_base --> daemon_config
  daemon_platform_base --> daemon_state
  daemon_platform_launch --> daemon_platform_base
  daemon_platform_launch -.-> daemon_platform_win_security
  daemon_platform_linux --> daemon_platform_base
  daemon_platform_windows --> daemon_platform_base
  daemon_platform_windows --> daemon_platform_win_security
  daemon_run --> daemon_config
  daemon_run --> daemon_logging_utils
  daemon_run -.-> daemon_platform_win_security
  daemon_run --> daemon_state
  daemon_run --> daemon_watchdog_monitor
  daemon_state --> daemon_secure_fs
  daemon_watchdog_monitor --> daemon_config
  daemon_watchdog_monitor --> daemon_logging_utils
```
<!-- /generated:imports -->

`daemon/` never imports `cli/`. The three third-party packages are `psutil` (processes),
`PyYAML` (`daemon/config.py` only) and `typer` (`cli/main.py` and `cli/inventory.py` only).

## 3. Command execution

```mermaid
flowchart TB
  shell(["amphi ..."]) --> app["cli/main.py::main<br/>Typer application"]
  app --> usage{"Known command<br/>and options?"}
  usage -- no --> e2["Exit 2"]
  usage -- "inventory, drift" --> noconfig["cli/inventory.py<br/>uses no configuration"]
  usage -- "start, stop, status, isolate" --> find["cli/main.py::resolve_config<br/>daemon/config.py::load_config"]
  find -- "ConfigError" --> e2
  find --> which{"Command"}
  which -- start --> start["cli/start.py::start_daemon"]
  which -- stop --> stop["cli/start.py::stop_daemon"]
  which -- status --> status["cli/start.py::describe_status"]
  which -- isolate --> confirm{"kill without --yes<br/>or --dry-run?"}
  confirm -- "asks, answer is no" --> e1["Exit 1"]
  confirm -- "no, or confirmed" --> isolate["cli/isolate.py::isolate_process"]
  start & stop & status -- "error" --> e2
  isolate -- "refused or failed" --> e1
  noconfig -- "InventoryError" --> e2
  noconfig -- "drift: differences" --> e3["Exit 3"]
  start & stop & status & isolate & noconfig -- "done" --> e0["Exit 0"]
```

## 4. Daemon lifecycle

```mermaid
sequenceDiagram
  actor O as Operator
  participant C as cli/start.py
  participant S as State folder
  participant D as daemon/run.py
  participant L as Event log

  O->>C: amphi start
  C->>S: running_metadata: is the recorded process alive?
  alt already running
    C-->>O: error, exit 2
  end
  C->>S: create private folder, clear leftover metadata (under the lock) and stop request
  C->>D: daemon/platform/launch.py: detached, working in the state folder<br/>(own process group; on Windows a job object and a private process DACL)
  D->>S: lock amphi.lock
  alt lock is held
    D-->>C: exits 1, reason in daemon.err.log
    C-->>O: error with that reason, exit 2
  end
  D->>S: write daemon.json (PID and creation time)
  D->>L: daemon_started
  C->>S: polls until daemon.json names the new process, 15 s at most
  opt timeout, error or Ctrl+C before that
    C->>D: end the daemon and all its children, wait until they are gone, 10 s at most
    C->>S: clear leftover metadata (under the lock)
    C-->>O: error, exit 2
  end
  C-->>O: PID, exit 0
  loop every monitor.interval_seconds
    D->>L: scan, threshold events
    D->>S: stop.request there? (at least every 0.2 s)
  end
  O->>C: amphi stop
  C->>S: write stop.request
  D->>L: daemon_stopped
  D->>S: remove daemon.json and stop.request, release the lock
  C->>C: waits until the process is gone, 15 s at most
  C-->>O: stopped, exit 0
```

The daemon works in the state folder because Python looks for modules in the working directory first,
and that folder was just checked to be private. `SIGINT` and `SIGTERM` make the daemon write the same stop request to itself. A daemon that was
killed leaves `daemon.json` behind; `amphi status` calls it stale and the next `amphi start`
removes it.

A start that fails does not use the stop request, because that is not addressed to one daemon: a daemon
that is still starting deletes it, and another daemon in the same folder would obey it. The command ends
the process that it launched instead. How it makes sure that this is the right one is in the
[security notes](security.md#ending-a-failed-start). While the start is under way, signals that would end
the command are held back until the cleanup is done.

## 5. Monitoring pipeline

`daemon/watchdog/monitor.py::ProcessMonitor.scan_once`, once per interval:

```mermaid
flowchart TB
  iter["psutil.process_iter"] --> own{"The daemon<br/>itself?"}
  own -- yes --> drop(["Skip"])
  own -- no --> sample["Name, creation time,<br/>CPU %, memory %"]
  sample -- "gone or access denied" --> drop
  sample --> excluded{"In<br/>exclude_processes?"}
  excluded -- yes --> drop
  excluded -- no --> chosen{"monitored_processes<br/>empty, or a match?"}
  chosen -- no --> drop
  chosen -- yes --> limit{"CPU or memory at or<br/>above its threshold?"}
  limit -- no --> drop
  limit -- yes --> reused{"PID now belongs to<br/>another process?"}
  reused -- "yes, next scan starts afresh" --> drop
  reused -- no --> cool{"Same process and reasons<br/>within the cooldown?"}
  cool -- yes --> drop
  cool -- no --> files["Count open files,<br/>if configured"]
  files --> event["resource_threshold_exceeded<br/>in the event log"]
```

`daemon/watchdog/monitor.py::ProcessMonitor.prime` takes one CPU sample before the first scan,
because a CPU percentage needs two. Processes that start and end between two scans are not seen.

## 6. Detection and response

There is no automatic response. The step from a detection to an action is a person.

```mermaid
flowchart LR
  scan["Daemon<br/>threshold crossed"] --> log[("Event log<br/>resource_threshold_exceeded")]
  log --> person(["Operator reads<br/>and decides"])
  driftcmd["amphi drift<br/>difference found"] --> person
  person -- "check first" --> dry["amphi isolate PID --dry-run"]
  person -- "act" --> act["amphi isolate PID<br/>suspend, resume or kill"]
  dry & act --> audit[("Audit log")]
  act --> target["Target process"]
```

A threshold event is a resource signal, not a verdict that a process is malicious. A drift
difference is a fact to review.

## 7. Process containment

```mermaid
sequenceDiagram
  actor O as Operator
  participant I as cli/isolate.py
  participant A as Audit log
  participant P as daemon/platform/base.py
  participant K as Linux or Windows controller
  participant T as Target process

  O->>I: amphi isolate PID --action --reason
  I->>A: open (cannot open: refuse)
  I->>P: ProtectionPolicy.build: names, executables,<br/>this CLI and its parents, the daemon
  I->>K: read(PID)
  K->>T: PID, creation time, name, executable, owner
  K->>P: assert_actionable
  alt protected, denied or gone
    I->>A: containment_refused, _access_denied or _failed
    I-->>O: exit 1
  end
  I->>A: containment_requested (cannot write: refuse)
  alt --dry-run
    I->>A: containment_dry_run
    I-->>O: exit 0, nothing was done
  end
  I->>K: suspend, resume or terminate
  K->>T: pin the process: pidfd on Linux, one handle on Windows
  K->>T: verify identity and protection again
  Note over K,T: Windows also compares the owner's SID<br/>with the caller's, on the same handle
  K->>T: SIGSTOP, SIGCONT, SIGKILL or<br/>NtSuspendProcess, NtResumeProcess, TerminateProcess
  I->>A: containment_completed, or the failure
  I-->>O: exit 0, or 1
```

On a Linux kernel or Python without pidfd, the signal goes through `psutil`, which leaves a small
race. On any other operating system `daemon/platform/__init__.py::get_controller` refuses.
Suspension is not isolation; the limits are in [security.md](security.md).

## 8. Audit logging

Two loggers, two files, two failure rules, all in `daemon/logging_utils.py`:

```mermaid
flowchart TB
  subgraph events["Event log"]
    daemon["daemon/run.py and<br/>daemon/watchdog/monitor.py"] --> le["log_event"]
    le --> level{"At or above<br/>logging.level?"}
    level -- yes --> pf["PrivateRotatingFileHandler<br/>a write error does not stop the daemon"]
  end
  subgraph audits["Audit log"]
    isolate["cli/isolate.py"] --> la["log_event"]
    la --> sf["StrictRotatingFileHandler<br/>a write error is raised"]
  end
  pf & sf --> json["JsonlFormatter<br/>schema amphi.event.v0"]
  json --> private["daemon/secure_fs.py::private_opener<br/>private file, symlinks refused"]
  private --> disk[("logging.file and logging.audit_file<br/>rotate at max_bytes, keep backup_count")]
  sf -- "before the action" --> refuse["The action is refused"]
  sf -- "after the action" --> told["The error says the action WAS applied"]
```

The records of one attempt share an `action_id`. `logging.level` does not apply to the audit log.
Neither file is signed, and rotation deletes the oldest records.

## 9. Configuration lifecycle

```mermaid
flowchart TB
  start(["Command that needs a configuration"]) --> explicit{"--config given?"}
  explicit -- yes --> load
  explicit -- no --> cwd{"amphi.yaml or config/amphi.yaml<br/>in the current folder?"}
  cwd -- "no" --> bundled["config/amphi.yaml of the installed checkout"]
  cwd -- "yes, and it is the installed checkout's" --> load
  cwd -- "yes, another file" --> root{"Running as root or administrator,<br/>or unknown?"}
  root -- yes --> error["ConfigError, exit 2"]
  root -- no --> load
  bundled -- "not there" --> error
  bundled --> load["daemon/config.py::load_config"]
  load --> valid{"Valid YAML, known keys,<br/>values finite and in range?"}
  valid -- no --> error
  valid -- yes --> frozen["AmphiConfig, immutable. Paths are absolute;<br/>links stay visible so that they can be refused"]
  frozen --> use["Used until the process ends"]
```

The daemon receives the resolved path from `amphi start` and loads the file once. A change takes
effect after `amphi stop` and `amphi start`.

## 10. Errors and recovery

```mermaid
flowchart TB
  scanerr["A scan raises"] --> logged["internal_error in the event log"] --> goon["The daemon scans again<br/>after the interval"]
  fatal["Any other error in the daemon"] --> failed["daemon_failed in the event log,<br/>metadata removed, lock released"] --> restart
  startup["The daemon exits while starting"] --> undo
  slow["No metadata within 15 s"] --> undo
  interrupted["Error or Ctrl+C<br/>while amphi start waits"] --> undo
  undo["amphi start ends what it launched<br/>and clears the metadata"] --> gone{"All of it gone<br/>within 10 s?"}
  gone -- yes --> tail["It prints the reason: the timeout, the end of<br/>daemon.err.log, or the exit code"] --> restart
  gone -- no --> survivor["It says that PID ... may still be running"] --> stopit(["The operator looks at<br/>that process"])
  killed["The daemon is killed"] --> stale["daemon.json stays; status calls it stale"] --> restart
  restart(["The operator runs amphi start,<br/>which clears what was left"])
  recycled["The recorded PID belongs<br/>to another process now"] --> ignored["Creation times differ:<br/>treated as stopped, never signalled"] --> restart
  unsafe["State or log path is a link, or<br/>others may write to it"] --> nofix["InsecurePathError; the folder is not changed"] --> person(["The operator corrects it"])
```

Nothing restarts the daemon automatically: there is no service installer or supervisor yet. A known fault
on Windows and the limits of the cleanup are in the [security notes](security.md#remaining-risks).
