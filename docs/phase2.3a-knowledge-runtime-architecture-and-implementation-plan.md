# Phase 2.3-A Knowledge Runtime Architecture and Implementation Plan

Date: 2026-11-29

## Design principles

1. **Separate knowledge and code domains**: The knowledge retrieval service reads only reviewed knowledge articles, versioned data, and evidence. Repository implementation search runs independently; do not mix source-code candidates into knowledge Top-K.
2. **One core**: `tools/kb.py` is the core for SQLite build, Dense/FTS retrieval, and MCP service; `knowledge/tools/kb.py` remains only as a compatibility entry point and no longer maintains a second implementation.
3. **Exact facts first**: Query ID and numeric fields from Git-managed JSON, with version, unit, and source. If the answer is not exact, explicitly return unknown or ambiguity.
4. **Filter scope first**: Apply kind, scope, version, domain, and status before Dense or FTS candidate Top-K.
5. **Stage before publishing**: Each build is isolated from the active database; validation, backup, and publication are explicit steps. Phase 2.3-A does not publish an active index.
6. **Traceability**: Every chunk retains a source-content digest and auditable metadata. The index records schema, model, chunker, corpus digest, and source revision.

## Component boundaries

```text
MCP mlog_kb
  ├─ Structured Query ── knowledge/00-data/*.json (Git source of truth)
  ├─ Knowledge Runtime ─ tools/kb.py + staged SQLite (hybrid / sparse fallback)
  └─ Repository Index ── tools/repo_index.py (Python AST, isolated scope)
```

`tools/structured_query.py` is a thin entry point to the sole implementation at Git-managed `knowledge/tools/structured_query.py`; `knowledge/tools/kb.py` is likewise only a compatibility wrapper for the sole KB core. Keep `kb_grep.py` as a lightweight fallback when there is no model or the index is old; it is no longer the only MCP retrieval implementation.

## Index build and publication

1. After updating articles, run `python knowledge/tools/build_index.py` and check `--check`.
2. Run `python knowledge/tools/check_kb.py --root knowledge --all`; errors block, and warnings are recorded in the report.
3. Build SQLite at a temporary path and verify `integrity_check`, FTS/chunk counts, `index_meta`, source hashes, and corpus scope.
4. Compare dense, sparse, hybrid, optional rerank, and the actual MCP path against a fixed versioned golden question set.
5. A separate publishing operation performs staging→active-index publication and retains a SQLite Backup API snapshot; on failure, restore the snapshot.
6. After publication, follow the existing `REBUILD.md` for dbstat, knowledge static checks, index consistency, and smoke/benchmark. Rollback restores the backup; it does not rebuild over the active database.

The default staging path is `out/_kb/staging/kb.sqlite3`; `--output <临时数据库>` can also be passed. Directly overwriting the active DB is rejected. The index records Git HEAD and a clean/dirty worktree marker; the publisher rejects dirty staging so rebuildable source is committed first. Tests always configure an isolated Scheduler DB and temporary SQLite; they do not access the production Workflow DB.

## MCP query flow

`mlog_kb(query, k, version?, domain?, status?, rerank?)` retains the existing required query and k semantics. First check whether the user explicitly asks for a versioned entity field; after an exact fact hit or explicit unknown, do not make a semantic guess. Send other questions to the unified KB core, preferring hybrid retrieval. If local embedding dependencies are unavailable, explicitly report the actual sparse or keyword mode. Apply metadata filtering before candidate truncation.

Structured reply fields include `status`, `entity`, `field`, `value`, `unit`, `game_version`, `confidence`, `source`, and `source_anchor`. Knowledge hits include `path`, `document_id`, `domain`, `status`, `confidence`, `game_version`, `source`, and `content_hash`.

## Repository Python index boundary

The minimum implementation builds AST records only for Git-managed Python files: module path, imports, functions, classes, methods, line numbers, and statically visible calls. Retrieve symbols by query and return path and line number. Ignore test/generated directories and `out`. This index is built in runtime memory; it is not persisted to SQLite at this stage, and source-code vectors are not added to the knowledge base. Mindcode and mlog have no parser/AST; return unsupported or ordinary text results explicitly and do not claim code-semantic index coverage.

Compatibility entry points: CLI `tools/kb.py search --kind code` and standalone `kb_search(kind="code")` continue to route requests to `repo_index`; the main Mlogent `mlog_kb` accepts only knowledge/all scope and does not mix in code search. Preserve the legacy call form `kb.search(..., kind="code")`.

Draft schema for a future persistent Repository Index (no database is built in this phase):

```sql
files(path PRIMARY KEY, git_revision, content_sha256, language, parser, indexed_at)
modules(id PRIMARY KEY, file_path REFERENCES files(path), name, start_line, end_line)
symbols(id PRIMARY KEY, file_path REFERENCES files(path), module_id, kind,
        qualname, signature, docstring, start_line, end_line)
imports(id PRIMARY KEY, file_path REFERENCES files(path), module_id,
        imported_name, alias, start_line)
call_edges(caller_symbol_id, callee_name, file_path, line,
           resolution, PRIMARY KEY(caller_symbol_id,callee_name,file_path,line))
```

The index is incrementally invalidated by `git_revision + content_sha256 + parser`. If the AST parses but a call target cannot be resolved statically, record `resolution='unresolved'`; do not invent a call edge. Test files can be enabled in a separate profile and are excluded from product-source results by default.

## Golden set and metrics

`tests/kbruntime/golden_knowledge.jsonl` is a human-curated question set; question labels are evaluation annotations, not independent external verification of the knowledge itself. Also use structured-data facts as a verifiable set and do not count them as semantic document-retrieval hits. Record Hit@1, Hit@6, P@6, R@6, MRR, no-answer abstention rate, wrong-version hits, and out-of-domain knowledge hits. The existing 26 questions are only a first-version regression set and are not claimed to represent the real online distribution.

## Iteration stages

### A — implemented

- Corpus allowlist, index metadata, chunk-content digests, and staging output.
- Fix to filter FTS scope before the limit.
- MCP hybrid wiring and fallback to the old mode.
- Versioned structured-data queries and explicit refusal.
- Python AST repository-query boundary.
- Merge the two KB entry implementations into one core plus compatibility wrappers.
- SQLite Backup API publication/recovery path and temporary tests.
- 26-question golden set and metrics script.

### Later independent stages

- Review and publish a new index; verify online MCP embedding libraries/model paths and startup lifecycle.
- Tune retrieval with a larger, human double-reviewed question set; analyze mismatched questions instead of tuning only the global score.
- Add completeness gates for data-table schema/field units and table-level reference validation.
- To support Mindcode/mlog repository search, first select a syntax parser and version semantics, then build a separate language index; do not include it in this phase's Python AST delivery.

## Risks and unverified items

- Dense model quality and availability depend on the local cache; cache state is not a production deployment guarantee.
- SQLite WAL/Backup API behavior on the target file system requires testing in the deployment environment. This phase tested local temporary databases and does not cover every network drive.
- Reranking is optional, and golden-set results may show unstable benefit; do not infer general improvement from the mean alone.
- Metadata `confidence`, source version, and evidence verdict come from existing repository frontmatter/JSON; keep a missing field as `U` or empty.
- This phase did not publish a new active DB, migrate Scheduler/Workflow data, or change scheduling policy.
