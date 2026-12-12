# Mlogent Database Architecture and Data Boundaries

Status: Phase 2.2-A Revision 1 is frozen. Phase 2.2-B0 has implemented the Workflow DB infrastructure (`c9b3034`); the Task/Job/Chat business schemas and migrations, Repository Index DB, and fencing remain proposed designs for later stages. See the existing database current-state audit report (数据库现状审计报告.md) for the current-state audit.

## 1. Goals and Design Principles

1. Git continues to hold source code, knowledge documents, structured game data, rules, and reviewable evidence; SQLite is used only for state databases with clear ownership or rebuildable query projections.
2. Keep the Scheduler DB lightweight, with short transactions on the resource-lease critical path. The Workflow DB stores business lifecycles such as Job/Task/Chat/Experiment; the two databases do not use cross-database transactions.
3. Use transactions and CAS for small consistency-critical state; append-only events for process history; and content-addressed file storage for large bodies, logs, and immutable artifacts.
4. “A lease has been granted” and “an old worker cannot commit a side effect” are different guarantees. Fencing must validate the token at the write receiver.
5. All databases need the same schema-version management contract, replayable migrations, clear backup/recovery ownership, and health checks; the Scheduler DB is included in this governance.

## 2. Data Authority, Boundaries, and Lifecycles

| Data domain | Sole authority / recommended location | Rebuildable | Transaction requirements | Lifecycle and permission boundaries |
| --- | --- | --- | --- | --- |
| Source code, tools, tests, documentation | Git worktree/commit | No; Git is the source | N/A | Follow code review, branch, and release workflows; do not retain these only in an index database |
| Mindustry knowledge articles, `00-data`, claims/evidence | Git under `knowledge/` | No | Atomic Git commit; validate structured writes with a gate | Source of truth for domain facts, sources, and verification levels; the database is only a projection |
| Knowledge DB | Local rebuild staging + published location `out/_kb/kb.sqlite3` | Yes | One-shot build transaction; versioned publication | Documents/chunks/vectors/FTS and model/build manifest; do not edit facts directly |
| Repository Index DB | New local rebuildable `out/_repoindex/index.sqlite3` | Yes | Publish atomically after a complete build | Code-structure index bound to a Git commit; do not index temporary `out/`, generated directories, or secrets |
| Scheduler DB | `out/resource-scheduler.sqlite3` or an explicitly configured local path | Leases can be rebuilt/discarded; fairness memory can be reset | Short transaction for each enqueue, grant, cancel, and release | Resource-coordination hot state only; local WAL; keep independent backup/restart semantics; no chat bodies or logs |
| Workflow DB | New `out/workflow.sqlite3` | Cannot be rebuilt from code; recoverable from archived backups | Job/Task/Chat metadata and claim/execution/TestRun state must be transactional/CAS | Source of truth for the Agent engineering lifecycle; deployment policy defines backup, migration, and recovery objectives |
| Artifact Storage | New `out/artifacts/sha256/<prefix>/<digest>` | Durable fact when it cannot be rebuilt | Atomically write the file first, then add the DB reference; reconcile orphans | Content is immutable; permissions follow owner/project ACL; GC deletes only unreferenced files past the protection period |
| Cache | `out/_cache/` | Yes | No cross-request transaction required | Opt-in, quota-limited, fully disposable; keep separate from artifacts |
| Benchmark / Experiment | Workflow DB metadata + Artifact storage for inputs, traces, and large results | Task definitions are rebuildable; run facts are not | Transaction for each TestRun, its state, and reference relationships | Never overwrite a Run with a later result; archive by retention policy rather than silently rewriting it |
| ACL / OAuth secrets and user configuration | Controlled secret/config files on the deployment host or an existing dedicated credential store | Not a business cache | Credential rotation requires controlled writes | Least privilege; do not put secrets in indexes or backup documents; not included in Workflow DB in this phase |

Most files currently under `out/` are development runtime artifacts; do not make them durable just because they share a directory. Distinguish stable schemas and durable records from temporary probes, compilation intermediates, and scenario copies.

## 3. Target Logical Architecture

```mermaid
flowchart LR
  Git[Git: 源码 / knowledge / evidence / 定义] --> KBuild[KB Builder]
  Git --> RBuild[Repository Indexer]
  KBuild --> KDB[(Knowledge DB: rebuildable)]
  RBuild --> RDB[(Repository Index DB: rebuildable)]
  MCP[MCP / HTTP / Worker] --> SDB[(Scheduler DB: leases + resource generations)]
  MCP --> WDB[(Workflow DB: agent lifecycle + jobs, tasks, executions, chats, runs)]
  WDB -->|artifact refs| AS[(Content addressed files)]
  MCP --> AS
  KDB --> MCP
  RDB --> MCP
  SDB -. Resource Fencing Generation .-> Worker[Worker / World adapter]
  WDB -. Job Claim Epoch .-> Worker
```

Scheduler, Workflow, Knowledge, and Repository Index each have separate responsibilities. **Job Claim Epoch** is managed by the Workflow DB and checks only whether a worker still owns a particular Job; **Resource Fencing Generation** is managed by the Scheduler DB and checks only whether an operation still holds write authority for a particular resource instance. Their scopes and lifecycles differ, so the values are not interchangeable. SQLite has no cross-database transactions; after a Workflow transaction commits, the filesystem Artifact rename and DB commit are still non-atomic. Use the order “write temp, verify digest, atomically rename, then commit the reference,” and recover through temporary/orphan reconciliation.

## 4. Database Responsibilities and Retrieval Boundaries

### 4.1 Knowledge DB: Domain Knowledge Retrieval Only

Git documents are authoritative. The Knowledge DB is a projection with a manifest and should record at least `schema_version`, `corpus_revision`, `built_at`, `embedding_model_id`, `embedding_dimension`, `chunker_version`, and source counts. The current implementation has only `chunks` + FTS5; migrate in stages to an explicit projection schema.

Proposed tables:

```sql
CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL,
  checksum TEXT NOT NULL);
CREATE TABLE kb_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE documents(
  document_id TEXT PRIMARY KEY, source_path TEXT NOT NULL UNIQUE,
  source_sha256 TEXT NOT NULL, game_version TEXT, source_kind TEXT NOT NULL,
  trust_level TEXT NOT NULL, verification_status TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE chunks(
  chunk_id INTEGER PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(document_id),
  ordinal INTEGER NOT NULL, start_line INTEGER, end_line INTEGER,
  heading TEXT, body TEXT NOT NULL, UNIQUE(document_id, ordinal)
);
CREATE VIRTUAL TABLE chunk_fts USING fts5(body, heading, content='chunks', content_rowid='chunk_id');
CREATE TABLE embeddings(
  chunk_id INTEGER PRIMARY KEY REFERENCES chunks(chunk_id) ON DELETE CASCADE,
  model_id TEXT NOT NULL, dimension INTEGER NOT NULL, vector BLOB NOT NULL
);
CREATE TABLE knowledge_entities(entity_id TEXT PRIMARY KEY, canonical_name TEXT NOT NULL,
  entity_type TEXT NOT NULL, game_version TEXT, aliases_json TEXT NOT NULL DEFAULT '[]');
CREATE TABLE knowledge_facts(fact_id TEXT PRIMARY KEY, entity_id TEXT REFERENCES knowledge_entities,
  predicate TEXT NOT NULL, value_json TEXT NOT NULL, unit TEXT, game_version TEXT,
  source_path TEXT NOT NULL, trust_level TEXT NOT NULL, verification_status TEXT NOT NULL);
CREATE TABLE claims(claim_id TEXT PRIMARY KEY, statement TEXT NOT NULL,
  status TEXT NOT NULL, confidence TEXT, game_version TEXT, source_path TEXT NOT NULL);
CREATE TABLE evidence_refs(evidence_id TEXT PRIMARY KEY, claim_id TEXT NOT NULL REFERENCES claims,
  source_path TEXT NOT NULL, source_sha256 TEXT, locator TEXT, evidence_kind TEXT NOT NULL);
CREATE TABLE document_relations(src_document_id TEXT NOT NULL REFERENCES documents,
  dst_document_id TEXT NOT NULL REFERENCES documents, relation TEXT NOT NULL,
  PRIMARY KEY(src_document_id, dst_document_id, relation));
CREATE INDEX facts_lookup_idx ON knowledge_facts(entity_id, predicate, game_version);
CREATE INDEX chunks_document_idx ON chunks(document_id, ordinal);
```

Facts and claims are projections of version-controlled `00-data` and `08-evidence`, never independently edited database truth. Verification statuses should be a constrained vocabulary from the current knowledge contract (e.g. verified, inferred, unverified, refuted), not a free-form confidence score. Include source path and source digest so stale projections can be detected. High precision numeric questions should use structured exact lookups before semantic retrieval.

The current FTS candidate pollution must be fixed by applying scope filters inside the FTS join before ordering/limit. Dense and sparse engines must share the same document scope, kind policy and version filters.

Knowledge DB building/retrieval and MCP `mlog_kb` queries are different components: `mlog_kb` currently uses the lexical path in `tools/kb_grep.py`, not the Dense+FTS hybrid in `kb.py`. Completing the KB builder merge does not mean MCP queries have switched or been validated. Maintain separate corpora/scopes and golden sets for Knowledge DB builds, Dense/FTS retrieval, and MCP lexical queries. Before changing MCP routing, compare result quality, latency, and response compatibility.

### 4.2 Repository Index DB: Source Structure and Engineering Documentation

There is currently no independent Repository Index DB. Do not treat `tools/kb.py` treating Python as kind=`code` as a completed code index: it has no AST symbols or call edges, and it does not make Mindcode/mlog files a locatable source corpus.

Recommended minimal schema:

```sql
CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL,
  checksum TEXT NOT NULL);
CREATE TABLE repo_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE git_revisions(revision TEXT PRIMARY KEY, indexed_at TEXT NOT NULL,
  dirty INTEGER NOT NULL, root TEXT NOT NULL);
CREATE TABLE files(file_id INTEGER PRIMARY KEY, revision TEXT NOT NULL REFERENCES git_revisions,
  path TEXT NOT NULL, language TEXT NOT NULL, sha256 TEXT NOT NULL,
  byte_length INTEGER NOT NULL, UNIQUE(revision, path));
CREATE TABLE symbols(symbol_id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL REFERENCES files,
  parent_symbol_id INTEGER REFERENCES symbols, name TEXT NOT NULL, qualified_name TEXT NOT NULL,
  kind TEXT NOT NULL, start_line INTEGER NOT NULL, end_line INTEGER NOT NULL,
  signature TEXT, UNIQUE(file_id, qualified_name, start_line));
CREATE TABLE imports(file_id INTEGER NOT NULL REFERENCES files, imported_name TEXT NOT NULL,
  local_name TEXT, start_line INTEGER NOT NULL);
CREATE TABLE call_edges(caller_symbol_id INTEGER NOT NULL REFERENCES symbols,
  callee_name TEXT NOT NULL, callee_symbol_id INTEGER REFERENCES symbols,
  start_line INTEGER NOT NULL, resolution TEXT NOT NULL);
CREATE VIRTUAL TABLE code_fts USING fts5(qualified_name, signature, body, path);
CREATE INDEX symbols_name_idx ON symbols(name);
CREATE INDEX symbols_file_line_idx ON symbols(file_id, start_line);
```

Python AST is the first supported language. For Mindcode/mlog, use the project parser, Mindcode compiler metadata, or a verifiable parser to produce locations and labels; if parsing fails, keep raw-file/line entries and mark resolution=unparsed instead of fabricating call edges with generic regular expressions. Index only Git-tracked or allowlisted source during builds; skip `out/`, `.git/`, `dist/`, vendor, temporary builds, secrets, and map/player data. Vectors are optional; names, calls, paths, line numbers, and exact FTS take priority.

### 4.3 Scheduler DB: Keep It Separate

Continue storing only resource queue/leases, principal fairness cursors, and each resource instance’s `resource_generations`. Increment generation in the same short transaction that **grants a new write lease**; releasing a lease or expiring/cleaning `resource_requests` must not delete or reset the generation. Never reuse a retired resource instance ID for a new instance; if reuse is unavoidable, the resource identity must include a new incarnation ID. Still needed: schema migration/versioning, a policy for cleaning expired principal scopes, and checkpoint/backup documentation.

Do not put business Jobs, Chats, TestRuns, or long text in the Scheduler DB. The Scheduler is the hot path on each controlled host; business-state frequency, retention, backup, and privacy boundaries differ. Combining them would save one DB but make Workflow write transactions compete with scheduler leases for SQLite’s single writer, and would couple business-history cleanup/backup failures to scheduler availability. No measured benefit or transactional-atomicity requirement offsets that cost.

Proposed additional table:

```sql
CREATE TABLE resource_generations(
  resource_type TEXT NOT NULL, resource_id TEXT NOT NULL,
  generation INTEGER NOT NULL CHECK(generation >= 0),
  PRIMARY KEY(resource_type, resource_id));
```

Add a nullable field to `resource_requests` named `generation`. It is null while queued; only an active write/exclusive lease stores the token granted to it. When granting an exclusive/write lease, use one `BEGIN IMMEDIATE` transaction to ensure the generation row exists, increment it, write the value to the active request, and return it to the worker; do not increment first and then grant a lease after a failure. Read leases do not need a write generation. Physically deleting a request does not affect the generation table. Before migration, stop/drain old scheduler operations; do not treat an old active lease without a generation as safe to keep writing. Reset a resource generation only when explicitly creating a new incarnation and changing the instance identity.

### 4.3.1 Migration Contract for All SQLite Databases

Each persistent or published SQLite database keeps its own migration ledger; `version + checksum` in that ledger is the **sole authority**, and `PRAGMA user_version` must equal `MAX(schema_migrations.version)` while serving as a fast mirror updated within the same migration transaction. Compute the checksum as SHA-256 of the migration’s UTF-8 contents with line endings normalized to LF, avoiding Windows checkout newline differences. At startup/migration, if the two versions differ, or any applied version’s checksum differs from its repository migration file, refuse to start/migrate and instruct operators to restore from a known backup or repair manually. Never automatically drop tables, downgrade, or silently recompute the ledger. Run migration DDL/DML, ledger insertion, and `user_version` update in one transaction; migration files are immutable, and corrections are appended as new versions only.

Scheduler DB, Workflow DB, Knowledge DB, and Repository Index DB all follow this protocol. The first two migrate in place and forward; rebuildable indexes remain identified by schema version plus corpus/build manifest and are published as a whole after staging passes. Non-destructively migrate Scheduler DB from current version 0 by creating the ledger/`user_version` mirror, then add `resource_generations` in separate steps; do not misrepresent old lease records as having generations. Grant a new resource only after the old lease is replaced or expired.

### 4.4 Workflow DB: Job/Task/Chat Metadata Together

Initially use local SQLite WAL for multiple processes on one host and the same reliable local filesystem; do not put WAL on SMB/NFS/network shares. WAL still has a single writer: keep transactions short and make busy waits/retries observable; do not solve lock contention by adding unlimited threads. If deployment requires cross-host writers, remote shared storage, high availability, or write concurrency beyond local SQLite’s capability, separately evaluate a database service; this phase does not presume a new service.

#### Core ER

```mermaid
erDiagram
  JOBS ||--o{ TASKS : creates
  JOBS ||--o{ JOB_ATTEMPTS : claims
  JOBS ||--o{ JOB_EVENTS : records
  AGENT_RUNS ||--o{ JOBS : submits
  JOB_ATTEMPTS ||--o{ EXECUTIONS : runs
  EXECUTIONS ||--o{ EXECUTION_RESOURCE_LEASES : uses
  EXECUTIONS ||--o{ TOOL_CALLS : invokes
  EXECUTIONS ||--o{ MODEL_CALLS : requests
  SOURCE_REVISIONS ||--o{ EXECUTIONS : identifies
  EXECUTIONS ||--o{ TEST_RUNS : validates
  EXECUTIONS ||--o{ WORKFLOW_EVIDENCE_REFS : cites
  TASKS ||--o{ TASK_EVENTS : records
  CHATS ||--o{ CHAT_MESSAGES : contains
  EXPERIMENTS ||--o{ TEST_RUNS : executes
  JOBS ||--o{ TEST_RUNS : schedules
  TEST_RUNS ||--o{ RUN_EVENTS : records
  TEST_RUNS }o--o{ ARTIFACTS : outputs
  ARTIFACT_OBJECTS ||--o{ ARTIFACTS : stores
  TASK_EVENTS }o--o{ ARTIFACTS : references
  RUN_EVENTS }o--o{ ARTIFACTS : references
```

#### Core Schema Sketch

```sql
PRAGMA foreign_keys = ON;
CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL,
  checksum TEXT NOT NULL);
CREATE TABLE agent_runs(
  agent_run_id TEXT PRIMARY KEY, principal_id TEXT NOT NULL,
  provider TEXT, model TEXT, agent_version TEXT, session_ref TEXT,
  started_at TEXT NOT NULL, ended_at TEXT, metadata_json TEXT NOT NULL DEFAULT '{}');
CREATE TABLE source_revisions(
  source_revision_id TEXT PRIMARY KEY, repository TEXT NOT NULL,
  git_commit TEXT, tree_sha256 TEXT NOT NULL, dirty INTEGER NOT NULL,
  patch_artifact_id TEXT REFERENCES artifacts(artifact_id), created_at TEXT NOT NULL);
CREATE TABLE jobs(
  job_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, agent_run_id TEXT REFERENCES agent_runs,
  queue_name TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('queued','claimed','running','retry_wait',
    'recovery_pending','unknown_outcome','done','blocked','rejected','failed','cancelled')),
  priority INTEGER NOT NULL DEFAULT 0, payload_json TEXT NOT NULL,
  idempotency_key TEXT, revision INTEGER NOT NULL DEFAULT 0 CHECK(revision >= 0),
  claim_epoch INTEGER NOT NULL DEFAULT 0 CHECK(claim_epoch >= 0),
  attempt_count INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 1,
  claim_owner TEXT, claim_until TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, available_at TEXT NOT NULL,
  last_error_json TEXT, outcome_resolution_json TEXT,
  UNIQUE(owner_id, idempotency_key));
CREATE INDEX jobs_claim_idx ON jobs(state, queue_name, priority DESC, available_at, created_at);
CREATE TABLE job_attempts(
  job_id TEXT NOT NULL REFERENCES jobs(job_id), claim_epoch INTEGER NOT NULL,
  worker_id TEXT NOT NULL, state TEXT NOT NULL,
  provider_idempotency_key TEXT, external_operation_started_at TEXT,
  external_operation_finished_at TEXT, outcome TEXT, error_json TEXT,
  claimed_at TEXT NOT NULL, finished_at TEXT,
  PRIMARY KEY(job_id, claim_epoch));
CREATE TABLE job_events(
  event_id INTEGER PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(job_id),
  revision INTEGER NOT NULL, claim_epoch INTEGER, event_type TEXT NOT NULL,
  actor_id TEXT NOT NULL, event_json TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(job_id, revision));
CREATE TABLE tasks(
  task_id TEXT PRIMARY KEY, job_id TEXT REFERENCES jobs(job_id), owner_id TEXT NOT NULL,
  state TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0 CHECK(revision >= 0),
  source_sha256 TEXT, target_version TEXT, state_json TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE task_events(
  event_id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(task_id),
  revision INTEGER NOT NULL, event_type TEXT NOT NULL, actor_id TEXT NOT NULL,
  event_json TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(task_id, revision));
CREATE TABLE executions(
  execution_id TEXT PRIMARY KEY, job_id TEXT REFERENCES jobs(job_id),
  claim_epoch INTEGER, task_id TEXT REFERENCES tasks(task_id),
  agent_run_id TEXT REFERENCES agent_runs,
  source_revision_id TEXT REFERENCES source_revisions(source_revision_id),
  operation TEXT NOT NULL, state TEXT NOT NULL, input_json TEXT NOT NULL,
  result_json TEXT, failure_json TEXT, started_at TEXT NOT NULL, finished_at TEXT,
  FOREIGN KEY(job_id, claim_epoch) REFERENCES job_attempts(job_id, claim_epoch));
CREATE TABLE tool_calls(
  tool_call_id TEXT PRIMARY KEY, execution_id TEXT NOT NULL REFERENCES executions(execution_id),
  sequence INTEGER NOT NULL, tool_name TEXT NOT NULL, arguments_sha256 TEXT,
  arguments_artifact_id TEXT REFERENCES artifacts(artifact_id),
  result_artifact_id TEXT REFERENCES artifacts(artifact_id),
  outcome TEXT NOT NULL, error_class TEXT, latency_ms REAL,
  started_at TEXT NOT NULL, finished_at TEXT,
  UNIQUE(execution_id, sequence));
CREATE TABLE model_calls(
  model_call_id TEXT PRIMARY KEY, execution_id TEXT NOT NULL REFERENCES executions(execution_id),
  sequence INTEGER NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
  input_tokens INTEGER, output_tokens INTEGER, cached_tokens INTEGER,
  token_source TEXT, estimated_cost REAL, currency TEXT,
  outcome TEXT NOT NULL, latency_ms REAL,
  request_artifact_id TEXT REFERENCES artifacts(artifact_id),
  response_artifact_id TEXT REFERENCES artifacts(artifact_id),
  started_at TEXT NOT NULL, finished_at TEXT,
  UNIQUE(execution_id, sequence));
CREATE TABLE execution_resource_leases(
  execution_id TEXT NOT NULL REFERENCES executions(execution_id),
  resource_type TEXT NOT NULL, resource_id TEXT NOT NULL,
  resource_generation INTEGER NOT NULL, operation TEXT NOT NULL,
  granted_at TEXT NOT NULL, released_at TEXT, outcome TEXT,
  PRIMARY KEY(execution_id, resource_type, resource_id, resource_generation));
CREATE TABLE chats(
  chat_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, title TEXT NOT NULL,
  state TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
  next_message_seq INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived_at TEXT);
CREATE TABLE chat_messages(
  chat_id TEXT NOT NULL REFERENCES chats(chat_id), sequence INTEGER NOT NULL,
  role TEXT NOT NULL, content_artifact_id TEXT REFERENCES artifacts(artifact_id),
  body_text TEXT, metadata_json TEXT NOT NULL DEFAULT '{}',
  idempotency_key TEXT, created_at TEXT NOT NULL,
  PRIMARY KEY(chat_id, sequence), UNIQUE(chat_id, idempotency_key),
  CHECK((content_artifact_id IS NOT NULL) OR (body_text IS NOT NULL)));
CREATE TABLE experiments(
  experiment_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, name TEXT NOT NULL,
  definition_json TEXT NOT NULL, source_revision TEXT, toolchain_json TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE test_runs(
  run_id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL REFERENCES experiments,
  job_id TEXT REFERENCES jobs(job_id), task_id TEXT REFERENCES tasks(task_id),
  execution_id TEXT REFERENCES executions(execution_id),
  state TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
  input_artifact_id TEXT REFERENCES artifacts(artifact_id), source_revision TEXT, toolchain_json TEXT NOT NULL,
  environment_json TEXT NOT NULL, result_json TEXT, failure_json TEXT,
  started_at TEXT, finished_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE run_events(
  event_id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES test_runs(run_id),
  sequence INTEGER NOT NULL, event_type TEXT NOT NULL, event_json TEXT NOT NULL,
  created_at TEXT NOT NULL, UNIQUE(run_id, sequence));
CREATE TABLE artifact_objects(
  object_digest TEXT PRIMARY KEY, storage_key TEXT NOT NULL UNIQUE,
  byte_length INTEGER NOT NULL CHECK(byte_length >= 0), media_type TEXT NOT NULL,
  created_at TEXT NOT NULL, verified_at TEXT, delete_after TEXT,
  lifecycle_state TEXT NOT NULL DEFAULT 'active'
    CHECK(lifecycle_state IN ('active','deleting')));
CREATE TABLE artifacts(
  artifact_id TEXT PRIMARY KEY,
  object_digest TEXT NOT NULL REFERENCES artifact_objects(object_digest),
  owner_id TEXT NOT NULL, artifact_kind TEXT NOT NULL,
  metadata_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL,
  retained_until TEXT);
CREATE TABLE artifact_refs(
  artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
  owner_kind TEXT NOT NULL, owner_id TEXT NOT NULL, relation TEXT NOT NULL,
  PRIMARY KEY(artifact_id, owner_kind, owner_id, relation));
CREATE TRIGGER artifacts_require_active_object
BEFORE INSERT ON artifacts
WHEN (SELECT lifecycle_state FROM artifact_objects
      WHERE object_digest=NEW.object_digest) IS NOT 'active'
BEGIN
  SELECT RAISE(ABORT, 'artifact object is being collected');
END;
CREATE TABLE workflow_evidence_refs(
  evidence_ref_id INTEGER PRIMARY KEY, owner_kind TEXT NOT NULL, owner_id TEXT NOT NULL,
  source_id TEXT NOT NULL, source_path TEXT NOT NULL, source_sha256 TEXT,
  locator TEXT, relation TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX task_events_task_idx ON task_events(task_id, revision);
CREATE INDEX job_events_job_idx ON job_events(job_id, revision);
CREATE INDEX runs_experiment_idx ON test_runs(experiment_id, created_at);
CREATE INDEX artifacts_object_idx ON artifacts(object_digest);
CREATE INDEX artifacts_owner_idx ON artifacts(owner_id, artifact_kind, created_at);
CREATE INDEX job_attempts_worker_idx ON job_attempts(worker_id, state, claimed_at);
CREATE INDEX executions_revision_idx ON executions(source_revision_id, started_at);
CREATE INDEX tool_calls_exec_idx ON tool_calls(execution_id, sequence);
CREATE INDEX model_calls_exec_idx ON model_calls(execution_id, sequence);
CREATE INDEX evidence_owner_idx ON workflow_evidence_refs(owner_kind, owner_id);
```

Schema is a proposal: production implementation should use migrations rather than run this draft verbatim. Foreign-key target tables such as `artifacts` may be declared earlier in the migration even though the sketch groups tables by topic. IDs use stable UUID/ULID or existing IDs; timestamps should be UTC ISO-8601; validate state-machine edges in code and optionally via DB triggers/check tables after the transition matrix is captured. The two fencing values deliberately do not share a column: `jobs.claim_epoch` is Workflow-owned per Job, while `execution_resource_leases.resource_generation` records a Scheduler-owned generation for a resource instance.

#### Job Recovery State Machine

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> claimed: worker claim / claim_epoch++
  claimed --> running: execution begins
  claimed --> retry_wait: expired before external call
  running --> done: outcome confirmed and CAS commit
  running --> recovery_pending: worker lost / result uncertain
  recovery_pending --> done: external system confirms success
  recovery_pending --> retry_wait: proven safe or idempotent replay
  recovery_pending --> unknown_outcome: cannot reconcile safely
  retry_wait --> queued: retry time reached
  unknown_outcome --> done: reconciled success
  unknown_outcome --> retry_wait: retry proven safe
  claimed --> cancelled: cancelled before effect
  running --> cancelled: cancellation confirmed before effect
```

`recovery_pending` is a non-terminal state waiting for reconciliation; `unknown_outcome` is an isolated state requiring explicit human/external handling and must not be automatically re-queued. Transition to `retry_wait` only when it is proven that the external call has not started, or a provider idempotency key/query confirms retry safety. `retry_wait` retains `available_at` and does not occupy a worker. The current behavior of resetting all `running/claimed` jobs to queued when the JSON Queue starts is exactly the duplicate-side-effect risk B2 must eliminate.

### 4.5 Chat content sizing

Chat metadata, message ordering, tool call status, idempotency and revision belong in Workflow DB. Keep bounded messages directly in `chat_messages.body_text`; put oversized tool output, binary/image payload, transcript export and long execution trace into Artifact Storage and reference them. This prevents rewriting the entire conversation for every append and keeps normal row updates small. Per-chat append transaction allocates the next sequence and inserts the message atomically.

### 4.6 Artifact Storage

Model physical objects and logical Artifacts separately: `artifact_objects` stores the physical object uniquely by content SHA-256; `artifacts` gives each owner/purpose/metadata an independent logical ID; `artifact_refs` connects logical IDs to their consumers such as Jobs, Executions, TestRuns, and Chats. Multiple users or logical Artifacts may refer to the same physical object; deleting one ref or logical Artifact does not directly delete the file.

For physical writes, use SHA-256 of the exact bytes as the object address. Write to a unique temporary file on the same filesystem, flush/fsync, verify digest/length, then atomically rename to `sha256/ab/cd...`. Objects are immutable. Authorize access only from the logical Artifact owner/ACL; do not expose an API that reveals whether a digest exists, which would turn cross-user deduplication into an existence probe. The hash may be checked on ingest; periodically scan existing files for integrity.

GC first processes logical Artifacts past retention with no `artifact_refs`, then performs the object scan: query logical `artifacts` references and select unreferenced `artifact_objects` past their grace period. After a dry-run report, recheck the logical-object count and protection period within `BEGIN IMMEDIATE` and change the object state to `deleting`; that state blocks new logical Artifact references (enforced by the write API and constraint trigger together). After the transaction commits, delete the file and then the object row. If the process crashes, a reconciler can resume from `deleting`; new references cannot race in during the unlink window. Because the filesystem and SQLite cannot commit atomically, periodically reconcile (a) object files with no logical Artifact, (b) DB references to missing or hash-invalid files, and (c) incomplete temp files. Deleting one user reference must not delete the object immediately; if a concurrent path adds a reference to an unreferenced object, GC must fail its recheck and retain the object.

## 5. Transactions, CAS, events and idempotency

### Transactional state

- Job claim: `BEGIN IMMEDIATE`; choose eligible queued job; conditional update to claimed, increment `claim_epoch` and `revision`, assign claim owner/expiry; insert matching `job_attempts` and `job_events`; commit. Provider/worker execution is outside the transaction.
- Heartbeat/complete/retry: conditional update on `job_id`, expected `revision`, `claim_owner` and `claim_epoch`. A zero row count is a lost claim/conflict; do not overwrite. A World/simulation resource write separately validates its Scheduler-owned Resource Fencing Generation at the receiving endpoint.
- Task update: `UPDATE tasks SET state_json=?, revision=revision+1,... WHERE task_id=? AND revision=?`; check affected rows; insert `task_events(task_id, revision=old+1)` in the same transaction. Conflict returns explicit `revision_conflict` and caller reloads/reconciles.
- Chat append: reserve next sequence and insert message in one transaction; unique idempotency key makes retry after client timeout safe.
- TestRun state, result, event and Artifact refs: commit together after Artifact bytes are safely published; reconcile orphan bytes if DB commit fails.

### Events vs current-state rows

Current-state rows answer “what should the worker do now?” and support fast claim/resume. Event tables answer “how did it get here?” and preserve retry, state change, failure, cancellation, verification and artifact linkage. Update current state and append its event in the same transaction. Do not store large logs or full provider transcripts in event JSON; reference immutable artifacts. Bound event payloads and add retention/partition strategy only after measured volume.

`BEGIN IMMEDIATE` serializes writers only during short DB transitions. Set explicit `busy_timeout`; record busy/locked errors and transaction duration. Enable `foreign_keys=ON` on every connection. Use WAL on local supported storage; define checkpoint policy and monitor WAL file growth. No network/model/simulation/world operation inside DB transactions.

### Consistency across separate databases/files

No cross-database FK or atomic transaction between Scheduler DB, Workflow DB, Knowledge DB and artifact files. An MCP request should: (1) create/claim Workflow record, (2) request Scheduler lease, (3) record the returned resource generation in the Workflow execution audit (Scheduler DB remains lease source of truth), (4) execute outside both DB transactions, (5) publish immutable outputs, (6) CAS commit result + refs + event, (7) release scheduler lease in `finally`. Failure between steps is repaired from explicit job states, lease snapshots and reconciliation; no status should claim success before output refs verify.

The Workflow DB records the Agent engineering lifecycle: `agent_runs → jobs → job_attempts → executions → execution_resource_leases / source_revisions → test_runs → artifacts / evidence references`. This makes the Agent/provider/model, source revision, resource use, tool execution, tests, failure reasons, and token usage traceable. The Scheduler DB remains the source of truth for current lease/generation state; Workflow keeps the execution audit and uses execution-stage logs with IDs and reconciliation to fill possible cross-database write gaps. Knowledge claim/evidence uses source ID/path references, with no cross-database FK.

## 6. Lease fencing and World safety

Current lease expiration is a liveness/recovery mechanism. It is not a guarantee that a suspended worker has stopped. Cancellation requests signal cooperative cancellation, but do not prove termination. A fencing token is needed anywhere an expired/replaced owner could still mutate shared state or commit a result.

There are two independent fencing/version values with different owners and validation points:

| Token | Owner / scope | Changes when | Must be checked by |
| --- | --- | --- | --- |
| Job Claim Epoch (`jobs.claim_epoch`) | Workflow DB; one Job | Each new worker claim increments the Job's epoch | Every Job result/state commit validates `job_id + expected claim_epoch + claim_owner + revision`; stale Job owners cannot mark completion |
| Resource Fencing Generation (`resource_generations.generation`) | Scheduler DB; one resource instance | Each newly granted write/exclusive lease increments the resource generation | The resource mutation receiver validates the latest generation and that the matching lease is still active/unexpired before accepting a shared-resource write |

They are not interchangeable: one job can acquire several resources, and one resource can be used by many jobs. A new Job attempt may still hold the same resource generation if the resource lease did not change; a single Job claim may acquire resource generations from multiple resource domains.

Design and stale-worker example:

1. Worker A claims Job 100 with `claim_epoch=4` in Workflow DB.
2. A obtains a simulation/world resource lease with `resource_generation=10` from Scheduler DB.
3. A pauses past lease expiration. Worker B reclaims Job 100 with `claim_epoch=5` and Scheduler grants B the resource with generation 11.
4. A resumes. Workflow DB rejects A's Job completion because epoch 4 is stale. Independently, the simulation/world receiver rejects A's resource write using generation 10 because 11 is current.

Each generation increment and new Scheduler grant must occur atomically; the generation row survives deletion/expiry of `resource_requests`. Each Job claim epoch increment and `job_attempts` insertion must occur atomically in Workflow DB. World Runtime requires the adapter/game-side mutation receiver to remember the latest accepted resource generation and reject a lower one. Passing a token only through the MCP process without downstream validation is not fencing.

Cancellation remains cooperative and timeouts remain bounds; process kill/termination is an independent mechanism. Renew/release and Job state writes use conditional owner + respective version checks. If a live World plugin/daemon cannot validate generation, retain the non-fenced external-world risk and do not enable automatic retry of world writes.

Fencing is required before safely recovering or retrying long-lived world writes under lease expiry. It is not required for pure read/static work. Phase 2.2-A only defines the contract; actual Scheduler and World changes are a later, separately tested phase.

Checking only the highest generation is not enough to reject a worker whose lease expired before a newer generation was issued. The receiver must also verify that the token’s lease is still active, has a matching owner, and has not expired, or use an equivalent handshake that revokes the old owner; this check must be linearized with the actual mutation. Checking first and writing later only in MCP leaves a race window. After a World mutation receiver restarts, it must reload the latest persisted generation before accepting writes. Restoring Scheduler DB from an old backup may roll back a generation; before resuming writes, reconcile from a newer durable source or assign a new resource incarnation ID. Never silently reuse an old resource ID/token.

## 7. Key ADR decisions

| ADR | Decision | Reason / consequences |
| --- | --- | --- |
| DB-01 | Keep Scheduler DB independent | Protect lease latency and lifecycle; avoid all workloads sharing one SQLite writer and one backup/retention policy. |
| DB-02 | Use SQLite WAL for Workflow DB for initial single-host deployment | Existing Python stdlib dependency; transactions/CAS and local multi-process coordination fit; local FS and single-writer limits remain explicit. Revisit if deployment topology changes. |
| DB-03 | Put Job, Task and Chat metadata in one Workflow DB | Enables local atomic state/events and consistent FK/recovery; chat payload bytes remain independently referenced when large. |
| DB-04 | Store state transitions in current rows plus append-only event rows | Fast resume plus auditability, both committed together. |
| DB-05 | Keep Knowledge and Repository Index separate | Distinct trust semantics, corpus lifecycle, filter requirements and rebuild triggers; no code-only retrieval pollutes player knowledge. |
| DB-06 | Unify the two KB builder entry points before adding KB schema | Current corpus/build safety differs; one canonical implementation and staged publisher must own manifest and tests. |
| DB-07 | Content-address durable artifacts by SHA-256 | Immutable identity, dedupe, integrity check and stable references; use grace-period GC and reconciliation. |
| DB-08 | Add fencing for external writes and job commits | Lease expiry alone cannot stop a paused old actor. Receiver validation is mandatory. |
| DB-09 | Keep ACL/secrets outside Workflow DB | Avoid mixing credential lifecycle and business state; stronger permissions and operational secret rotation remain. |

## 8. Data lifecycle and backups

- Git remains the backup for source and knowledge. Generated DB indexes are rebuilt from a pinned Git revision and a recorded model/build manifest.
- Scheduler DB may be recreated after process shutdown only if all MCP processes are stopped and no live operation depends on leases; clearing it while workers are active can admit unsafe duplicate work. WAL checkpoint/backup must use SQLite backup API or a quiesced snapshot, not copy only the main DB while WAL is active.
- Workflow DB needs consistent SQLite backup (`backup` API or checkpoint/quiesce + copy), periodic integrity checks, restore drills, migration checksums, and retention documented by deployment. Preserve old DB backup until post-migration acceptance.
- Artifact bytes are not regenerated from DB. Back up durable artifact roots and Workflow DB under a coordinated recovery point; reconcile IDs/digests at restore.
- Cache is disposable. Benchmark definitions and results follow Git/data retention policy. Temporary simulation data is explicitly marked ephemeral or imported as run artifact.

## 9. Non-goals in Phase 2.2-A

This design does not execute schema migrations, change the MCP tool contract, rewrite Scheduler core, migrate local JSON data, deploy a server database, change ACL storage, or claim the live World adapter already supports fencing. These require the later implementation stages and measured validation.
