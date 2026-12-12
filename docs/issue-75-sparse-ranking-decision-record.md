# Issue #75 Sparse ranking experiments

## Scope

This draft adds an opt-in ranking experiment inside the existing Knowledge Runtime. The normal Search path keeps its current ranking unless a caller explicitly selects an experiment policy in Python. The MCP tool surface does not enable an experiment policy.

MCP Search and the offline diagnostic share `prepare_search_query`, `_candidate_rows`, and `_sparse_candidate_pool`. The diagnostic opens the pinned database read-only, but delegates candidate-row filtering and ordered Sparse retrieval to those production helpers. Its candidate limit comes from `kb.CANDIDATES`. Tests compare all 24 fixture expansions and compare diagnostic candidate IDs with the production MCP path on a temporary SQLite fixture.

The numeric parser retains signed and decimal values, ranges, percentages, recognized units, and ignored identifier or version-like tokens. It applies only two reviewed conversions: milliseconds to seconds and percentages to a unit interval. Pixels and tiles remain separate dimensions. A bare matching value receives a bounded signal only when query and candidate share nonnumeric context. A contradictory value or unit can reduce the candidate's score.

Known English and Chinese unit aliases use canonical identities; unknown suffix tokens retain their exact spelling and only match the same unknown token. Numeric matches use bounded, sentence-local context around each fact so a value in a separate sentence cannot inherit the chunk's unrelated keywords.

Evidence bundles use only retrieved candidates with the same document ID, path, source snapshot, source digest, content kind, domain, and version metadata. Source ranges must overlap or touch. A bundle can occupy only the number of normal result slots used by its member chunks. The returned items retain each original chunk ID, range, and digest. Adjacent near duplicates receive a soft ranking penalty.

The optional diversity stage is deferred. It will need its own evidence and regression analysis after the numeric and bundle cells have independent results.

## Frozen pins and previously accepted evidence

The prior v2.1 C2 run recorded these identities:

| Artifact | Pin |
| --- | --- |
| Execution source | `7dcbd3cf7e5041d06c39bdd6cfe0d10e5e89d81c` |
| canonical-en-v6 corpus | `152d3f990c1a44fdf740398f044bccf38a2b574153ddfe87042b2f2125a933aa` |
| Retrieval Input Pin | `98b8a63067bf3dccd55d79b3cd55a16ce56ad15d59e87082dcb9099f82f62153` |
| Isolated SQLite index | `1ab7efb62a420327e1f244e15c3fb51f85434478cc85c68d629e6fbb856d8146` |
| Paired 24-query set | `b09ad387c0fc892055e8942f8c2b9bc520dee006474fe54264ea9b5463e4c984` |
| Frozen v2.1 evidence manifest | `9c7eeb5b8f0babecce38e1528a896f0a4c89901f56a56bd4a0a8e195029ddcd9` |
| Frozen Calibration slice | `4c3557cef88d1c97999fa4f3a77db674d019e4827bf682a0786ad4ecb90e3d1e` |

The previously accepted strict C2 baseline remains **FAIL**, with 9/10 semantic evidence samples covered, 14/14 Search-selected Reads complete, the expected no-evidence control correct, and 44/45 calls used. The existing generic bilingual expansion also remained **FAIL** at 9/10 and changed no Top-3 result. These historical outcomes remain unchanged.

The previously accepted v6/chunker-v4 cell in the matched 24-query comparison measured English Hit@1/3/6 of 4/12, 4/12, and 7/12 with MRR 0.3917. Chinese Hit@1/3/6 measured 3/12, 8/12, and 11/12 with MRR 0.4958. These are path-hit retrieval metrics, not answer correctness.

## New matrix status

| Cell | Numeric | Bundle | Diversity | Result |
| --- | --- | --- | --- | --- |
| Baseline | Off | Off | Off | Offline 24-query run pending the exact pinned index artifact |
| A | On | Off | Off | Offline 24-query run pending the exact pinned index artifact |
| B | Off | On | Off | Offline 24-query run pending the exact pinned index artifact |
| C | On | On | Off | Offline 24-query run pending the exact pinned index artifact |
| D | On | On | On | Deferred |

The exact isolated v6 index file is not present in the current workspace. The available local KB databases use different source and corpus pins, so they were not substituted. No new paired cell or formal C2 outcome is claimed. The feature remains opt-in, and the unchanged formal C2 result remains **FAIL** until the exact pinned inputs and required Search→Read run are available.

## Reproduction

Run the paired offline diagnostic from a checkout that contains the frozen query file and has the exact isolated index artifact at a local path. The script verifies the raw index SHA-256, source revision, corpus hash, query-set hash, and FTS row count before ranking. It performs no remote MCP calls.

```powershell
python tests/kbruntime/diagnose_sparse_ranking.py `
  --database <path-to-pinned-canonical-en-v6-index.sqlite3> `
  --queries tests/kbruntime/issue55_multilingual_queries_v1.jsonl `
  --output docs/issue-75-sparse-ranking-experiments.json `
  --expected-source-revision 7dcbd3cf7e5041d06c39bdd6cfe0d10e5e89d81c `
  --expected-corpus-sha256 152d3f990c1a44fdf740398f044bccf38a2b574153ddfe87042b2f2125a933aa `
  --expected-index-sha256 1ab7efb62a420327e1f244e15c3fb51f85434478cc85c68d629e6fbb856d8146 `
  --expected-query-sha256 b09ad387c0fc892055e8942f8c2b9bc520dee006474fe54264ea9b5463e4c984
```

The diagnostic reports English and Chinese Hit@1/3/6 and MRR separately, candidate IDs, document IDs, source paths and ranges, source digests, sparse ranks, raw and weighted BM25 inputs, ranking contributions, numeric decisions, adjacent chunk eligibility, and Top-K movement reasons. It includes ranking latency and serialized hit-payload byte estimates. These byte estimates cover the local candidate hit payload and exclude network framing, compact Search metadata, and subsequent Read payloads.

Before selecting a policy, rerun the frozen 15-row Calibration C2 through the existing isolated MCP Search→Read harness with explicit Sparse mode, `k=3`, unchanged 1.0 strict threshold, unchanged 45-call ceiling, and the pinned manifest and index. Confirm each original reference independently through Read and compute union coverage only from validated Read payloads. Keep `AMB-V1-003` ambiguous. If the isolated index artifact or matching harness inputs are unavailable, retain the documented FAIL and leave all policies opt-in.

## Local checks

- `python tests/kbruntime/test_sparse_ranking_experiment.py`
- `python tests/kbruntime/test_mcp_knowledge_access.py`
- `python -m py_compile tools/kb.py tools/sparse_ranking_experiment.py tests/kbruntime/test_sparse_ranking_experiment.py tests/kbruntime/diagnose_sparse_ranking.py`
- `git diff --check`
