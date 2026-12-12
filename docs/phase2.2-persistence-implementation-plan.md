# Phase 2.2 Persistence Implementation Plan

Status: Phase 2.2-A Revision 1 is frozen; B0 has been committed; B1 Task State CAS has been implemented and passed targeted regression, and is awaiting a separate commit and review. B1 migrates Task State only; it does not migrate Job / Chat or change the Scheduler scheduling algorithm.

## 1. Goals and baseline

Replace cross-process contention on JSON-file Job / Task / Chat state with transactions, revision CAS, idempotency, and event records in the Workflow DB; keep the Scheduler DB hot path independent; establish verifiable Artifact references and a long-term Experiment / TestRun loop; build knowledge retrieval and code-symbol retrieval separately.

Phase 2.1 reference data: mixed-workload throughput at 4/8 ways was 0.333/0.656 req/s; 16-way lightweight-request P95 was 0.937s; single-slot simulation P95 was 24.700s (all completed after queueing). Scheduler maximum wait/hold, queue depth, and resource snapshots are in the [Phase 2.1 performance comparison and risk report](Phase2.1%E6%80%A7%E8%83%BD%E5%AF%B9%E6%AF%94%E4%B8%8E%E9%A3%8E%E9%99%A9%E6%8A%A5%E5%91%8A.md). Do not conflate different workloads or simulator time with database performance. Each database phase must use the same inputs, repeated rounds, and metric definitions, and report both database transaction latency and end-to-end MCP latency.

## 2. Phased scope and dependencies

### Phase 2.2-B0: Schema / DB foundation

Deliver: one Workflow DB configuration path, schema migration runner / immutable checksum rules, connection factory (`foreign_keys=ON`, busy timeout, WAL validation), SQLite Backup API backup/restore, health/status command, and read-only schema inspection. Create a new Workflow DB ledger; do not migrate Job / Task / Chat or touch the Scheduler DB, Knowledge DB, or Repository Index DB. Design Scheduler DB schema-version governance separately; do not use B0 to change the scheduling core. KB schema/build publishing belongs in B6.

Workflow DB version rules: `schema_migrations(version, applied_at, checksum)` is the sole authority; the checksum is SHA-256 of the migration's UTF-8 content after normalizing line endings to LF; `PRAGMA user_version = MAX(version)` is a mirror updated in the same transaction. If versions or checksums disagree, refuse to start migration; do not automatically drop tables, downgrade, or repair the ledger. Published migrations are immutable; append a new version instead. The runner may be reused by later databases; B0 applies it only to the Workflow DB.

Acceptance: create an empty DB; run upgrades repeatedly; reject migration-checksum drift; initialize concurrently from two independent processes; fail closed when the ledger and `user_version` disagree; verify foreign keys, connection cleanup, and matching backup/restore summaries; fail health checks on invalid paths; refuse to report health if WAL is unsupported or the file system is unverified. Use temporary file databases for all of this; do not create or migrate the repository-default `out/workflow.sqlite3`.

Benefit: later features share a reliable schema/transaction foundation. Risk: a wrong default DB path or processes configured to different files can create split-brain state; record the resolved path at startup and health-check path/identity.

### Phase 2.2-B1: Task State CAS (minimum consistency slice)

Implement `tasks` / `task_events` / `task_imports`, revision CAS, validation of the old Task schema, and the complete `source_sha256`. Preserve the `task_id` and `resume` response protocol; use the existing taskstate facade so callers do not access the storage structure directly. See the [Phase 2.2-B1 Task State CAS delivery report](Phase%202.2-B1%20Task%20State%20CAS%20%E4%BA%A4%E4%BB%98%E6%8A%A5%E5%91%8A.md) for implementation details and evidence.

Each state change in `begin` / `record` / `note` / `resume(source=...)` performs compare-and-swap against the expected revision and appends an event in one short transaction; a CAS failure must not write an event. A trigger protects the Task event table as append-only. `clear` performs logical archival only and preserves events. A barrier test with two independent processes must yield one success and one conflict, with only the winner's state and event in the database.

Migration is explicitly triggered by `python tools/taskstate.py migrate-json`; before migration, stop Task State writers and make the processes share the same `MLOG_WORKFLOW_DB`. The migration creates a validation-summary snapshot of old JSON, then imports Task and `legacy_import` event in one DB transaction. The application treats the original JSON and snapshot as read-only; if the transaction fails, the original directory remains unchanged, the verified snapshot is retained, and all imported rows roll back. If unimported JSON is detected, starting in forced SQLite mode must be refused.

Benefit: validate Workflow DB CAS semantics first; task state is small and has lower migration risk. Depends on B0. Risk: the current Task store lease uses a canonical path, and old/new store configurations could write in parallel in the future; migration requires a single writer.

### Phase 2.2-B2: Atomic Job Queue claim / execution recovery

Add `jobs`, `job_attempts`, execution records, `idempotency_key`, `attempt_count`, claim owner/expiry, and `claim_epoch`. The Job Claim Epoch is managed by the Workflow DB and increments atomically on every new claim. The Scheduler Resource Fencing Generation is a separate token, persisted monotonically by a new Scheduler DB `resource_generations` table and stored in the active write-lease record; the two tokens are not interchangeable. Implement deduplicated creation, queue claiming with `BEGIN IMMEDIATE`, claim renewal, cancellation, retry, and terminal-state CAS transitions. Worker execution and provider requests must run outside transactions.

States must include at least `queued`, `claimed`, `running`, `retry_wait`, `recovery_pending`, `unknown_outcome`, and terminal states. A claimed attempt known not to have made an external call can enter `retry_wait`; if a running worker is lost and the external outcome is unknown, enter `recovery_pending`; if reconciliation still cannot determine the outcome, enter `unknown_outcome` and prohibit automatic retry. Write `done` only after external success is confirmed; enter `retry_wait` only when safe retry is proven or the provider supports a stable idempotency key. B2 only establishes and verifies persistence and propagation of Resource Fencing Generation; receiver-side validation in the World Runtime remains B7. Until end-to-end validation, do not allow automatic retry of world writes after lease expiry.

At-least-once attempts are the realistic boundary. If the provider does not support lookup or idempotency, an external generation that occurred before local recording cannot be guaranteed exactly once. On startup, never unconditionally move every running/claimed task back to queued. Validate every state transition against the Job Claim Epoch; the execution endpoint must independently validate Resource Fencing Generation for resource writes.

Acceptance: two independent processes competing for the same queue guarantee only one valid claim per job; Job Claim Epoch increases monotonically for each claim, and a worker with an old epoch cannot submit Job state; Scheduler Resource Fencing Generation persists across lease release/expiry and increases monotonically on the next write grant. Test and record the two tokens separately; never use resource generation as a substitute for Job CAS. B7 additionally verifies rejection of an old resource token at the World mutation receiver and races between expired active leases and new grants. Inject crashes after claim, before the call, after external success / before local commit, and after completion commit; verify `unknown_outcome` is not automatically executed again.

### Phase 2.2-B3: Chat metadata and append-only messages

Add `chats` / `chat_messages`; store Chat metadata, state, revision, message sequence, and tool-call state consistency in SQLite. Append messages using a per-chat sequence and idempotency key. Store large tool outputs as Artifact references instead of rewriting the entire message array on every turn.

Before migration, identify callers of the internal JSON dict in `tools/chats.py` and provide an API facade. Define concurrency behavior: serialize appends within one chat or use optimistic conflicts; different chats can use independent transactions. Provider calls in the background must not hold a DB transaction. Preserve archive/delete semantics and ownership ACL.

Acceptance: concurrent appends lose no messages and use unique, increasing sequence numbers; retrying with the same idempotency key after a lost response does not insert a duplicate; a long conversation does not block state transitions in other conversations; tool-call/result pairs recover correctly.

### Phase 2.2-B4: Artifact metadata and content-addressed storage

First create a file-storage API: put/open/stat/verify/ref/unref/dry-run GC. Split the model into `artifact_objects` (physical objects deduplicated by digest), `artifacts` (logical assets with independent owner/kind/metadata identity), and consumer relationships `artifact_refs`. Different users/purposes may have separate logical Artifacts pointing to the same physical object; authorization always checks logical Artifact ownership / ACL.

Use unique temporary paths, hash validation, same-volume atomic rename, permission inheritance, and owner checks. Then migrate `mlog_fetch` output references and blueprint revision metadata. Store large bodies, blueprint snapshots, traces, and large logs as Artifact bytes. Keep small previews in ordinary JSON responses.

Acceptance: identical byte digests agree and are not overwritten; concurrent writers of identical content produce one complete physical object and independent logical identities; deleting one logical Artifact does not delete the referenced object for another owner; failures before DB commit leave only reclaimable orphans; a missing file or digest mismatch fails health checks; after the grace period, GC rechecks all references/retention, and a concurrent new reference prevents object deletion; check permissions on download.

### Phase 2.2-B5: Experiment / TestRun loop

Experiment stores comparable configuration definitions. Each TestRun fixes the source commit/hash, Mindcode/Mlogent/game/simulator versions, model and parameters, environment summary, start/end, result, failure category, token usage (if available), and Artifact refs. Retain each run separately; do not overwrite a previous run. Link Agent/provider/model, agent version, job/attempt/claim epoch, execution, source revision/hash, resource type/instance/generation, TestRun, Artifact refs, failure reason, tool-call counts, and token usage/cost (if safely available) into a lifecycle query chain. Knowledge Git sources continue to own claims/evidence; a Run may reference claim/evidence IDs and must not create cross-database foreign keys to the Knowledge DB.

Benefit: turn “one JSONL row” into queryable, comparable, reproducible experiment facts. Depends on Workflow and Artifact. Risk: environment snapshots may contain secrets; collection must use an allowlist / redaction.

### Phase 2.2-B6: Knowledge / code index governance (four independent acceptance tracks)

Unifying the two `kb.py` files does not mean MCP retrieval has been upgraded. Accept each track separately:

1. **Knowledge DB build**: unify the core/CLI/publish flow of both `kb.py` copies; freeze the knowledge corpus; record schema/chunker/model/source revision; build in staging and support rollback.
2. **Dense/FTS hybrid retrieval**: apply the same scope condition to both dense and FTS candidates before ranking and limit; use an independent knowledge golden set to measure Hit@1/Hit@6 and candidate contamination.
3. **External MCP knowledge query**: current `mlog_kb` uses lexical retrieval in `tools/kb_grep.py`, not the Dense+FTS service in `kb.py`. Define its knowledge scope, data source, ranking, response/citation format, and golden set independently; evaluate reuse or replacement before changing MCP routing.
4. **Code-symbol retrieval**: create a new Repository Index DB, start with Python AST, then add Mindcode/mlog locations according to parser capability; keep it in a separate DB and test set from domain knowledge retrieval.

Acceptance: repeated builds produce matching manifests and statistics; the old DB remains queryable when publishing fails; scope filtering happens before FTS truncation; report `Hit@1/Hit@6` against three independent golden sets for Knowledge, MCP lexical, and Code; verify symbol locations against file, name, and line number.

### Phase 2.2-B7: World Fencing integration

First define the Scheduler Resource Fencing Generation, active-lease/expiry validation, and worker owner/cancellation contract; then update the scheduler to issue resource generations. Workflow Job commits separately use Job Claim Epoch + claim owner for CAS. Finally, update the World adapter / game-side executor to accept the resource generation and check at the mutation linearization point that it is still the current generation and its corresponding lease is still valid. If the execution endpoint cannot atomically validate the resource token with the world mutation, explicitly downgrade or prohibit automatic retries of dangerous writes.

This is a separate high-risk stage and must not be combined with JSON-to-DB migration as one large change. Acceptance must include pausing an old worker beyond lease expiry, granting a new token, and resuming the old worker; the World receiver must reject the old write. Also check cancellation, renew/release races, and restart recovery.

## 3. JSON data migration steps

Use a separate command and version for each data type; never experiment in place on production data.

1. **Read-only inventory**: inspect source directories and record counts and byte sizes by type, minimum/maximum update times, malformed JSON count, duplicate IDs, and state frequencies. Produce a migration manifest; summarize sensitive fields only and do not output passwords or message bodies.
2. **Freeze / backup**: stop all old writers; copy the data to a controlled snapshot and record relative file path, SHA-256, size, and timestamp; separately back up the Scheduler DB with the SQLite Backup API (do not migrate it).
3. **Dry run**: run all validation and idempotent import into a temporary target DB. Keep source JSON read-only. Repeating the same migration key must not add rows or change hashes.
4. **Validate**: reconcile file count / valid-entry count, every stable ID, state/status frequencies, time ranges, Job/Task/Chat references, content digests, revision/event correspondence, and Artifact refs. Put bad records in an explicit quarantine report; never silently skip them.
5. **Cut over**: use maintenance mode to ensure old writers have stopped, then atomically replace the configuration/service version with one DB writer. Do not run uncoordinated dual writes to JSON and SQLite. Record the cutover timestamp and DB backup.
6. **Observe**: read-only reconcile the old snapshot against the new DB/API; verify queue claims, task CAS, chat appends, and fetch/revision read-back. On failure, execute the rollback procedure immediately.
7. **Retire**: after the agreed observation window and a recovery drill, move old JSON into a read-only archive directory / backup; do not delete it. Evaluate cleanup only after setting privacy retention rules.

### Migration by data type

| Data | Stable import key | Migration notes |
| --- | --- | --- |
| Task | Original `task_id` | Map old JSON content to state JSON; convert old history to events and preserve the source hash field; quarantine and report the same ID with different revisions instead of guessing a winner |
| Job | Original `id` + attempt | Preserve original state, request content hash, resumed marker, and attempts; initially import running/claimed as `recovery_pending` / uncertain, classify by provider retryability, and only then queue |
| Chat | Original `id` + message order | Split the array into increasing sequence numbers; preserve tool call id/role/args/result; if duplicate messages cannot be determined, import them as-is and attach the migration source index |
| Artifact revisions | Original revision ID or bytes digest first | Decode the old `before_blueprint` Base64 and verify its original SHA-256 before writing it as a content object; migration metadata must not overwrite the revision file source |
| Benchmark JSONL | New run_id; preserve every line and source line number | Report malformed trailing lines in quarantine; do not treat historical records as recomputable data |
| Cache | Do not migrate | Let it expire naturally or clear it; a cache hit must not become a task recovery source |

## 4. Rollback plan

- Run destructive tests for any migration only against temporary copies and temporary DBs. Keep a consistent snapshot and hashes before migration.
- Failure before cutover: delete the temporary DB; old JSON remains unchanged as the sole authority.
- After cutover but before accepting any new writes: stop the service, restore JSON configuration / the old service version and source snapshot, and verify restored IDs/counts before reopening the service.
- After cutover with new writes: do not simply switch back to old JSON. Stop writes and reverse-export to a new archive using version/event evidence; complete conflict checks and integrity reconciliation. Switch back only if every increment can be represented and verified. If reverse export is incomplete, keep the DB and continue repair without discarding new state.
- Align Artifact DB and file-system rollback to the same recovery point; restoring only the DB or cleaning files separately can leave dangling references / orphan objects.
- KB and Repository Index are rebuildable projections: publish through staging + manifest + old DB backup; on any validation failure, restore the previous manifest/database before serving requests.

## 5. Test and acceptance matrix

All new tests should use temporary directories, temporary SQLite databases, and independent processes. Strictly distinguish PASS / FAIL / SKIP (a SKIP must say which real dependency is missing); do not count SKIP as PASS.

| Dimension | Matrix / metrics | Acceptance criteria |
| --- | --- | --- |
| State CAS | 1/2/8/16/32 writers; start barrier at the same revision; success, conflict, retry | Only one commit succeeds for a revision; no overwrite; conflicts are observable; state and event are atomic |
| Job claim / two fencing types | Multiple processes compete for the same job/queue; resource lease grant/release/expiry/regrant; pause and resume an old worker | Job Claim Epoch increases monotonically per Job in the Workflow DB; Resource Fencing Generation increases monotonically per resource instance in the Scheduler DB; deleting/releasing a lease row does not reset the generation; stale worker Job commits are rejected; resource writes are rejected at the relevant receiver validation stage |
| Job outcome recovery | Crash injection before/after claim, before external call, after external success, and before/after local commit | If no external call was made, safely enter `retry_wait`; if the outcome is uncertain, first enter `recovery_pending`; if reconciliation cannot resolve it, enter `unknown_outcome` without automatic retry; confirmed success transitions to `done` |
| Idempotency | Replay create, provider callback/commit, and chat append requests | The same key returns the same logical result without creating another copy; do not claim provider exactly-once unless the provider contract supports it |
| Crash recovery | Exit after claim, before/after external call, before/after Artifact rename, before/after DB commit, and during checkpoint | Every crash point results in an explainable state, a recoverable reference, or an explicit uncertain state; no silent loss |
| SQLite | Mixed writers/readers, busy timeout, WAL growth/checkpoint, backup/restore, migration replay | No deadlock or corruption; classify transaction errors; backup/restore digest and row counts match; report transaction duration percentiles |
| Chat | Multi-process append within/across chats, duplicate requests, long tool output | No lost or duplicated sequence order; a long conversation does not lock other work; Artifact references are complete |
| Artifact | Concurrent same digest, multiple owners/logical Artifacts, deletion of one reference, bad hash, missing file, permissions, GC/ref race | Deduplicate physical `artifact_objects` while keeping logical `artifacts` independent; deleting one logical item does not affect other references; GC rechecks refs/retention before deletion; reject unauthorized access and make errors/orphans detectable and repairable |
| Knowledge DB build | Compare corpus/manifest from two historical builders; staging publication and rollback | One build entry point; record schema/model/corpus revision; old DB remains queryable if publication fails |
| Dense/FTS retrieval | Knowledge golden set; `Hit@1`, `Hit@6`; scope contamination; reads concurrent with index rebuild | Dense and FTS use the same scope; apply FTS filtering before limit; results are reproducible by manifest |
| MCP `mlog_kb` | External tool requests through `tools/kb_grep.py`, independent Knowledge test set and output protocol | Define lexical data scope/ranking/citations; do not treat an internal kb.py CLI score as acceptance of MCP behavior |
| Repository symbols | Independent location examples for Python AST and supported Mindcode/mlog; file/symbol/line | Report precision/recall against the corpus; explicitly mark files with unsupported parsers as unknown; do not invent call edges |
| MCP external effects | Reuse a Phase 2.1 equivalent workload, especially lightweight requests vs. single-slot simulation | Report lightweight-request P95, Scheduler wait, and simulation completion time separately; no tool API changes or incorrect World concurrency |

Use the Phase 2.1 report and a new same-machine baseline to set performance thresholds. First repeat the Phase 2.1 workload and estimate variance, then define an allowed regression limit; do not invent a strict threshold from a single run. Fully report lock wait, transaction P50/P95/P99, queue depth, CAS conflicts, failure rate, and fairness by user. For `1/2/8/16/32`-way state updates, distinguish pure database updates from end-to-end MCP.

## 6. Risk register

| Risk | Impact | Mitigation / acceptance |
| --- | --- | --- |
| Workflow DB and Scheduler DB configured to different host/path | Split concurrency control from business identity state | Report resolved path, host ID, and schema revision in startup health; prohibit network WAL |
| Single-writer lock wait increases | Workflow write latency and scheduler P95 degrade | Short transactions, classify busy errors, separate reads/writes, apply backpressure; reuse Phase 2.1 mixed workload for non-regression |
| Provider external side effects cannot be exactly-once | Retried generation, charges, or world writes may happen twice | Stable idempotency keys, reconcile callbacks, use `unknown_outcome`; do not claim exactly-once |
| JSON dual-write contention / rollback loses post-cutover increments | Silent state loss | Stop writes during maintenance, ensure one writer, keep event log, verify reverse export; if unsupported, continue DB repair |
| SQLite DB and file artifacts are not atomic together | Empty references or orphan files | Write content before references; use manifest; scheduled reconciliation and grace GC |
| Fencing checked only in MCP | Old process still writes to the real world | World mutation receiver validates a monotonic token; otherwise retain high-risk restrictions |
| KB builder entry points drift | Different corpus/filtering or accidental staging publication | One importable core plus one build CLI/publish flow; manifest and golden retrieval |
| Indexed content exposes source, secrets, or temporary files | Unauthorized retrieval or wrong answers | Allowlist Git-tracked paths, secret scan/excludes; separate Knowledge / Code DBs |
| Events/messages grow without limit | Disk and backups expand | Store large bodies as Artifacts; define retention/archive/compaction; do not delete audit-required state |
| Legacy state migration is ambiguous | Incorrect recovery or repeated execution | Quarantine, classify provider outcomes, produce human-reviewable reports; never silently choose a winner by file timestamp |

## 7. Minimum delivery scope and suggested order

The minimum production delivery for Phase 2.2 should first complete **B0 + B1 + B2**: schema/migration/backup foundation, cross-process Task CAS, atomic Job claim/retry/recovery, and Workflow terminal-state CAS through Job Claim Epoch. B2 also persists Scheduler Resource Fencing Generation, but receiver-side fencing for the real world belongs to B7; until B7 passes end-to-end, do not automatically recover/retry real-world writes after lease expiry. Chat, Experiment, Artifact metadata, and code indexing follow in stages.

Recommended order:

1. B0: migration foundation and working-copy backups; verify that migrations can be replayed and recovery can be reconciled.
2. B1: Task CAS; verify cross-process compare-and-swap.
3. B2: Job claim, idempotency, recoverable state, and Workflow fencing; verify unique claims across processes and rejection of stale worker commits.
4. B3: split Chat metadata from append-only messages; verify recovery and concurrent appends.
5. B4: Artifact content addressing / ref / GC / reconciliation; connect blueprint revisions and persistent fetch results.
6. B5: close the Experiment/TestRun record loop; import a copy of existing benchmark history to verify comparability.
7. B6: accept four tracks separately: Knowledge DB build, Dense/FTS hybrid, MCP lexical `mlog_kb`, and Repository Index/Python AST. Work within this phase may run in parallel, but report each track separately.
8. B7: develop end-to-end World adapter fencing in parallel with B3–B6 work that does not depend on it; **only** after the latest Resource Fencing Generation is verified at the actual World mutation receiver may real-world writes be automatically recovered/retried after lease expiry.

This order uses Task CAS to validate the database primitive, then addresses cross-process Job claims and uncertain external outcomes. Chat and Artifacts depend on schema/ownership; Experiment depends on stable Artifacts. Index governance and B7 development can proceed alongside unrelated stages, but require separate reviews. Give each item its own commit and report; avoid migrating all user state at once.

## 8. Phase 2.2-A Revision 1 review conclusions

| Review item | Revision 1 status |
| --- | --- |
| Architecture direction, data ownership, Scheduler / Workflow separation | Accepted; retain the decision |
| Job state machine | Added `retry_wait`, `recovery_pending`, and `unknown_outcome` semantics and a prohibition on blind retries |
| Fencing | Split into Workflow Job Claim Epoch and Scheduler Resource Fencing Generation; the latter remains monotonic across lease deletion |
| Artifact data model | Split into deduplicated physical objects, logical Artifacts, and consumer refs; added a protection period and second GC check |
| Schema version governance | All SQLite DBs use a migration ledger + `user_version` mirror and checksum fail-closed rules |
| Knowledge / MCP / Code retrieval | Split into DB build, Dense/FTS, MCP lexical, and code-symbol acceptance tracks |
| B0 status | Complete; see the [Phase 2.2-B0 database infrastructure delivery report](Phase%202.2-B0%20%E6%95%B0%E6%8D%AE%E5%BA%93%E5%9F%BA%E7%A1%80%E8%AE%BE%E6%96%BD%E4%BA%A4%E4%BB%98%E6%8A%A5%E5%91%8A.md). It established Workflow DB infrastructure only, passed acceptance using temporary databases, and did not migrate or touch production data |
