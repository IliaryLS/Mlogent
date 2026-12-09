# Blueprint Research Deduplication & Workflow Contract

Research-only tooling under `IliaryLS/Mlogent#31`. Never exposes files into `knowledge/`, `MANIFEST.repo.sha256`, public MCP surfaces, or `main`.

## 1. Source Identity, Integrity Gates & Canonical Hashing (`mlog-canon/v1`)
- **Checkout & Decoder Pinning**:
  - `--verify-git-head` checks that `--schem-root` is a clean git checkout (`git status --porcelain` empty) whose `HEAD` equals the 40-char `--schem-commit` and whose `origin` remote (when present) matches `--schem-repo`.
  - `tools/msch_min.py` is loaded strictly from `--schem-root/tools` with path-containment validation and optional `--expected-decoder-sha256` pinning; `decoder_sha256` is recorded in `dedup-report.json`.
  - `index.json` is validated strictly (`count == len(blueprints)`, non-empty corpus by default, safe unique `slug`s, path containment under `blueprints/`, and consistency between declared `logic_blocks`/`logic_lines` and decoded processors).
- **Exact Snapshot Key**: `(source.repository, source.path, source.blob_sha)` where `blob_sha` is the 40-hex Git object SHA-1 (`sha1("blob <size>\0" + raw_bytes)`). Unchanged blobs across commits may legitimately reuse source-bound static facts without requiring commit equality.
- **Historical Snapshot Preservation & Post-Writeback Digest Binding**:
  - `--update-ledger` only backfills `logic_hash` and `logic_hash_version` on rows whose `(repository, path, blob_sha)` matches the verified checkout. Changed blobs for an existing slug reenter the queues with `historical_slug_snapshots` preserved; no-op runs (`updated == 0`) do not rewrite the ledger file.
  - `dedup-report.json` records both `ledger_input_sha256` (pre-run base guard) and `ledger_output_sha256` (`ledger_sha256`, computed from the exact final ledger bytes on disk after any writeback). All queue items and `report.artifacts` digests/counts are bound to that final committed ledger state.
- **Separated Coverage Queues**:
  - `code-review-queue.jsonl` (`first_pass_sampling`): deduplicated by `logic_hash`; skips clusters where at least one exact-blob member has `review.stage` in `{"reviewed", "verified", "accepted", "published"}`. Note: skipping already-sampled code in a first-pass sampling queue does not claim full static or semantic certification.
  - `layout-integration-queue.jsonl` (`per_deployment_layout`): emitted per blueprint snapshot whenever `review.integration` is not in `{"reviewed", "verified", "passed", "assessed"}`. Siblings sharing a `logic_hash` with a code-reviewed snapshot remain in this queue with `static_code_evidence_available: true`.
  - `revisit-queue.jsonl` (`sampled_incomplete_dimensions`, optional `--out-revisit-queue`): tracks already-sampled snapshots whose `static`, `integration`, `runtime`, `performance`, or `full_blueprint_runtime` dimensions remain partial/pending/blocked.
- **Fail-Closed Publication**: Any checkout, decoder, index, or blueprint parse failure writes `dedup-report.json` with `"status": "incomplete"`, `"queues_published": false`, and `"ledger_writeback_status": "blocked_incomplete"`, leaves existing ledger and queue files untouched, and exits non-zero (`1`).

## 2. Audit Agent Pre-Consumption Gate
Before selecting samples from generated queues, an Audit Agent must:
1. Read `research/blueprints/audit-ledger.jsonl` and `research/blueprints/dedup-report.json` at `research/experimental-kb` `HEAD`.
2. Verify `status == "complete"`, `queues_published == true`, `hash_algorithm == "mlog-canon/v1"`, `source_commit`, `ledger_sha256 == sha256(audit-ledger.jsonl)`, and matching queue file SHA-256/counts in `report.artifacts`.
3. If the report or queues are missing, `"incomplete"`, or stale (e.g., while `#44` is still draft or the ledger has advanced), fall back directly to `Ili-Mindustry-schem/index.json` + existing ledger/PR evidence rather than skipping unseen samples.
4. Submit new reviews via separate short-lived PRs targeting `research/experimental-kb`; do not mutate frozen PRs.

## 3. GitHub Actions Integration Architecture (For Local Maintainer Submission)
Because GitHub only registers `workflow_dispatch` triggers from the default branch (`main`), and the MCP connector token lacks `workflows` write permission (`403`), a local maintainer with workflow permissions should submit the workflow files in normal PRs:

1. **Read-only PR Validation on `research/experimental-kb`** (`.github/workflows/research-dedup-ci.yml`):
   - Trigger: `pull_request` targeting `research/experimental-kb` on `research/**`.
   - Permissions: `contents: read` (`persist-credentials: false`).
   - Runs `python -m unittest discover -s research/tools -p "test_*.py" -v`.
2. **Trusted Dispatcher on `main`** (`.github/workflows/research-blueprint-dedup.yml`):
   - Trigger: `workflow_dispatch` (inputs: `schem_commit` 40-hex SHA, `experimental_ref`, `update_ledger` boolean, `open_pr` boolean default `false`).
   - **Job 1 (`compute`, read-only)**: `permissions: contents: read`, `persist-credentials: false`; resolves `research/experimental-kb` SHA, checks out `Ili-Mindustry-schem` at full verified 40-hex SHA via `env:` variables (no direct `${{ inputs.* }}` shell interpolation), uses pinned decoder, runs `dedup_blueprints.py --verify-git-head`, and uploads validated artifacts.
   - **Job 2 (`publish`, minimal write)**: `needs: compute`, `if: inputs.open_pr == true`, `permissions: { contents: write, pull-requests: write }`, strict concurrency group, validates artifact allowlist (`research/blueprints/dedup-report.json`, `research/blueprints/code-review-queue.jsonl`, `research/blueprints/layout-integration-queue.jsonl`, `research/blueprints/revisit-queue.jsonl`, and optionally `research/blueprints/audit-ledger.jsonl`) and final bundle digests, verifies base revision unchanged, and opens a PR targeting `research/experimental-kb` only (never pushing to `main` or triggering release).
