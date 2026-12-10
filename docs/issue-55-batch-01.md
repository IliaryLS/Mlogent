# Issue #55 — Stage B, Batch 01

**Status:** prepared for independent review; no merge, release, publication, or production change.

This is the first small English corpus batch after the Stage A architecture and migration sequence were accepted in PR #58 review. It changes three explanatory source labels and one localized rendering of the same numeric value, all outside code blocks. Article identity, path, index route, facts, formulas, and line count stay the same.

| Article ID | Path | Previous file SHA-256 | Candidate file SHA-256 | Edited span |
| --- | --- | --- | --- | --- |
| `WORLD.BLOCKSTATE.001` | `knowledge/02-world/W11-block-state.md` | `5b5119d26ffe90eab764319206a64409edcd4f7b2ec780ed5bb1c69683f1b4af` | `a44cda085f483a14ccbafd6da90b9b787f95354a67b2934f67afba1db0fa8aef` | Source descriptions for the 447-row reflection table and cross-tabulated values |
| `WORLD.SANDBOX.001` | `knowledge/02-world/W12-sandbox-editor.md` | `d673f7d61259d8b8b9181f1b0c6b30b5804eb73db0545d2c8a7962711c4a3ac2` | `d2aea0663133310929b6cfe8d7774408d81f5147b3274fdcc75ca3d1217c1929` | Source descriptions for the 447-block reflection tables; `100 万/s` rendered as the same numeric value `1,000,000/s` |

The previous hashes match these two paths in the Stage A baseline commit `28e85027b639d4ec5f689521d6389bce012ebbe3`. No indexed path moved, so no article link, JSON citation, or benchmark line range was rewritten. Code blocks, identifiers, source anchors, other numeric values, and the `knowledge/index.json` routes were preserved.

## Corpus and retrieval identity

The candidate marker is `knowledge/CORPUS-VERSION` with value `canonical-en-v1`.

| Version | File count | Corpus SHA-256 | Retrieval input SHA-256 |
| --- | ---: | --- | --- |
| Frozen `b2-v1` | 130 | `6319a0a6bb8a73068c811074a972de7d37cb3182b7b4fa70a1b715b5aeb41e99` | Historical pin; legacy retrieval-input digest was not recorded |
| `canonical-en-v1` | 130 | `e395878933de305fdac37aec0c1028051541fe26a3b6f9ac129c8bbc9f7c9d40` | `379cd69f934707d2a6178d899b71ee4308bafd970dcfe0242785237adbd0d88a` |

The canonical retrieval digest covers `knowledge/CORPUS-VERSION`, `knowledge/index.json`, and all nine files under `data/game/`. Its pinned index settings are schema `2`, chunker `kb-chunker-v3`, embedding model `BAAI/bge-small-zh-v1.5`, 512 dimensions, and data record text version `record-content-v2`. Stage C still owns evaluation and selection of English lexical and embedding settings; this pin records the settings used to build the current index format.

The corpus digest above is the Batch 01 checkpoint. Batch 02 advances the candidate `canonical-en-v1` source snapshot; its current pin and file-level changes are recorded in [issue-55-batch-02.md](issue-55-batch-02.md).

## Frozen B2 provenance

The `knowledge_quality_b2_manifest.json`, its five frozen input files, the B2 slice, and B2 report artifacts were not modified. A `.git`-free archive of `28e85027b639d4ec5f689521d6389bce012ebbe3` reproduces all 130 B2 corpus records and the manifest SHA-256, and all five manifest input-file digests match. This verifies content equivalence for the frozen inputs; it does not rerun or revise the B2 scores. The exact historical scoring replay remains blocked as recorded in the review because the original evaluation artifacts are not available in this checkout.

## Checks

- `python tests/kbruntime/test_knowledge_corpus_versions.py` — 8 passed.
- `python tests/kbruntime/test_knowledge_quality_b2.py` — 10 passed against the archived content-equivalent B2 snapshot; the live canonical source is refused by the B2 evaluator.
- `python tests/kbruntime/test_final_answer_quality_eval.py` — 16 passed against the archived B2 corpus and frozen source inputs.
- `python tests/kbruntime/test_mcp_release_corpus.py` — passed. Default build and publish selected `canonical-en-v1` for the candidate package, then selected `b2-v1` from an extracted, `.git`-free B2 package; both isolated indexes contained 3,036 chunks.
- `python tests/kbruntime/test_mcp_knowledge_access.py` — 49 passed, 2 skipped. Both skips require Windows symlink privileges. This includes full and Compact structured lookup plus explicitly degraded keyword lookup from the verified pin when no index exists; a present but unreadable database still fails closed.
- `python tests/kbruntime/run_kb_runtime_tests.py` — 24 passed.
- `python gate.py` — 57/62 passed, 4 optional skips, 1 warning because the local active SQLite index is absent.
- `python knowledge/tools/check_kb.py --root knowledge --all` — PASS with 333 warnings; no schema errors.
- `python knowledge/tools/check_en.py` — 103/103 clean.
- `python tools/check_manifest.py` — 411 repository files match `MANIFEST.repo.sha256`.
- Local `python tests/kbruntime/test_knowledge_quality_gates.py` — blocked by the optional `Mindustry-Source/core/src/mindustry/logic/LStatements.java` checkout being absent; the GitHub gates workflow fetches the pinned source checkout.
- Ubuntu Gates first exposed Git's non-ASCII `ls-tree` quoting in the B2 package test. After the NUL-delimited path fix, both exact-head workflows passed on `bfd598cc5ba90189c2483a6c0bfa149406af4826`: [Ubuntu Gates](https://github.com/IliaryLS/Mlogent/actions/runs/48571861562) and [Windows CI](https://github.com/IliaryLS/Mlogent/actions/runs/48571861624).
