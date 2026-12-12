# Issue #55 — Stage B, Batch 02

**Status:** prepared for independent review; no merge, release, publication, or production change.

This is a small, non-overlapping corpus batch after the focused runtime fix and exact-head gates passed. It translates three explanatory source labels in existing English articles. No article path, route, ID, fact, formula, code example, source anchor, or evidence reference changes.

| Article ID | Path | Previous file SHA-256 | Candidate file SHA-256 | Edited span |
| --- | --- | --- | --- | --- |
| `WORLD.BLOCKS.001` | `knowledge/02-world/W01-blocks-multiblock-anchor.md` | `65394ca7f97989ad20a29530a65cd939dd81900dcf5d784f58fa7d21c5c4603e` | `48ccba7b44c45d887cc09d7359f17d7011c9d6f1daf00521b2319d3df865a74c` | `jar 反射，447 blocks` → `JAR reflection; 447 blocks` |
| `WORLD.POWER.001` | `knowledge/02-world/W03-power.md` | `96221440d9cb0f9be669e91f3f9d5552e8bd1c582ea8380ff47eb545c3789ddd` | `3a72b1fa53122376f4d0f5dacc388acbdc2e2ed0847aa53ba818ba2ba013d2b7` | `jar 反射，129 个 hasPower 方块` → `JAR reflection; 129 blocks with hasPower` |
| `WORLD.HEAT.001` | `knowledge/02-world/W05-heat.md` | `b4f1a498b3d20e22b20562f35d11212bb8bd023c8c02bbf1e2e8c1a31a2f8a59` | `583d4883ac44262bd9dd21597abe7a39deb97f7607f735644b5b37bb63309405` | `地板 heat 属性` → `floor heat attributes` |

The prior hashes are from the reviewed Batch 01 candidate head `bfd598cc5ba90189c2483a6c0bfa149406af4826`. The translated labels are descriptive notes, not original game/source excerpts. Counts `447`, `129`, and source line range `318-381` are unchanged. The source paths and all code fences are byte-for-byte identical; article line counts remain 176, 202, and 243 respectively. Existing Chinese comments inside source and code examples remain intact.

## Candidate corpus identity

| Snapshot | File count | Corpus SHA-256 | Retrieval input SHA-256 |
| --- | ---: | --- | --- |
| Batch 01 checkpoint | 130 | `e395878933de305fdac37aec0c1028051541fe26a3b6f9ac129c8bbc9f7c9d40` | `379cd69f934707d2a6178d899b71ee4308bafd970dcfe0242785237adbd0d88a` |
| Batch 02 candidate | 130 | `97a64b9fb5e19cf6623d8e42e4b31d9431779a05a5afd16d8b52d5738e9fa511` | `379cd69f934707d2a6178d899b71ee4308bafd970dcfe0242785237adbd0d88a` |

The article byte changes advance the `canonical-en-v1` source digest. The retrieval-input digest stays the same because `knowledge/CORPUS-VERSION`, `knowledge/index.json`, and the nine `data/game/` retrieval inputs did not change. The frozen `b2-v1` manifest and its five evaluator inputs remain unchanged.

## Reconciliation after upstream merges

Stage A inventory remains pinned to `28e85027b639d4ec5f689521d6389bce012ebbe3` and records 953 baseline paths. The current PR base is `28fa9a17ec1b2d229ccb2979b7cd8ead78291f9f` with 944 tracked paths. Comparing those trees gives 13 deletions, 18 modifications, and four additions. The 68 original `DEFER` rows reconcile as follows:

| Baseline `DEFER` rows | Removed | Modified | Unchanged |
| ---: | ---: | ---: | ---: |
| 68 | 13 | 10 | 45 |

The 13 removed rows are the downstream retirement files removed in merged PR [#57](https://github.com/IliaryLS/Mlogent/pull/57); none are migrated or translated here. The 10 retained changed `DEFER` rows are `deploy/modelscope/README.md`, `deploy/modelscope/service-metadata.json`, `gate.py`, `tests/mcphttp/run_mcp_http_tests.py`, `tools/mlog_acl.py`, `tools/mlog_mcp.py`, `tools/mlog_mcp_http_profiles.py`, `tools/mlog_resource_policy.py`, `tools/mlog_resource_scheduler.py`, and `tools/rules_export.py`. The four post-baseline additions are `docs/PR28-本地集成验收报告.md`, `docs/issue-56-repository-boundary-audit.md`, `tests/mcphttp/test_v2_tool_consolidation.py`, and `tools/mlogent/mcp/router.py`; these are outside this batch.

## Ownership recheck

Open heads were rechecked on 2026-12-10. PR #25 is open at `f134a9cc78f18036e9036bed13fb7ab23b5e0e39` and touches Knowledge Runtime/retrieval tests plus the shared generated repository manifest; none of this batch's articles or runtime files overlap. PR #47 is open at `3ec4c95b55bca68cb232779d6a0f21672294be1a` and changes E03, M07, P05, and P08, not these articles. PR #54 is open at `07d03ae7ede17ce4ee89b8ab4e4422719db7cfcc` in `research/knowledge-audits/`. PR #60 is open at `b10e0df18550a3378d758f5459d9b677160e4732` and changes workflow/ops transport files plus the same generated repository manifest. PR #28 is closed. No overlapping source or implementation file was edited; `MANIFEST.repo.sha256` is regenerated as required and remains a shared generated-file integration point.

## Checks

- Article IDs, paths, line counts, and code fences compared against the preceding candidate: PASS.
- Candidate corpus count and source digest computed from selected files: 130 files, `97a64b9fb5e19cf6623d8e42e4b31d9431779a05a5afd16d8b52d5738e9fa511`.
- Retrieval input validation: PASS; digest remains `379cd69f934707d2a6178d899b71ee4308bafd970dcfe0242785237adbd0d88a`.
- `python tests/kbruntime/test_knowledge_corpus_versions.py`: 8 passed.
- `python tests/kbruntime/test_knowledge_quality_b2.py`: 10 passed against the frozen B2 snapshot.
- `python tests/kbruntime/test_final_answer_quality_eval.py`: 16 passed against the frozen B2 inputs.
- `python tests/kbruntime/test_mcp_release_corpus.py`: PASS with `core.quotePath=true`; canonical and content-equivalent B2 packages each published 3,036 chunks and the 15 UTF-8 article paths round-tripped.
- `python tests/kbruntime/test_mcp_knowledge_access.py`: 49 passed, 2 skipped for unavailable Windows symlink privileges.
- `python knowledge/tools/check_kb.py --root knowledge --all`: PASS, zero errors and 333 warnings. `python knowledge/tools/check_en.py`: 103/103 clean.
- `python gate.py`: 57/62 passed, four optional skips, one warning because the local active SQLite index is absent.
- `python tests/kbruntime/run_kb_runtime_tests.py`: 24 passed from a clean committed tree.
- `python tools/check_manifest.py`: 411 files match `MANIFEST.repo.sha256`.
- Exact-head CI passed on `d4d411f48912de175bbea0156dba9ff2f48bd88a`: [Ubuntu Gates](https://github.com/IliaryLS/Mlogent/actions/runs/48576752569) and [Windows CI](https://github.com/IliaryLS/Mlogent/actions/runs/48576752469).

The corpus digest above is the Batch 02 checkpoint. Batch 03 advances the candidate `canonical-en-v1` snapshot; see [issue-55-batch-03.md](issue-55-batch-03.md) for its current pin and source changes.
