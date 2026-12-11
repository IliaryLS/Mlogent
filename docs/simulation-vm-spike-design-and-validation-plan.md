# Simulation VM Spike Design and Validation Plan

Date: 2026-11-29
Scope: Technical investigation and follow-up experiments; does not change the default simulation execution path.

## Executive summary

The current `mlog_sim` does not reimplement simulation semantics in another VM. It runs the game's `LExecutor` through the official Mindustry server JAR and the Rhino console. Python loads the world, places logic processors, advances execution, and extracts results. Each MCP request starts a Python worker, which in turn starts a Java subprocess. The Java subprocess has its own working directory and deterministic shutdown logic, but no local CPU, memory, or network isolation. MCP still limits concurrency through a single-slot simulation resource pool.

Proceed in two steps: first add resource limits, network isolation, minimal filesystem mounts, and result ownership to an independent subprocess per task; then measure Linux containers as the first isolation instance for production multi-tenancy. A subprocess is a practical near-term execution unit, not a strong security boundary. Evaluate microVMs only when the threat model requires a separate kernel. Do not start with a full VM.

This round ran no simulation benchmarks and created no VM or container prototype. All performance costs are therefore assumptions to measure, not observed data.

## 1. Current execution path

### 1.1 From MCP to results

1. `tools/mlog_mcp.py` sets the MCP simulation wall-clock limit to 45 seconds, the per-JS-execution limit to 30 seconds, and the result limit to 8 MiB. Input limits are 100 KiB for Mlog, 2 MiB for JSON, 16 MiB for MSCH, and 32 MiB for MSAV.
2. `tools/mlogent/mcp/simulation.py` validates parameters and workspace file paths, writes inline logic, scenario JSON, world probes, and similar inputs to a `TemporaryDirectory`, then starts `tools/mlogsim.py`.
3. `bounded_worker()` polls for timeouts and cancellation signals. On timeout or cancellation, Windows terminates the worker process and POSIX terminates its process group. A nonzero worker exit returns a stderr summary; success reads stdout subject to a size limit.
4. `tools/mlogsim.py` selects Java and the official JAR, constructs a `Server`, and calls the real Mindustry executor. Ordinary logic drives `LExecutor.runOnce()` through Rhino console commands; tick mode can also advance game updates for buildings, the power grid, units, bullets, and other systems.
5. MCP validates JSON results as records, optionally saves traces or text through Artifact, and reads the Marker PNG before returning.

### 1.2 Runtime and dependencies

- The Python entry points are the repository's `tools/mlogsim.py` and `tools/mlogent/simulation/` modules. The MCP manager starts the worker with the current Python interpreter.
- The repository's `tools/msch.py` parses Schematics and imports only Python standard-library modules: `base64`, `struct`, `zlib`, and `dataclasses`. The other scenarios, probes, and JS scripts are repository modules too.
- The default simulator is the official v160.7 server JAR, preferring `out/_server160.jar`, then the v159 and v146 compatibility versions. `MLOGSIM_JAR` can override it.
- Java 21 or newer is required; `MLOGSIM_JAVA` can override the Java path. The repository documentation says to use `out/jre21/.../java.exe` by default, then try the Java bundled with Steam. Record the absolute paths, versions, and SHA-256 values of both Java and the JAR in experiment logs.
- This workstation currently has `out/_server160.jar` (19,453,000 bytes), `out/_server159.jar`, `out/_server146.jar`, and `out/jre21`. These are under the ignored `out/` directory and are not repository delivery dependencies. A clean environment must explicitly prepare or download fixed artifacts and verify them.
- `mlogsim.py` uses `MLOG_SIM_BASEDIR` to set the parent directory for Java run directories; the default is `<workspace>/out/_sim`. Each Java Server instance creates a `run-*` directory underneath it, with its own `config/`, logs, and temporary `.mlog` files. Current `close()` closes and reclaims processes and streams but does not remove run directories, so disk cleanup and retention policies remain unresolved.

### 1.3 Processes, I/O, network, and cancellation

- The Java command is `[java, JVM flags, -jar, jar]`, with that run directory as cwd. stdin/stdout use pipes, stderr is merged into stdout, and each Server starts one output-pump thread.
- On Windows, the JVM is attached to a Job Object with `KILL_ON_JOB_CLOSE`. Normal shutdown first sends `exit`, waits 15 seconds, then kills; it waits up to 10 more seconds. When MCP terminates the Python worker, it relies on that Job Object to clean up the JVM. On POSIX, the MCP worker is terminated by process group.
- A single Rhino command defaults to 180 seconds; MCP explicitly passes 30 seconds, and the outer MCP deadline of 45 seconds is the last safeguard. A worker timeout should not leave an old executor able to continue writing results, but fault-injection experiments still need to verify Windows Job Object behavior and Linux process-group behavior.
- Default blank-map mode does not start a Mindustry host or bind a game port; only `--host` opens the game server. The ordinary simulation path exposed by MCP does not enable `--host`. Daemon mode separately listens only on `127.0.0.1` and handles requests sequentially while reusing the world; it is unsuitable for sharing mutable runtime state across tenants.
- The Java/Rhino test harness uses `Packages.java.nio.file.Files.readString` to read temporary logic files. The current modules do not prove that the Java process is restricted by the OS to temporary directories, nor that it has no outbound network access. Container/VM experiments should treat user-submitted content as untrusted and explicitly disable networking, use a read-only runtime, and mount a controlled output directory.
- `--trace`, `--itrace`, Marker PNGs, scenario snapshots, and similar options can create files. MCP normally puts them in each request's temporary directory, then saves only allowed return data through the higher-level Artifact interface. CLI `--push` can write to a path specified by the caller; remote execution protocols must disable it or replace it with an isolated output mount, and must never inherit host paths.

### 1.4 Current resource constraints

`tools/mlog_resource_scheduler.py` maps simulation-class requests to `(simulation_pool, host)`, with exclusive capacity 1, a queue limit of 8, and a 90-second resource-wait timeout. This limit covers calls such as `mlog_sim`, `mlog_trace`, `mlog_explore`, and `scenario_run`. MCP workers also have a 45-second execution limit. This pool is a host-wide concurrency gate, not a VM/container quota, and does not mean simulator state is inherently safe for concurrent use.

## 2. Isolation options

| Option | Isolation and resource controls | Creation, startup, and reuse | Fit with the current simulator | Main costs and risks | Assessment |
|---|---|---|---|---|---|
| Separate subprocess | Separate JVM, cwd, pipes, and kill lifecycle; OS quotas and network/file restrictions still need Job Object, cgroup, or sandbox policy | Already in use; cold-start Java each time. A persistent Server/Daemon can reduce startup, but world reset, state leakage, and tenant isolation need care | Best fit; retains Python→Java and the current JSON protocol | Same kernel; the current Windows Job Object mainly cleans up the process tree and is not a complete CPU/memory/file/network sandbox | First implementation slice, not the strong-isolation endpoint |
| Container | Process namespaces, filesystem layer, and network policy; CPU/memory limits can be set on Linux, but containers are not limited automatically by default | Images can be pre-pulled; measure container cold startup. A container pool needs per-task cleanup and leases | Good fit; package fixed Python, Java 21, JAR, and code in the image | Shared host kernel; image supply chain and patches. Windows Docker Desktop usually needs a Linux VM and differs from Linux production | Recommended as the first OS-isolation instance if the deployment host is Linux |
| MicroVM | Separate guest kernel, usually smaller than a general-purpose VM; stronger resource boundaries; snapshots can restore guest state | Requires guest kernel, root filesystem, and runner; snapshot restore is not free, and snapshot packaging/version maintenance remains an owner responsibility | Run the existing Python and Java inside the guest without changing Mindustry semantics | Linux/KVM and host capability requirements; more complex control plane; snapshots contain memory state and require sensitive-data and version-consistency handling | Spike only if container risk does not meet the threat model |
| Full VM | Separate operating system and kernel, with an intuitive boundary; resources can be allocated per VM | Highest startup, patching, image, disk, and snapshot-management costs; a warm pool reduces latency but consumes resident memory | It can run the simulator, but wrapping a lightweight headless worker in a full OS adds substantial overhead | Resource efficiency and operational cost; cross-platform support, image drift, and instance cleanup are complex | Not recommended currently |

Container limits must be set explicitly; do not assume containers have CPU or memory caps by default. Windows containers offer process and Hyper-V isolation modes. The latter uses an optimized VM to provide a separate kernel, but it still needs separate testing from the expected Linux deployment environment. Firecracker snapshots can restore guest state in another Firecracker process, but snapshot and packaging management remains the caller's responsibility; snapshots are not an automatic instance pool or result manager.

References: [Docker resource constraints](https://docs.docker.com/engine/containers/resource_constraints/), [Windows container isolation modes](https://learn.microsoft.com/en-us/virtualization/windowscontainers/manage-containers/hyperv-container), [Firecracker design](https://github.com/firecracker-microvm/firecracker/blob/main/docs/design.md), and [Firecracker snapshot support](https://github.com/firecracker-microvm/firecracker/blob/main/docs/snapshotting/snapshot-support.md).

## 3. Recommended technical path

### 3.1 Near term: make a per-task subprocess the explicit execution unit

Keep the existing Java server JAR and `LExecutor` semantics, and first define a `Runtime Adapter`. It accepts a version-pinned run request, starts one worker, provides an input directory, a read-only runtime directory, and a separate output directory, waits for JSON results, and reliably reclaims the entire process tree on timeout, cancellation, or crash. Do not use the existing daemon as a multi-tenant instance pool because the reset boundary for its reused world has not been proven to provide isolation.

During Windows development, continue with subprocesses and Job Objects. For Linux deployment, add cgroup v2 CPU/memory limits, PID limits, a read-only root filesystem, a writable output-only tmpfs, disabled networking, and no host credentials exposed to the worker. The manager must establish OS restrictions; workers must not be able to broaden them. Test first on a real Linux host/CI runner; use Docker Desktop only for development convenience and compatibility checks.

### 3.2 Multi-tenant target: Linux container instances

Use short-lived containers as the first multi-tenant isolation instance: pin the image digest; package Python dependencies, the Java 21 runtime, a pinned Mindustry JAR, and the Mlogent simulation adapter; mount read-only inputs and a separate writable output; disable networking; and set CPU, memory, PID, file-size, open-file, wall-clock, and output-size limits. Start with one container per task. Consider reusing container processes only after complete reset, discardable filesystem layers, and absence of cross-request caches have been verified.

Whether container instances may run concurrently must be decided from measured CPU/memory capacity and proof of result isolation. It does not justify raising the current simulation pool capacity; the scheduler must still issue leases according to explicit instance capacity. Any instance started by the resource manager must first acquire a resource lease. A Worker that loses its lease must not submit results.

### 3.3 Conditions for escalation

If the residual risk of a shared container kernel is unacceptable, or the threat model requires protection against container escape or side channels, evaluate Linux microVMs separately. Consider a Full VM only when deployment standards, compliance requirements, or full OS compatibility require one. Validate the task threat model and process boundary first; do not treat “VM” as a security property that needs no measurement.

## 4. Experimental environment and dependency pinning

Experiment scripts and reports should record this metadata:

- Source commit SHA, operating system/kernel, CPU model and core count, available memory, and storage type.
- Python version; Java version and distribution; game version, path, and SHA-256 of the JAR; image digest or SHA-256 of the microVM kernel/rootfs.
- SHA-256 of Mlog inputs and scenario/MSAV inputs; parameters such as steps/ticks, update, processor, and trace.
- The resolved values of `MLOGSIM_JAR`, `MLOGSIM_JAVA`, and `MLOG_SIM_BASEDIR`; avoid mutable default paths.
- Validate fixed simulation inputs with native execution first and save a semantic result digest as the baseline. Use identical file copies and configuration across experiment groups.
- Unique task ID, isolated instance ID, Job Claim Epoch, Resource Fencing Generation, output directory, and final result digest for every task.

The current workstation's `out/_server160.jar` and `out/jre21` can support Windows feasibility checks, but are not sufficient as the only dependency for a reproducible experiment environment. Retest production candidates on a Linux runner consistent with deployment.

## 5. Representative experiment scenarios

Keep the same JAR, Java build, and input content across comparison groups. Save each scenario's input hashes and expected results. Prepare at least:

| Scenario | Workload | Validation |
|---|---|---|
| S1 Short single logic | Small Mlog with a few instruction steps | Time native, isolated cold start, and warm execution separately; compare result variables/counters |
| S2 Two independent short logic tasks | Two separate temporary task directories | No file or result crossover; sequential and concurrent execution have the same semantics |
| S3 Small concurrent batch | 2/4/8 bounded small tasks with a fixed input distribution | Total throughput, queue wait, failure rate, CPU/memory changes |
| S4 Long task mixed with light tasks | One longer tick/scenario task plus multiple short tasks | Short-task P95/P99 and fairness; check for head-of-line blocking |
| S5 Forced termination | Cancel/kill a worker during simulation | JVM/container/VM all exit, output is not published, lease is released |
| S6 Abnormal exit | Inject a known failure (corrupt input, nonzero worker exit) | Clear error classification; no partial Artifact and no contamination of the next task |
| S7 Repeated warm execution | Run the same task sequentially in one instance; snapshot restoration may be evaluated later | Result after reset matches a cold instance; check for leakage through world, Java static state, files, or RNG |

Run native execution, separate subprocesses, container cold starts, and warm containers for each group. If microVMs are selected for a later experiment, add microVM cold start and snapshot-restore groups. Include snapshot restore only when image/JAR/config hashes match and task isolation is revalidated after restore.

### Cold-start definitions

- **Instance creation time**: from the Runtime Adapter's create request until the OS instance is available.
- **Runtime startup time**: from instance availability until the Python worker and Java server ready marker.
- **Simulation time**: from the ready marker until the result JSON is complete.
- **Total time**: from the start of resource queuing until the result completes or fails.
- **Warm execution**: run a task after the worker/server has started; record each task's reset time separately.
- **Snapshot restore**: from the restore request until the guest is ready; report snapshot creation cost, size, and post-restore checks separately.

Do not include image-pull time in the primary container cold-start metric; report first pull and cached-image results separately. Use the same stable input for all timings rather than comparing logic with different complexity.

## 6. Metrics and feasibility gates

- Component timings: queue, instance creation, runtime startup, simulation, cleanup, and total wall-clock; report P50/P95/P99 and sample counts.
- CPU: worker and instance CPU time, core utilization, concurrent throughput; distinguish simulation from JVM startup.
- Memory: peak RSS for the worker/JVM and peak container/guest memory; record OOM/kill reasons.
- Storage: peak temporary layer, input/output sizes, snapshot size, and residue after instance cleanup.
- Correctness: JSON schema, result fields, Mlog execution trace/variable summary, scenario assertions, and semantic consistency for the same input across runtimes.
- Fault isolation: cancellation cleanup latency, orphaned subprocesses, output integrity, Artifact publication rejection rate, and cross-task leakage after instance reuse.
- Scheduling: resource wait, queue depth, fairness, capacity rejection, and timeouts; concurrent throughput is not the only pass condition.

Minimum gates for full implementation: the same input has consistent semantics in native and isolated instances; no worker/JVM remains after S5/S6 and the lease is eventually released; a run without ownership cannot write a TestRun or Artifact; instance output has no path visible across tasks; CPU, memory, wall-clock, output, and concurrency capacity can be enforced. The business latency objective, based on a baseline, determines whether performance is acceptable; this plan does not prescribe a time limit.

## 7. Security boundaries

1. Treat uploaded Mlog, MSCH, scenario JSON, MSAV, and trace parameters as untrusted input. Existing API validation checks sizes and paths but is not a system-call sandbox.
2. Keep the runtime root read-only, inputs mounted read-only, and outputs writable exclusively by task ID. Do not mount the whole workspace, user directories, Docker socket, SSH credentials, or cloud credentials.
3. Disable outbound and host networking; no listening port is required. If future simulation tests genuinely require network access, define a separate policy; do not enable network access in the default simulation instance.
4. Set CPU, memory, PID, I/O, wall-clock, file-size, output-byte, and log-byte limits. On limit breach, cancel, kill the process tree, and discard results.
5. Do not share mutable JVM/World state between tenants. Keep Daemon mode as a local development optimization; do not place it in a cross-task instance pool until full cleanup experiments pass.
6. Define retention and ownership checks for task directories. When retaining diagnostic logs, enforce Artifact limits and validate hashes.
7. On result receipt, verify task_id, Job Claim Epoch, Resource Fencing Generation, instance ID, and input hash. Expired Worker output may be kept only as isolated diagnostic data; it must not overwrite an authoritative TestRun/Artifact.
8. Real-world write operations are outside the Simulation VM's automatic retry scope. After cancellation, verify state read-only; do not replay a write command while ownership is unknown.

## 8. Scheduler integration

The Scheduler DB manages concrete runtime resources:

- Instance-pool capacity, Runtime type/version, instance ID, resource lease, and `Resource Fencing Generation`.
- At most one active task per instance, unless concurrency slots are explicitly configured after isolation is proven. Queue size, quota, timeout, and cancellation remain governed by existing resource-scheduling policy.
- Start or assign an instance only after acquiring a lease. On failed renewal, cancellation, or Worker loss, stop the instance and increment or retire its old generation.
- During cleanup, confirm the guest/container/process has exited and release capacity before allowing the instance slot to take another task.
- Do not change the Scheduler algorithm or increase current simulation-pool capacity in this Spike.

Naming boundary: `Job Claim Epoch` identifies a Job-claim generation in Workflow; `Resource Fencing Generation` identifies a specific Scheduler resource-lease generation. They are not interchangeable. Result acceptance must verify both that the task remains valid and that the resource lease remains valid.

## 9. Workflow and Artifact integration

- Workflow DB records Task/TestRun lifecycle, input digest, runtime/JAR/image digest, start/end times, cancellation/failure class, Job Claim Epoch, and result reference. Use short transactions; do not hold a DB write lock during simulation.
- Artifact Storage holds full logs, per-instruction/per-tick traces, scenario results, and Marker PNGs. Write results to task-scoped staging first, validate Artifact integrity, input hash, and run ownership, then atomically publish the authoritative reference.
- Workers return only a bounded result envelope and file list from their own task output directory. Result Collector rejects path escape, unknown task directories, duplicate writes, and expired fencing tokens.
- A failed test may retain limited diagnostic artifacts, but mark them as non-authoritative attempt artifacts; they cannot replace a successful TestRun result.
- Artifact deduplication and content addressing may use SHA-256; do not overwrite an existing result based only on filename.

## 10. Draft component responsibilities

```text
MCP / Workflow API
        |
Simulation Manager ---- Scheduler DB lease/capacity
        |
Runtime Adapter
  | process | container | microVM (future adapters)
        |
existing mlogsim.py -> official Mindustry JAR -> LExecutor
        |
Result Collector -> ownership/hash/schema checks -> Workflow DB + Artifact Storage
```

- **Simulation Manager**: request normalization, queue/quota, timeout and cancellation, instance assignment, and overall status.
- **Runtime Adapter**: establish inputs/outputs, start the existing executor, enforce resource limits, and collect exit codes and runtime metrics.
- **Instance Pool**: manage only verified instance versions, capacity, warm-up, cleanup, and leases; initially do not reuse mutable runtime state across tasks.
- **Result Collector**: task ownership, fencing generation, result schema, digest, and atomic artifact publication.

## 11. Follow-up stages and risks

### Proposed stages

1. **Spike 0 (this plan)**: freeze a local simulation input set and inspect the Linux target environment and security requirements.
2. **Spike 1**: run subprocess resource-limit experiments only in isolated temporary directories; measure cleanup, CPU/memory limits, and cancellation without changing the default MCP path.
3. **Spike 2**: build a one-task-per-container adapter on a Linux runner and run S1–S6; do not connect real production requests.
4. **Implementation review**: use latency, memory, concurrency, and security gates to decide whether containers can become the default Runtime Adapter; review any capacity change separately.
5. **Instance-pool experiment**: test warm-up only after one-task-per-container correctness passes; keep snapshot/microVM work as an independent research branch.
6. **Integration stage**: define Scheduler DB leases and atomic Workflow TestRun/Artifact commit protocol, then integrate behind a feature flag. Keep native fallback only for explicit failure classes; do not automatically replay external writes.

### Risk list

- Rhino/Java and the Mindustry JAR have host capabilities beyond the pure Mlog instruction model; process separation alone is insufficient.
- Cold startup is driven mainly by JVM/game-world initialization; containers may add visible latency, so measure startup phases separately.
- Warm-world reset may miss Java static state, random sources, caches, or files and cause Agent tasks to affect each other.
- Containers share the host kernel; microVMs improve kernel isolation but add guest images, security updates, and snapshot management.
- Local Windows tests, especially Docker Desktop's Linux VM, do not replace resource and cold-start data from a Linux deployment host.
- Current `close()` does not remove `run-*` working directories, so long-lived use can accumulate files. Define cleanup and diagnostic-retention limits before production integration.
- Current resource-pool capacity is 1. Increasing it changes queueing, CPU/memory contention, and fairness; a benchmark report must support any increase.
- If test input/JAR/image versions are not pinned, version drift can be misread as isolation or performance differences.

## Evidence sources

- `tools/mlogsim.py`: runner notes, JAR/Java resolution, blank-world/host behavior, Server setup, MCP worker entry point, and output modes.
- `tools/mlogent/simulation/process.py`: working directory, Java Popen, pipes, timeout defaults, shutdown, and Windows Job lifecycle.
- `tools/mlogent/mcp/simulation.py`: input limits, request temporary directory, worker timeout/cancellation, result size limit, and artifact stash.
- `tools/mlog_mcp.py`: MCP worker 45-second/JS 30-second budgets and call context.
- `tools/mlog_resource_scheduler.py`: single-slot Simulation Pool, queue of 8, and 90-second resource-wait mapping.
- `tools/mlog_eval.py`: the evaluation path creates `mlogsim.Server` directly, showing that the unified Runtime Adapter does not yet cover every internal Python caller.
- `tools/msch.py`: blueprint-reading dependencies are limited to the Python standard library.
- `README.md`: Java 21 and JAR environment-variable documentation.

> Note: `tools/mlog_eval.py::_simulate()` currently creates a Server in-process, while MCP's `mlog_sim` uses a bounded worker. To route all entry points through Simulation Manager, first map the call graph and migrate them separately; do not assume a unified VM interface already exists.
