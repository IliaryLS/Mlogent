# Issue #55 — Batch 06: English KB paths and multilingual retrieval baseline

Batch 06 follows independent Review feedback on PR #58. It syncs the merged #60 baseline, repairs deterministic navigation generation, advances ownership-safe KB path and prose migration, updates the canonical-en candidate pin, and records a paired English/Chinese retrieval baseline. PR #58 remains Draft; no production index, service, or deployment was changed.

## Main sync and navigation

- Merged `origin/main` after #60 commit `98dcf4b9d5837943a43ac04ec5f0d598c4e7209f`. Local merge commit: `caef1c6`. The merge preserves #60 workflows, Ops integration, tests, and auth contracts.
- `knowledge/tools/build_index.py` now sorts rendered POSIX paths explicitly. `WindowsPath` ordering is case-insensitive, which could otherwise produce an OS-dependent evidence order.
- Regenerated `knowledge/index.json`. Its expected changes are the 12 migrated article paths, the `en_titles.json` and `CHEAT.md` byte counts, W11/W12 line counts (+1 each), and the generated timestamp. No other navigation ordering or article metadata was changed. The generator check is recorded with the validation results below.
- Updated route references, English title/navigation data, quick reference links, glossary/evidence links, and the kbgrep path expectation. The path registry is [issue-55-english-paths.tsv](issue-55-english-paths.tsv).

## Ownership-safe domain migration

Moved 12 indexed articles: E01, E02, E04, and E06 in `01-execution`; M01–M06, M08, and M11 in `06-mlog`. The 12 document IDs and their English paths are registered. E03 and M07 remain with the open #47 article owner. E05 remains at its current path because #25's runtime test owns a direct path reference. No #25- or #47-owned files were edited.

Translated 18 explanatory snippets/comments across the eligible article set. Technical values, claims, machine identifiers, and evidence IDs were preserved. Localized example text that functions as source evidence remains intact. One active relative link from P09 to M08 was repaired after M08 moved.

The registry now records 12 `migrated: Batch 06` entries, three ownership holds, and the independently migrated `DOC.REPO.STRUCTURE.001` from Batch 05. Historical path snapshots remain unchanged.

## Candidate corpus pins

| Pin | Batch 06 candidate | Frozen baseline |
|---|---|---|
| Version | `canonical-en-v1` | `b2-v1` |
| Source files | 130 | 130 |
| Corpus SHA-256 | `8aa27936607e31554a28fe8f02038eb817e14c560d2a9126ba3e2a88796c42a2` | `6319a0a6bb8a73068c811074a972de7d37cb3182b7b4fa70a1b715b5aeb41e99` |
| Retrieval input files | 11 | Frozen under the existing B2 pin |
| Retrieval input SHA-256 | `2a9f2e4b7a925baa2abff2550fa212860b55a18f54c81d880ab33a153b61eef5` | Unchanged |

The B2 pin and its source inputs were not changed. The canonical-en pin covers the candidate corpus only; it does not activate or publish an index.

## Isolated multilingual retrieval baseline

The machine-readable result is [issue-55-multilingual-evaluation.json](issue-55-multilingual-evaluation.json). It records source revision `c0c7290aceacc8957ceb864da85d016e6b07cb2b`, candidate and retrieval-input digests, dataset digest, query settings, timings, and top-six paths/ranges.

- Dataset: 24 fixed queries in 12 English/Chinese pairs, all targeting the 12 migrated articles.
- Index: 3,036 chunks built in a temporary SQLite FTS5 trigram database from the pinned candidate sources; no vectors, network access, model download, or production/runtime database.
- Retrieval: the repository Sparse FTS kernel, candidate limit 64, `k=6`, file/record grouping enabled, ASCII identifier boost and controlled aliases disabled, reranking disabled.
- Quality: English hit@1 `6/12`, hit@3 `11/12`, hit@6 `11/12`, MRR `0.6806`; Chinese hit@1 `2/12`, hit@3 `5/12`, hit@6 `7/12`, MRR `0.3222`. Both members of a pair hit by rank 6 in `7/12` pairs.
- Misses at rank 6: English `MIG.0007.EN`; Chinese `MIG.0001.ZH`, `MIG.0005.ZH`, `MIG.0007.ZH`, `MIG.0010.ZH`, and `MIG.0011.ZH`.

This is a path-coverage baseline, not an answer-correctness or Search→Read acceptance result. `fastembed` is unavailable locally. The full runtime admission path rejected the FTS-only database with `index settings differ from the reviewed corpus pin`: admission expects the pinned embedding profile and dimensions. The evaluator therefore builds an isolated FTS-only database and calls the Sparse kernel directly; it does not fake admission metadata or bypass a runtime gate. The current alias-free Sparse baseline has a clear Chinese-to-English retrieval gap. Any cross-language retrieval integration remains with the #25 runtime owner.

## Schema warning baseline

`check_kb --root knowledge --all --json` reports zero errors and the existing 333 warnings, with per-code delta zero: `W_DATA_RECORD=1`, `W_NO_COUNTEREXAMPLE=88`, `W_NUM_NO_SOURCE=206`, `W_SRC_FORMAT=32`, `W_TOKENS_MISSING=5`, `W_TOKENS_STALE=1`. No warning was filtered or suppressed.

## Local validation and remaining release gates

| Gate | Result |
|---|---|
| `python knowledge/tools/build_index.py --check` | PASS; generated navigation matches the index. |
| `python knowledge/tools/check_kb.py --root knowledge --all --json` | PASS; 0 errors, 333 warnings, warning-code delta 0. |
| Candidate source and retrieval-input pin validation | PASS; 130 files and 11 retrieval inputs match the recorded digests; frozen B2 digest unchanged. |
| `python tools/check_manifest.py` | PASS; 417 files match the manifest. |
| `python -m unittest discover -s tests/kbruntime -p test_knowledge_corpus_versions.py -v` | PASS; 8 tests. |
| `python tests/kbruntime/test_mcp_release_corpus.py` | PASS; canonical-en-v1 and frozen B2 release checks, with exactly three ownership-held non-English KB paths. |
| `python tests/kbgrep/run_kbgrep_tests.py` | PASS; 16 tests. The existing test script emits a `ResourceWarning` for an unclosed file while passing. |
| `git diff --check` | PASS. |
| Paired multilingual Sparse evaluation | PASS; 24 queries / 12 pairs. Metrics and limitations are listed above. |

Full runtime index admission and Search→Read remain unverified because the local environment lacks `fastembed`, and the FTS-only index does not meet the pinned embedding profile. This Draft is not ready to merge or deploy.

## CI integration follow-up

The first exact-head runs on `5cab614a137248f46554386e042c7c4e5a5be620` exposed two migration integration gaps:

- Ubuntu Gates failed in the Knowledge Quality manifest check because historical pilot and review evidence paths were validated against the current checkout after their documents moved. Validation now reads the frozen B2 source for inherited pilot rows and the exact Git revision recorded by each review row. References without a recorded source revision remain explicitly listed as stale and block freezing; they are not redirected to translated files. The ledger and frozen benchmark data remain unchanged.
- Windows CI failed because `knowledge/INDEX.en.md` still contained the prior Chinese basenames for the 12 moved articles. The generated index was refreshed from `knowledge/tools/gen_index_en.py`; its links and English navigation checks now pass locally.

The multilingual evaluation's `source_revision` identifies the exact tree used for its isolated retrieval run. These follow-up changes affect generated navigation and historical-evidence validation only; the pinned corpus, retrieval inputs, query set, and metrics above are unchanged.

| Follow-up check | Result |
|---|---|
| `python knowledge/tools/gen_index_en.py` | PASS; 87 articles, 0 missing titles, 0 stale entries. |
| `python tests/glossary/run_glossary_tests.py` | PASS; 9 tests. The existing reader helper emits `ResourceWarning` messages for unclosed files. |
| `python tests/kbruntime/run_kb_runtime_tests.py` | PASS; 24 tests after committing the English path assertions. |
| `python tools/check_manifest.py` | PASS; 417 files match after regeneration. |
| `python tests/kbruntime/test_knowledge_quality_gates.py` | Local run reaches the historical-source checks, then stops because this optional checkout lacks `Mindustry-Source/core/src/mindustry/logic/LStatements.java`. The Ubuntu workflow checks out the pinned source tree; exact-head rerun is pending. |
| Focused `unittest` subset for quality-gate and historical-path rules | PASS; 4 tests, including pinned-path validation and explicit stale handling. |
| `git diff --check` | PASS; only Git's CRLF normalization notice for this report. |
| Updated-head Ubuntu Gates / Windows CI | PASS on exact code head 3086d76449e33240ed80449661b405899ba583dd; run links and prior failure details are recorded below. |

The rerun on ea0375ab2455e276e4a4f80600c05c5339448343 passed Windows CI, the isolated SDK check, and Linux OAuth/MCP/Ops integration. Ubuntu then exposed three active Knowledge Runtime assertions still opening old Chinese M02/M05 paths. The assertions now use the English paths; run_knowledge_quality_b2.py retains the original paths because it reads the frozen B2 snapshot.

All exact-head workflows passed on 3086d76449e33240ed80449661b405899ba583dd: [Ubuntu Gates](https://github.com/IliaryLS/Mlogent/actions/runs/48716394018), [Windows CI](https://github.com/IliaryLS/Mlogent/actions/runs/48716393967), the isolated MCP SDK check (run 48716394018), and [Linux OAuth/MCP/Ops integration](https://github.com/IliaryLS/Mlogent/actions/runs/48716393975).

No production corpus or active index was changed. No schema warning was suppressed; the established 333-warning baseline is unchanged.
