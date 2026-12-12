# Mlogent Phase 2.1 Resource Boundaries and Scheduling Design

Status: Complete. The Phase 2.0 baseline was committed separately first in `4abeaaa`; its script is included in `MANIFEST.repo.sha256`. This phase uses that commit and its raw report as the before baseline.

## Goals and constraints

- Run work in parallel only when it is confirmed to be independent; coordinate operations with shared state by resource instance.
- Use a bounded pool for static tools; keep the simulator single-slot initially, but add a bounded wait queue.
- Enforce ACL permissions, RPM, reader simulation limits, and the public-parameter allowlist before resource acquisition, as before.
- Real-world operations for the same workspace share one resource domain across processes. This version has one managed world; do not assume that different maps or daemons are isolated.
- Task execution must not hold a task-state write lock; acquire only a short resource lease around each individual state read-modify-write.
- Release every resource through a context manager; record wait time, hold time, and queue depth at completion.

## Section One: Resource and lock inventory

| Resource / operation | Shared state | Current lock or coordination | Hold duration | Concurrency risk and conclusion |
| --- | --- | --- | --- | --- |
| Core HTTP `tools/call` | MCP handlers, caches, and tool-global state | Old implementation used `_LOCK`; now coordinated by resource-domain leases | Old lock covered the whole handler | Route static pool, simulation pool, KB, Artifact, and others by resource; keep unreviewed handlers in the exclusive legacy domain |
| Core HTTP `mlog_sim` | Local CPU/JVM/ports and temporary directory | Old implementation used process-local `_SIM_SLOT(1)`; now a shared SQLite lease `simulation_pool/host` with capacity 1 | Entire simulation | Single slot shared across processes; bounded queue, wait timeout, and cancellation |
| Profile HTTP `tools/call` | MCP handlers, `world_mcp`, and global `sys.stdout` | Old implementation used `_LOCK`; now scheduled by resource domain | Old lock covered the whole handler | ACL / RPM still run first; World handlers use an explicit reply sink and do not redirect global stdout |
| ACL permissions and RPM | User configuration, sliding-window `_BUCKETS` | `mlog_acl._LOCK` | Short critical section to check one bucket and prune expired timestamps | Keep this lock and each principal/tool quota; do not put them under a long-running task lock |
| ACL password upgrade | User JSON file | `_PASSWORD_LOCK` | Read, verify old value with PBKDF2, fsync, atomic replace | Infrequent file update; separate from resource pools and do not reduce PBKDF2 cost or change permission checks |
| Static checks, IR, value-domain analysis | Read-only source files; large results may write to the in-memory artifact table | Previously protected indirectly by the HTTP global lock; Artifact has its own short lock | Entire analysis / short critical section for artifact insertion | `analysis.py` uses local results and does not write shared analysis state; it can use the bounded static pool while artifact insertion remains a short critical section |
| Mindcode compile / validation | Compiler subprocess, optional output path, task state | HTTP global lock; no common output-path lock inside the tool | Entire compile / simulation | Compilation can be independent; writes to the same `out` path must be mutually exclusive. `mlog_validate(ticks=...)` starts a real simulation and must acquire the simulation domain first |
| Artifact in-memory table | `_ARTIFACTS`, `_ARTIFACT_ORDER`, at most 32 items | `_ARTIFACT_LOCK` plus a lock by reference ID | Short critical section for insert, eviction, or read | Reads and writes for different artifacts no longer share the entire handler lock; metadata updates remain protected by a short lock |
| Artifact file access | Compile inputs/outputs, extraction/validation/simulation read paths, projection output | Old implementation had no cross-tool path coordination; now artifact leases are assigned by normalized path | While generating or reading back a file | Reads to the same target can share; writes are exclusive. Compiler output, simulation projections, and generator output are exclusive against readers; tool-level conflict checks remain |
| MCP knowledge query | Markdown read by `mlog_kb`; the process-local cache in `kb_grep` uses `_MEMO` / `_INDEX` | Previously serialized indirectly by the HTTP global lock; cache writes are short dictionary updates, with no index DB | Local search while scanning or serving a cache hit | Use `static_pool` for read-only CPU and file reads with limited concurrency; do not conflate it with the separate embedding DB resource |
| Standalone KB service retrieval | SQLite FTS/embedding DB in `tools/kb.py`, lazy `_EMB` / `_RR` models | Separate SQLite connection per query; singleton model initialized under `_MODEL_LOCK` | Read-only query connection; first model load can take longer | Queries use a shared read lease for `knowledge/<DB_PATH>`; initialize the model only once |
| KB index build | Fixed `kb.sqlite3` | Old flow deleted the old DB before rebuilding; now writes `kb.sqlite3.building` then uses `os.replace` | From reading source and embedding the full corpus through commit | Build takes an exclusive write lease on the same DB and excludes standalone-service queries; WAL replacement is not used, avoiding readers losing the index during unlink |
| World MCP read cache | 0.75-second `ResponseCache` | Own `RLock` | Short section for copy, LRU update, and cache clear | The cache itself is safe, but post-write invalidation must coordinate with in-flight fresh reads through the world resource domain |
| World JVM channel | Single game thread, command/response files, and output queue | `WorldProcess._lock` serializes commands, `_write_lock` serializes stdin writes, and a Condition collects logs | One console/JS command, up to the tool timeout | A command response cannot be interleaved. However, a multi-command world operation can still interleave with another MCP operation if only the channel lock is used. The whole composite World MCP operation must coordinate on the same daemon resource_id |
| World write lease / veto | MCP leases in the game thread, pending destructive actions | `world_work.awake` expires leases in-game; `world_abort._execution_lock` | awake covers the modification flow; veto covers only the expiry execution segment | awake prevents automatic pausing; it is not a mutex. The veto lock does not protect every world change. Add host-level mutual exclusion for the same world while retaining in-game lease / purpose / player veto |
| Task State | `out/tasks/<id>.json` | `jobqueue.Store` only uses atomic replacement; `taskstate` has no lock | Read-modify-write of one file | Concurrent writes in the same or different processes can lose updates. Use a short `task_state/<store>` lease for each taskstate operation; Phase 2.2 must still evaluate JSON-to-SQLite CAS and migration |
| MAI Job Queue | `Queue.jobs`, one JSON file per job | `Queue.RLock` | Copy status fields / write file; provider calls happen outside the lock | Transitions are consistent in one process, but independent `Queue` instances in different processes can overwrite the same file. CAS belongs to Phase 2.2; this lock must not cover provider network calls |
| JSON result cache | Namespace/key files | No lock; `tmp + os.replace` | File write | Different keys are safe in parallel; a shared `pid.tmp` for the same key can collide across threads. Add thread ID / random data to temporary names while retaining atomic replacement |

### Operation categories

- **Pure reads / independent computation**: static analysis, IR, value-domain analysis, rule-fact reads, fidelity queries, compilation (without a shared output `out` target), Markdown retrieval by MCP `mlog_kb`, standalone KB service queries (after model initialization), and read-only requests permitted by the World cache.
- **Shared-state modifications**: artifact-table insert/delete/eviction, compiler output files, KB index builds, taskstate updates, Queue state transitions, author-name cache, and World read-cache invalidation.
- **External-world operations**: `mlog_sim` / `mlog_trace` / `mlog_validate` with ticks / scenario simulation, all `world_mcp` requests, and experiments with `via=world`. The concrete handler may start a separate JVM, read/write a map, send console commands, or update projections.
- Do not classify `scenario_run`, `mlog_explore`, and similar tools as static based on their names alone; their `via` argument and actual call path determine whether they request world or simulation resources.

## Section Two: Resource scheduling model

The scheduler is in `tools/mlog_resource_scheduler.py`. `ResourceRequest` contains `task_id`, `principal`, `resource_type`, `resource_id`, `operation`, `priority`, `timeout`, and `cancellation_token`, along with per-resource capacity, wait-queue limits, and lease-duration configuration.

Scheduling state is stored in a local SQLite WAL file in the workspace. SQLite transactions are used only for queueing, granting, renewing, and releasing; computation and external calls run outside transactions. Different MCP processes on the host share the same database, so simulation capacity and same-world mutual exclusion remain effective with multiple process replicas. Active leases are renewed periodically and reclaimed after expiry if a process exits unexpectedly. Lease expiry is an upper bound for recovery; it does not mean old work has been forcibly terminated. The tool's own timeout still controls caller timeout.

| Domain | resource_type / resource_id | Operation / capacity | Wait queue | Timeout / rejection |
| --- | --- | --- | ---: | --- |
| Static pool | `static_pool / host` | shared read, capacity `min(4, CPU)` | 32 | 90 seconds; explicitly reject when full |
| Simulation pool | `simulation_pool / host` | exclusive, capacity 1 | 8 | 90-second wait; distinguish full-queue and wait-timeout errors |
| Artifact | `artifact / normalized target-or-ref` | reads may share; writes to the same target are exclusive | 32 / resource | 30 seconds; do not bypass existing tool-level conflict protection |
| Knowledge | `knowledge / canonical DB path` | shared reads for queries, up to 4; exclusive write for builds | 8 | 30 seconds for queries; rebuilds queue for 120 seconds |
| World Runtime | `world / canonical workspace root` | same-world reads may share; writes are exclusive; only one confirmed instance in this phase | 16 | 90 seconds; do not allow parallelism across instances before verification |
| Task State | `task_state / canonical store directory` | exclusive for short writes | 64 | 10 seconds; do not begin file modification after a timeout |
| Unrecognized handler | `legacy / host` | exclusive, capacity 1 | 32 | 90 seconds; preserve conservative behavior for unknown extensions |

Requests for multiple resources acquire them in `(resource_type, resource_id, operation)` order and release them in reverse order. Leases are managed uniformly with `with scheduler.hold(...)`; exceptions and cancellation release them in `finally`. The queue selects by priority first, then by the principal's current active lease count, the resource's most recent service time, and enqueue time; the latter two let principals with existing backlog take turns. On JSON-RPC `notifications/cancelled`, the simulator terminates its worker; other Python computations release resources when the handler finishes.

## Section Three: Metrics

For each resource, the scheduler records cumulative `resource_wait_seconds`, `resource_hold_seconds`, current `resource_queue_depth`, peak queue depth, maximum wait/hold time, and active lease count. The authenticated `/health` responses on both HTTP transports include a resource snapshot; no MCP tools or existing tool parameters are added or changed. Scheduler SQLite uses WAL and `synchronous=NORMAL`, and stores only lease state that can expire and be recovered; computation and external calls are outside transactions.

## Section Four: Implementation order

1. Establish the resource table and scheduler unit tests: contention on the same resource, parallelism across different resources, cross-process capacity, queue limits, timeout, cancellation, and release after exceptions.
2. Make Core / Profile HTTP share the SQLite scheduler. Keep ACL and RPM checks first; remove broad handler locks and route unreviewed tools through the legacy domain initially.
3. Change World HTTP replies to an explicit sink and remove global stdout redirection; enforce same-world mutual exclusion across processes while retaining in-game veto and control leases.
4. Route static analysis, compilation, simulation, KB, Artifact, and Task State by actual side effects; build KB into a temporary DB and then atomically replace it.
5. Run concurrency regression and the same workload as Phase 2.0; report resource wait, hold, queue depth, and success/rejection categories.

## Section Five: Risks and items still to verify

- SQLite WAL depends on reliable locking semantics from a local file system; `MLOG_RESOURCE_DB` on a shared network drive is unsupported. Process leases cannot prevent a live zombie process from continuing past lease expiry; heartbeat is necessary to avoid accidental lease reclamation.
- Resource fairness uses the MCP principal field; Core HTTP defaults to one `local` principal. Measure real multi-tenant fairness only after identity is verified through Profile/OAuth.
- Cancellation notifications use the original JSON-RPC request ID and authenticated principal. Queued requests can be cancelled; a running simulation receives a cancellation token via heartbeat and terminates its worker. Other non-interruptible Python computations are not forcibly killed; they release resources when the handler finishes. Queue and simulation-child-process cancellation have regression coverage.
- Resource lease heartbeat renews every 0.5 seconds, with a 45-second expiry. Unexpected host exit allows lease reclamation; if the OS suspends a process beyond expiry and later resumes it, the old process has no fencing token to prevent it from continuing. This is a risk of the SQLite lease model. Suspension/resumption of a real-world daemon still needs fencing or stronger OS-level process mutual exclusion.
- Simulation remains single-slot; Phase 2.1 does not increase its capacity.
- Same-world writes are conservatively serialized; this workspace currently has one managed world. Before supporting parallel worlds, separate instance ID, data directory, daemon PID, and cache.
- True cross-process CAS for Job Queue JSON is deferred to Phase 2.2; do not mistake SQLite scheduler leases for job-state transactions.

## Acceptance status

- All 14 scheduler contract tests passed: same-resource mutual exclusion, parallelism across resources, deadlock-free multi-resource readers, principal rotation, shared reads / exclusive writes, queue capacity and timeout, cancellation while waiting, cancellation scoped to a principal, release after exceptions, shared capacity across two processes, lease reclamation after a crash, MCP knowledge fallback routing, Artifact path read/write coordination, and KB build waiting for a query read lease.
- All 60 HTTP MCP regression tests passed, covering ACL / RPM, parallel static calls, simulation queueing, notifications, and cancellation of simulation child processes.
- Full `python -X utf8 gate.py --full`: 71/72 PASS, 1 `differential` SKIP (child skipped), 0 FAIL, 0 WARN; 585.4 seconds total. Performance data and the reason for the SKIP are in the [Phase 2.1 performance comparison and risk report](Phase2.1%E6%80%A7%E8%83%BD%E5%AF%B9%E6%AF%94%E4%B8%8E%E9%A3%8E%E9%99%A9%E6%8A%A5%E5%91%8A.md).
- P95 for 16-way static requests fell from 1.454 seconds to 0.937 seconds; all 6 simulation requests completed in the queue, with simulation capacity still at one slot. Mixed-workload throughput at 4 and 8 was close to baseline. The total 16-way window was longer because all simulations completed, so it cannot be compared directly with baseline throughput where 3 simulations were rejected. Single- and two-way samples showed higher lease overhead, recorded as a performance risk.
