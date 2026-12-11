# Batch 18 — Runtime constants description migration

Status: `canonical-en-v3` is a reviewable candidate on Draft PR #58. No merge, release, deployment, or production-index activation occurred.

## Scope and ownership

Translated 76 Han-bearing natural-language values across the 58 records in `knowledge/00-data/constants_rules_difficulty_drill_heat.json`. The 275 Han characters were in `name`, `unit`, `src`, `rt`, and `value` strings. Stable IDs remain the row identity; the table’s fields are generically indexed as descriptive text or citations. No table-specific parser or producer was found.

The 58-row shape, key order, IDs, table names, values, units, formulas, code/API identifiers, source paths and line locators, versions, booleans, and verification fields are preserved. No `tools/kb.py` runtime change was needed. The #25 implementation and #47 held articles were not changed.

The remaining Han in indexed data is limited to localized path keys in `knowledge/00-data/en_titles.json` for E03/M07 held by #47 and E05 held by #25. No other clearly eligible indexed prose or title was found. Official localized names, aliases, citations, historical evidence, examples, and source references remain preserved.

## Candidate version

| Property | canonical-en-v2 | canonical-en-v3 |
|---|---:|---:|
| Corpus files | 130 | 130 |
| Corpus SHA-256 | `4adc48d2407a54ece95c2d2de1df0c44915d4ea6ee91791ec6618ee79c1aced3` | `08f58bd416ff1ba6ec3c8b52690df90afad180c3b804be0026946f350436a9c1` |
| Retrieval inputs | 11 | 11 |
| Retrieval-input SHA-256 | `8cb82d7af2dbf840fae1317f80f37e63b50c375489f74c6372e1c135aeb9205c` | `3e0d4134f3db34bb5f7983b6d6ce70d16c7cf254fb8a14568e54f7350e27c3ab` |

Frozen `canonical-en-v1` and `b2-v1` pins and reports remain unchanged. The v3 evaluation was generated from clean source revision `8ee223907806e14016bbe4bcbd81055527ee6f2e` with the same 24-query dataset (`b09ad387c0fc892055e8942f8c2b9bc520dee006474fe54264ea9b5463e4c984`), FTS5 trigram Sparse kernel, K=6, candidate limit 64, no alias expansion, ASCII boost off, deduplication on, and reranking off.

## Paired retrieval result

| Locale | Version | Hit@1 | Hit@3 | Hit@6 | MRR |
|---|---|---:|---:|---:|---:|
| EN | v2 | 6/12 | 11/12 | 11/12 | 0.6806 |
| EN | v3 | 6/12 | 11/12 | 11/12 | 0.6806 |
| ZH | v2 | 2/12 | 5/12 | 8/12 | 0.3361 |
| ZH | v3 | 2/12 | 5/12 | 8/12 | 0.3361 |

Paired EN-and-ZH Hit@6 remains 7/12. No target rank changed; one Chinese query had a different Top-6 path order. This batch is neutral on the fixed path-hit set and is not reported as a retrieval improvement.

| Size/timing measure | v2 | v3 |
|---|---:|---:|
| Corpus source bytes | 2,473,002 | 2,473,298 |
| Query UTF-8 bytes | 1,437 | 1,437 |
| Serialized Top-6 path/range bytes | 15,779 | 15,755 |
| Temporary SQLite index bytes | 13,148,160 | 13,156,352 |
| Total query time | 0.720 s | 0.675 s |
| Mean / p95 query latency | 29.942 / 36.235 ms | 28.070 / 31.915 ms |

These single-run timing and size figures are diagnostic. The result-byte count serializes path/range rows, not an MCP response envelope or Read payload.

## Verification

- Structural parity: 58 records and key order unchanged; exactly 76 Han-bearing string values changed; numeric tokens and original Latin tokens remained in order; no Han remains in this table.
- `python knowledge/tools/check_kb.py --root knowledge --all --json` — PASS, 0 errors and 333 existing warnings; no warnings suppressed.
- `python knowledge/tools/build_index.py --check` — PASS.
- `python tools/check_manifest.py` — PASS, 419 files.
- `python tests/kbruntime/test_knowledge_corpus_versions.py` — PASS, 8 tests.
- `python tests/kbruntime/test_mcp_release_corpus.py` — PASS for 130-file `canonical-en-v3` and frozen B2 packages; each isolated index published 3,036 chunks.
- `python -m py_compile tools/knowledge_corpus.py tests/kbruntime/test_mcp_release_corpus.py tests/kbruntime/evaluate_issue55_sparse_multilingual.py` — PASS.
- `git -c core.whitespace=cr-at-eol diff --check` — PASS before the candidate source commit.
- Sparse evaluation artifact: [v3 candidate report](issue-55-multilingual-evaluation-v3-candidate.json).

## Limits and next gate

This is an offline Sparse path-hit comparison, not formal C2 acceptance. Search→Read identity and payload, full pagination, evidence-path/range adjudication, expected no-evidence and unsupported controls, and production-model index admission remain `NOT_RUN`. No historical failed C2 result is replaced or claimed as PASS. The candidate does not activate or publish an index.

Main commit `ad55bee9a7b9d87cb1734eaad058f772b9f79157` (#66) was integrated before this batch; its five-file delta did not overlap Knowledge Runtime corpus content. PR #58 remains Draft. Exact-head Actions are assessed on the pushed PR head; this local report does not claim a remote CI result.
