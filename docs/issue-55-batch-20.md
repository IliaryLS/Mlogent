# Batch 20 — Indexed maintenance and diagnostic annotations

Status: `canonical-en-v5` is an isolated review candidate. PR #58 remains Draft. No merge, release, deployment, production index activation, or production infrastructure change occurred.

## Scope

- Translated seven explanatory comments in the existing PowerShell maintenance example in `knowledge/KB.md`. Commands, paths, arguments, and review/publish sequence are unchanged.
- Translated the five descriptive labels in the diagnostic-format example in `knowledge/06-mlog/M09-Mindcode.md` to `<absolute path>:<line>:<column> <category>: <message>`. The parser contract and field order are unchanged.
- Recalculated the edited article's `tokens` estimate and regenerated `knowledge/index.json`.
- No runtime retrieval logic, indexed data schema, technical facts, formulas, values, evidence records, stable IDs, article paths, or query labels changed.

The current open PR heads were checked before editing: #25 `f134a9cc78f18036e9036bed13fb7ab23b5e0e39` and #47 `3ec4c95b55bca68cb232779d6a0f21672294be1a`. Their changed-file sets do not overlap these two paths. E05 remains held by #25; E03, M07, P05, and P08 remain held by #47.
GitHub reports current `main` at `ad55bee9a7b9d87cb1734eaad058f772b9f79157`, matching PR #58's base; the migration branch is up to date with that base.

## Candidate identity

The evaluator ran from clean source revision `bf60a47886bf4f0bc7c5c24a1984ccd7a74b8889`.

| Input | `canonical-en-v4` | `canonical-en-v5` |
|---|---|---|
| Corpus files | 130 | 130 |
| Corpus SHA-256 | `cdcaa759f4c5b49a7b4f399b4b6761e12b4be0152784500f11aaf90396fc7c9f` | `2525cec02033887f068076b1fdc7a3b28bad3332377dff40cfc9ae7e401c07fa` |
| Retrieval inputs | 11 | 11 |
| Retrieval-input SHA-256 | `a1b46271f12d2139ba22e1fb2a8611a042e435e74f2bc4bae38c718163ab182d` | `15d477abb1d4cbb629d7ddc79517e7099f59e44f8b7da8f0ad3cd06d3607d76b` |

Frozen B2 and v1/v2/v3/v4 pins remain unchanged. The new version is selected only on this Draft branch.

## Paired Sparse evaluation

The same fixed dataset was used for v4 and v5: `tests/kbruntime/issue55_multilingual_queries_v1.jsonl`, 24 queries in 12 EN/ZH pairs, SHA-256 `b09ad387c0fc892055e8942f8c2b9bc520dee006474fe54264ea9b5463e4c984`. Settings match: FTS5 trigram Sparse, candidate limit 64, K=6, no alias expansion, ASCII boost off, file deduplication on, and no reranker.

| Locale | Metric | v4 | v5 |
|---|---|---:|---:|
| EN (12) | Hit@1 / Hit@3 / Hit@6 | 6 / 11 / 11 | 6 / 11 / 11 |
| EN | MRR | 0.6944 | 0.6944 |
| ZH (12) | Hit@1 / Hit@3 / Hit@6 | 3 / 5 / 8 | 3 / 5 / 8 |
| ZH | MRR | 0.3847 | 0.3847 |
| Paired (12) | Both EN and ZH hit@6 | 7 | 7 |

All 24 queries have identical Top-6 paths and line ranges between v4 and v5; no target rank changed. This expectedly neutral path-hit result does not establish answer correctness or formal C2 improvement.

| Diagnostic | v4 | v5 |
|---|---:|---:|
| Corpus source bytes | 2,479,703 | 2,479,774 |
| Temporary FTS SQLite bytes | 13,615,104 | 13,615,104 |
| Query UTF-8 bytes | 1,437 | 1,437 |
| Serialized Top-6 path/range bytes | 15,684 | 15,684 |
| Total query time | 0.711 s | 0.802 s |
| Mean / p95 query latency | 29.569 / 34.734 ms | 33.316 / 47.233 ms |

The one-process, single-run timing is diagnostic and host dependent. The evaluator built an isolated temporary FTS-only database with 3,040 chunks, no vectors and no dense model/network; it removed the temporary database after the run. Result bytes cover ranked path/range rows, not MCP Search/Read payloads.

## Residual inventory and language boundaries

The refreshed [130-file inventory](issue-55-corpus-inventory-v5.tsv) records committed-byte hashes, live Han locations, field paths, ownership, and disposition at the v5 source snapshot. No unclassified `TRANSLATE_*` disposition remains. Remaining language-bearing rows are explicitly classified as multilingual terms and official localized names, historical source paths/evidence, preserved user-input or code examples, frozen research/evidence, ownership holds, localized edges, or outside the C2 Knowledge scope. These are not a completion percentage.

Formal C2 Search→Read identity/payload, complete pagination, independently adjudicated evidence path/range coverage, unsupported/no-evidence controls, and production-model admission remain `NOT_RUN`. No alias, query, K, candidate limit, threshold, or label was tuned.

## Local verification

- `python tests/kbruntime/test_knowledge_corpus_versions.py` — 8 tests passed.
- `python tests/kbruntime/test_mcp_release_corpus.py` — PASS: 130 v5 files / 3,040 chunks and frozen B2 130 files / 3,036 chunks; package/archive checks and three UTF-8 paths passed.
- `python knowledge/tools/build_index.py --check` — PASS.
- `python tools/check_manifest.py` — PASS, 419 entries.
- `python knowledge/tools/check_kb.py --json` — 0 errors / 335 warnings; no warning was suppressed.
- `git diff --check` — PASS.

Exact-head GitHub Actions have not yet been checked for the v5 documentation head. PR #58 remains Draft; no merge, release, deployment, or live-index activation is authorized.
