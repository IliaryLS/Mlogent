# Batch 17 — Knowledge Runtime corpus description candidate

Status: `canonical-en-v2` is a reviewable candidate on Draft PR #58. No release, production-index activation, deployment, or merge occurred.

See the [130-file corpus inventory](issue-55-corpus-inventory.tsv) and the [candidate plan](issue-55-corpus-candidate-plan.md) for baseline hashes, ownership dispositions, versioning, and acceptance limits.

## Scope

This batch follows the 2026-12-11 Issue #55 scope amendment and the accepted Stage A inventory. It translates only the three eligible Knowledge Runtime data-description surfaces:

- `knowledge/00-data/formulas.json`: all 19 records' natural-language labels, explanations, variable descriptions, examples, and descriptive provenance; equations, values, units, source locations, IDs, and verification fields are retained.
- `knowledge/00-data/src_anchors.json`: 72 Chinese notes across 75 generated anchors, plus the table note. Three identifier-only notes were already English.
- `knowledge/00-data/turret_shots.json`: 13 Chinese patterns across 28 records, plus the table note. Existing English patterns are retained.

The note and pattern strings in `knowledge/tools/extract_src.py` and `knowledge/tools/gen_turret_shots.py` were synchronized with their generated JSON. The source tree required to execute either generator (`Mindustry-Source`) is absent from this checkout, so generator execution is `NOT_RUN`. Direct parity checks confirm all 75 anchor notes and 28 pattern strings match the generator definitions, and every non-description generated field remains unchanged.

The candidate changes no corpus path or article ID. `knowledge/index.json` was regenerated to update the `bytes` values for the three changed JSON files; its navigation paths, article IDs, schema keys, and counts remain unchanged. The generator timestamp and three byte counts account for the index diff.

## Candidate and paired evaluation

The Draft branch selects `canonical-en-v2` with 130 files, corpus SHA-256 `4adc48d2407a54ece95c2d2de1df0c44915d4ea6ee91791ec6618ee79c1aced3`, and 11 retrieval inputs at SHA-256 `8cb82d7af2dbf840fae1317f80f37e63b50c375489f74c6372e1c135aeb9205c`. Frozen `canonical-en-v1` remains pinned at `8aa27936607e31554a28fe8f02038eb817e14c560d2a9126ba3e2a88796c42a2`; frozen `b2-v1` remains at `6319a0a6bb8a73068c811074a972de7d37cb3182b7b4fa70a1b715b5aeb41e99`.

The candidate run is [`issue-55-multilingual-evaluation-v2-candidate.json`](issue-55-multilingual-evaluation-v2-candidate.json), generated at clean source revision `761263c3c2e232d9547cdf00f1b83af4ac060e1d`. It used the same 24-query dataset (`b09ad387c0fc892055e8942f8c2b9bc520dee006474fe54264ea9b5463e4c984`), FTS5 trigram Sparse kernel, K=6, candidate limit 64, no alias expansion, ASCII boost off, dedupe on, reranking off, and temporary FTS-only storage as the frozen v1 run.

| Locale | Metric | Frozen v1 | Candidate v2 |
|---|---|---:|---:|
| EN | Hit@1 / Hit@3 / Hit@6 | 6/12 / 11/12 / 11/12 | 6/12 / 11/12 / 11/12 |
| EN | MRR | 0.6806 | 0.6806 |
| ZH | Hit@1 / Hit@3 / Hit@6 | 2/12 / 5/12 / 7/12 | 2/12 / 5/12 / 8/12 |
| ZH | MRR | 0.3222 | 0.3361 |
| Paired EN and ZH | Both hit at 6 | 7/12 | 7/12 |

One Chinese target changed from a miss to rank 6 (`MIG.0007.ZH`); no target rank worsened. Five ZH top-6 path orderings changed. Both versions produced 3,036 chunks.

The selector-derived inventory gives v1 corpus source size as 2,469,912 bytes; v2 measures 2,473,002 bytes. The fixed queries total 1,437 UTF-8 bytes in both runs. Compact serialized top-6 path/range rows measure 15,968 bytes for v1 (derived from the frozen report) and 15,779 bytes for v2. The candidate temporary SQLite file measured 13,148,160 bytes. V1 total query time was 0.673 s and v2 was 0.720 s; v2 mean/p95 per-query latency was 29.942/36.235 ms. V2's temporary index build was 1.173 s. The frozen report's 0.991 s build field is mislabeled as including pin checks; the archived runner starts that timer after validation. One-run timings are diagnostic and host dependent.

This is exploratory path-hit evidence, not answer evaluation or formal C2 acceptance. The 24-row dataset has no expected-no-evidence controls. Canonical Search → Read identity/payload, full pagination, evidence path/range adjudication, unsupported controls, and production-model index admission remain `NOT_RUN` under their owners. No conclusion that C2 passes is made.

## Validation

- `python knowledge/tools/check_kb.py --root knowledge --all --json` — PASS, 0 errors and the same 333 existing warnings; no warnings were suppressed.
- `python knowledge/tools/build_index.py --check` — PASS after regenerating `knowledge/index.json`.
- `python tools/check_manifest.py --write` and `python tools/check_manifest.py` — PASS, 419 files.
- `python tests/kbruntime/test_knowledge_corpus_versions.py` — PASS, 8 tests.
- `python tests/kbruntime/test_mcp_release_corpus.py` — PASS for the 130-file `canonical-en-v2` candidate and frozen B2 archive; each isolated package built and published 3,036 temporary chunks.
- `python tests/kbruntime/evaluate_issue55_sparse_multilingual.py --corpus-version canonical-en-v2 --output docs/issue-55-multilingual-evaluation-v2-candidate.json` — PASS; isolated Sparse evaluation only.
- `python -m py_compile` for the modified registry, evaluator, release gate, and generator files — PASS.
- `git -c core.whitespace=cr-at-eol diff --check` — PASS; several source/generated JSON files retain their existing CRLF line endings.
- Exact-head GitHub Actions — pending this commit's push; no result is claimed here.

The generated `（N 条）` data-summary heading in `tools/kb.py` remains untouched because that runtime file is in the active PR #25 change set. No PR #25 implementation file or PR #47 held article was changed. `MANIFEST.repo.sha256` was regenerated for this branch's changed files; after integrating #25, regenerate it again against the combined tree.

PR #58 remains Draft and open. Frozen B2 and v1 history are retained. No threshold, query, alias, ranker, production index, infrastructure, release, or deployment change was made.
