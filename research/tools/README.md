# Blueprint Research Deduplication & Workflow Contract

Research-only tooling under `IliaryLS/Mlogent#31`. Never exposes files into `knowledge/`, `MANIFEST.repo.sha256`, public MCP surfaces, or `main`.

## 1. Source Identity & Canonical Hashing (`mlog-canon/v1`)
- **Exact Snapshot Key**: `(source.repository, source.path, source.blob_sha)` where `blob_sha` is the 40-hex Git blob SHA-1 (`sha1("blob <size>\0" + raw_bytes)`).
- **Historical Snapshot Preservation**: `--update-ledger` only backfills `logic_hash` and `logic_hash_version` on rows whose `(repository, path, blob_sha)` matches the verified checkout. Changed blobs for an existing slug reenter both queues while preserving prior ledger records.
- **Separated Queues**:
  - `code-review-queue.jsonl`: deduplicated by `logic_hash`; skipped only when at least one exact-source member in the cluster has `review.stage` in `{"reviewed", "verified", "accepted", "published"}`.
  - `layout-integration-queue.jsonl`: emitted per blueprint snapshot whenever `review.integration` is not in `{"reviewed", "verified", "passed", "assessed"}`. Siblings sharing a `logic_hash` with a code-reviewed blueprint remain in this queue with `static_code_evidence_available: true`.
- **Fail-Closed Publication**: Any parse error or checkout `HEAD` mismatch marks `dedup-report.json` as `"status": "incomplete"`, blocks queue publication and ledger writeback, and exits non-zero.

## 2. Audit Agent Pre-Consumption Gate
Before selecting samples from generated queues, an Audit Agent must:
1. Read `research/blueprints/audit-ledger.jsonl` and `research/blueprints/dedup-report.json` at `research/experimental-kb` `HEAD`.
2. Verify `status == "complete"`, `queues_published == true`, `hash_algorithm == "mlog-canon/v1"`, `source_commit`, and `ledger_sha256 == sha256(audit-ledger.jsonl)`.
3. If the report/queues are missing, `incomplete`, or stale (e.g., while `#44` is still draft or ledger has advanced), fall back directly to `Ili-Mindustry-schem/index.json` + existing ledger/PR evidence rather than skipping unseen samples.
4. Submit new reviews via separate short-lived PRs targeting `research/experimental-kb`; do not mutate frozen PRs.

## 3. GitHub Actions Integration Architecture (For Local Maintainer Submission)
Because GitHub only registers `workflow_dispatch` triggers from the default branch (`main`), and the MCP connector token lacks `workflows` write permission (`403`), a local maintainer with workflow permissions should add two workflows:

1. **Read-only PR Validation on `research/experimental-kb`** (`.github/workflows/research-dedup-ci.yml`):
   - Trigger: `pull_request` targeting `research/experimental-kb` on `research/**`.
   - Permissions: `contents: read` (`persist-credentials: false`).
   - Runs `python -m unittest discover -s research/tools -p "test_*.py" -v`.
2. **Trusted Dispatcher on `main`** (`.github/workflows/research-blueprint-dedup.yml`):
   - Trigger: `workflow_dispatch` (inputs: `schem_commit` 40-hex SHA, `experimental_ref`, `update_ledger` boolean, `open_pr` boolean default `false`).
   - **Job 1 (`compute`, read-only)**: `permissions: contents: read`, `persist-credentials: false`; resolves `research/experimental-kb` SHA, checks out `Ili-Mindustry-schem` at full verified 40-hex SHA via `env:` variables (no direct `${{ inputs.* }}` shell interpolation), uses pinned decoder, runs `dedup_blueprints.py --verify-git-head`, and uploads validated artifacts.
   - **Job 2 (`publish`, minimal write)**: `needs: compute`, `if: inputs.open_pr == true`, `permissions: { contents: write, pull-requests: write }`, strict concurrency group, validates artifact allowlist (`research/blueprints/dedup-report.json`, `research/blueprints/code-review-queue.jsonl`, `research/blueprints/layout-integration-queue.jsonl`, and optionally `research/blueprints/audit-ledger.jsonl`), verifies base revision unchanged, and opens a PR targeting `research/experimental-kb` only (never pushing to `main` or triggering release).
