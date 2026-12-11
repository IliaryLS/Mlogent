# Batch 19 — maintained corpus English migration

Status: `canonical-en-v4` is an isolated review candidate. PR #58 remains Draft. No merge, release, deployment, production-index activation, or production infrastructure change occurred.

## Scope

Translated 61 indexed Markdown articles in a coherent domain batch:

| Area | Files | Content migrated |
|---|---:|---|
| Combat | 38 | `C01`–`C10`, `T101`–`T118`, and `T201`–`T210`; formula labels, explanatory comments, and runtime provenance. |
| World | 6 | `W01`–`W06`; indexed natural-language annotations. |
| Units | 5 | `U01`–`U05`; formula and mechanics annotations. |
| Campaign | 6 | Rules, sector, difficulty, spawn, wave, and win/loss annotations. |
| Patterns | 4 | `P02`, `P06`, `P07`, and `P09`; explanatory prose and code comments. |
| Evidence | 2 | `CHEAT.md` and `anti-patterns.md`; maintained article prose, titles, descriptive tags, and source labels. |
| **Total** | **61** | |

No indexed JSON data values or `claims.jsonl` records were translated. Article IDs, frontmatter keys, game/API symbols, formulas, technical facts, units, source paths and line ranges, citations, and evidence identity were retained. Numeric facts remain semantically unchanged; English ordinal wording and number formatting were not treated as code tokens. Frontmatter `tokens` estimates were recalculated for the changed articles.

## Preserved language-bearing material and ownership

The remaining Han in these changed files is intentional: historical Chinese source paths, original blueprint filenames, executable state labels, the `【U】` evidence status token, and the illustrative placeholder `write 引用 proc "变量名"`. These remain part of provenance or preserved examples. The residual scan found 66 Han characters outside fenced examples and 24 inside them.

No files held by open PR #25 or #47 were changed. In particular, E05 remains held by #25; E03/M07/P05/P08 remain held by #47. Official localized entity-name maps (`W13`–`W16`, `U06`), frozen `knowledge/08-evidence/claims.jsonl`, and `knowledge/00-data/en_titles.json` remain untouched.

## Versioned candidate

| Property | `canonical-en-v3` | `canonical-en-v4` |
|---|---:|---:|
| Corpus files | 130 | 130 |
| Corpus SHA-256 | `9d4977ff838ca65edec8d6c4567f9fbbdfb79c88e7f56a35c302f97fcd776e67` | `cdcaa759f4c5b49a7b4f399b4b6761e12b4be0152784500f11aaf90396fc7c9f` |
| Retrieval inputs | 11 | 11 |
| Retrieval-input SHA-256 | `3e0d4134f3db34bb5f7983b6d6ce70d16c7cf254fb8a14568e54f7350e27c3ab` | `a1b46271f12d2139ba22e1fb2a8611a042e435e74f2bc4bae38c718163ab182d` |

Frozen B2 and canonical v1/v2/v3 pins remain unchanged. Runtime retrieval logic was not changed; the version marker, candidate pin, release test expectation, and generated navigation index were updated for v4.

## Static schema diagnostics

The frozen baseline is 0 errors / 333 warnings. The candidate check reports 0 errors / 335 warnings. Warning-code totals are unchanged except for two additional `W_NO_COUNTEREXAMPLE` warnings on the newly English `CHEAT.md` and `anti-patterns.md`: the current checker counts Han characters for this content check. The numeric-source warning count has no net increase. The checker was left unchanged so the established 333-warning baseline is not redefined or hidden.

## Paired Sparse evaluation

The evaluator ran from clean source revision `25c095532c5144059b408044867f3c4247b8b761`. It used the same 24-query/12-pair dataset (`b09ad387c0fc892055e8942f8c2b9bc520dee006474fe54264ea9b5463e4c984`) and identical FTS5 trigram Sparse settings as v3: candidate limit 64, K=6, no alias expansion, ASCII boost off, file deduplication on, and no reranker.

| Locale | Metric | v3 | v4 |
|---|---|---:|---:|
| EN (12) | Hit@1 / Hit@3 / Hit@6 | 6 / 11 / 11 | 6 / 11 / 11 |
| EN | MRR | 0.6806 | 0.6944 |
| ZH (12) | Hit@1 / Hit@3 / Hit@6 | 2 / 5 / 8 | 3 / 5 / 8 |
| ZH | MRR | 0.3361 | 0.3847 |
| Paired (12) | Both EN and ZH hit@6 | 7 | 7 |

Target ranks improved in three samples and none worsened: `MIG.0003.EN` (E04) 3→2, `MIG.0004.ZH` (E06) 6→4, and `MIG.0006.ZH` (M02) 2→1. The paired Hit@6 set did not grow. The result shows modest target-path changes on this fixed exploratory sample; it does not establish semantic answer correctness.

| Diagnostic | v3 | v4 |
|---|---:|---:|
| Corpus source bytes | 2,472,923 | 2,479,703 |
| Temporary FTS SQLite bytes | 13,156,352 | 13,615,104 |
| Query UTF-8 bytes | 1,437 | 1,437 |
| Serialized Top-6 path/range bytes | 15,755 | 15,684 |
| Total query time | 0.761 s | 0.711 s |
| Mean / p95 query latency | 31.644 / 35.831 ms | 29.569 / 34.734 ms |

Timing is a single-run diagnostic. The evaluator used one process, built only an isolated temporary FTS-only database (3,040 chunks; no vectors and no dense model/network), and deleted it after evaluation. Result bytes cover serialized ranked path/range rows, not an MCP response envelope or Read payload. The full per-query top-six results and ranges are in [the v4 artifact](issue-55-multilingual-evaluation-v4-candidate.json).

Local acceptance passed: `tests/kbruntime/test_mcp_release_corpus.py` verified the 130-file v4 candidate at 3,040 chunks and the frozen 130-file B2 snapshot at 3,036 chunks, including package/archive checks and three UTF-8 paths. `tests/kbruntime/test_knowledge_corpus_versions.py` passed 8/8. `knowledge/tools/build_index.py --check`, `tools/check_manifest.py` (419 entries), `git diff --check`, and the KB static check also passed. Static diagnostics remain 0 errors / 335 warnings against the recorded 0 / 333 baseline; only `W_NO_COUNTEREXAMPLE` increased (+2) for the two English evidence articles due to the existing Han-only content heuristic. Other warning-code totals had no net increase, and no warnings were suppressed.

Formal C2 Search→Read identity/payload, full pagination, evidence path/range adjudication, unsupported/no-evidence controls, and production-model admission remain `NOT_RUN`. No thresholds or query samples were tuned. PR #58 remains Draft; no merge, deployment, or live-index activation occurred.
