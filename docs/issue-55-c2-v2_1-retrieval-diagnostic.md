# canonical-en-v6 C2 v2.1 provenance and retrieval diagnostic

Date: 2026-12-12
Disposition: **strict C2 FAIL; PR #58 remains Draft.**

This record responds to [Review #6311394729](https://github.com/IliaryLS/Mlogent/pull/58#pullrequestreview-6311394729). It preserves the v1 and v2 manifests and reports. The v2.1 manifest describes the later source review as a correction after v1 retrieval results were available; it does not describe a blind experiment. The manifest pins the prior v1/v2 artifact hashes and the runner verifies those hashes using LF-normalized bytes on Windows and Linux.

## Run artifacts

- [Strict C2 baseline report](issue-55-c2-canonical-en-v6-report-v2_1.json) — archived LF-normalized SHA-256 `c328dc0b1be2ece20a754072a594e52f37aa91fc24fc55fa18a8717ba8f05efb`; raw runner output SHA-256 `4b6bce495663811f6cae6ca3feb200ce88240dba9749bafe757a455a43d08911`.
- [Generic bilingual expansion candidate report](issue-55-c2-canonical-en-v6-generic-expansion-v2_1.json) — archived LF-normalized SHA-256 `e69f25692d6c6dc7c9cbd3cbf2751fee6b61d9798213c3eb9ce4ef0bed2d2c3f`; raw runner output SHA-256 `b85abd09ea3d6d55faaf85b7064399ff007b04927471abccba946cf41cb1bf6a`.

Both are full sanitized runner outputs, archived with LF line endings. They contain no credential, query text, evidence body, or generated answer.

## Source and index provenance

| Input | Identity |
| --- | --- |
| Clean, remotely accessible source revision | `7dcbd3cf7e5041d06c39bdd6cfe0d10e5e89d81c` |
| Source tree SHA-1 | `943d8ee181e188f992e6d92624cda709a4d5c525` |
| Candidate evidence adjudication source revision | `5f8cbf4bc915780c3235c944a69babed0ee0d1fc` (`candidate.source_revision` in the v2.1 manifest) |
| C2 runner Git blob | `tests/kbruntime/run_mcp_remote_acceptance.py` — `2469bac33bbf10d545ff98fa5abb42a7af10ecbc` |
| Retrieval kernel Git blobs | `tools/kb.py` — `e7ae350bc3631b79039a7c522f964b9056b6fc01`; `tools/cjken.py` — `a3c3216983debcad9e3e32b070125b8f06e28bd2`; `tools/mlogent/mcp/queries.py` — `cf514bc3ceb54f06d2928ba34fac01e8e3666344` |
| Terminology source Git blobs | `tools/official_terms.py` — `b7f24312817d887c380f55a600ee1afde6f80154`; `data/game/aliases.json` — `f0a852ff534c50a009ec490ff1de1666710e01dc` |
| Candidate evidence manifest | `canonical-en-v6-c2-evidence-v2.1.0`, SHA-256 `9c7eeb5b8f0babecce38e1528a896f0a4c89901f56a56bd4a0a8e195029ddcd9` |
| Frozen Calibration slice | SHA-256 `4c3557cef88d1c97999fa4f3a77db674d019e4827bf682a0786ad4ecb90e3d1e` |
| canonical-en-v6 corpus | 130 files; SHA-256 `152d3f990c1a44fdf740398f044bccf38a2b574153ddfe87042b2f2125a933aa` |
| Retrieval Input Pin | SHA-256 `98b8a63067bf3dccd55d79b3cd55a16ce56ad15d59e87082dcb9099f82f62153` |
| Isolated SQLite index | 22,478,848 bytes; SHA-256 `1ab7efb62a420327e1f244e15c3fb51f85434478cc85c68d629e6fbb856d8146` |
| Index metadata | SHA-256 `8f96d70143577af606be886bffe45745e583108b685426c4c7ebbe4d0c663836`; 3,070 chunks and 3,070 FTS rows |
| Ordered chunk and vector digest | `9eb716b04dc063e4612e571cac40ed792112173266bcc351a4df4385e5078022` |

### Adjudication source and execution source

The two source revisions serve different purposes. The v2.1 manifest's `candidate.source_revision` (`5f8cbf4bc915780c3235c944a69babed0ee0d1fc`) is the source snapshot used to adjudicate and validate candidate evidence. The paired C2 execution used the clean, remotely accessible source revision `7dcbd3cf7e5041d06c39bdd6cfe0d10e5e89d81c` (tree `943d8ee181e188f992e6d92624cda709a4d5c525`). The archived manifest and reports are historical evidence and were not rewritten to make these revisions appear identical.

The complete Git trees differ at exactly these 12 paths:

- `MANIFEST.repo.sha256`
- `docs/issue-55-c2-canonical-en-v6-report-v1.json`
- `docs/issue-55-c2-canonical-en-v6-report-v2.json`
- `docs/issue-55-multilingual-paired-ablation-v6-v1.json`
- `docs/phase2.3c-ecs-sparse-acceptance.md`
- `tests/kbruntime/build_issue55_v6_evidence_manifest.py`
- `tests/kbruntime/evaluate_issue55_sparse_multilingual.py`
- `tests/kbruntime/final_answer_quality_slice_canonical_en_v6_evidence.json`
- `tests/kbruntime/final_answer_quality_slice_canonical_en_v6_evidence_v2.json`
- `tests/kbruntime/final_answer_quality_slice_canonical_en_v6_evidence_v2_1.json`
- `tests/kbruntime/run_mcp_remote_acceptance.py`
- `tests/kbruntime/test_mcp_remote_acceptance.py`

None of those differences is under `knowledge/` or in the retrieval runtime/input files `tools/kb.py`, `tools/cjken.py`, `tools/mlogent/mcp/queries.py`, `tools/official_terms.py`, or `data/game/aliases.json`. The runner requires the adjudication revision to resolve to a Git commit; for each candidate evidence reference it checks that the cited file at that revision has the same SHA-256 as the current v6 source, then validates its stable document ID, line range or record selector, content digest, and evidence-role flags. It separately validates the current v6 corpus and Retrieval Input Pin. This establishes that the cited article bytes are shared across the adjudication and execution snapshots; it does not assert that the full source trees are identical.

The index metadata binds to the clean source revision and corpus pin. The ordered digest covers `id`, `path`, line bounds, kind, heading, text, vector bytes, metadata JSON, and content hash for all chunk rows. The v6 index retains cached embeddings; vector bytes matched the prior isolated index, and no embedding regeneration occurred. This validates the Sparse/FTS path only; Dense and Hybrid retrieval remain unverified.

## Controlled C2 comparison

Both runs used the same source revision, isolated index, v2.1 manifest, 15 Calibration rows, `k=3`, 2.1-second minimum interval, strict 1.0 semantic coverage threshold, and 45-call ceiling. Each run used 44 calls.

| Measure | Baseline | Generic expansion candidate |
| --- | ---: | ---: |
| Strict result | FAIL | FAIL |
| Semantic evidence coverage | 9/10 (0.90) | 9/10 (0.90) |
| `AMB-V1-003` | Miss | Miss |
| Complete selected Reads | 14/14 | 14/14 |
| Expected no-evidence control | 1/1 correct no-hit | 1/1 correct no-hit |
| Tool calls / limit | 44/45 | 44/45 |
| Transport, protocol, or tool failures | 0 | 0 |
| Top-3 changes | — | None across all 15 rows |

The only strict C2 failure remains `AMB-V1-003`. Read integrity describes the Search-selected references actually read; it does not turn the path/range mismatch into a semantic pass. Final-answer generation and independent Validation were not run.

## `AMB-V1-003` FTS and rank findings

The frozen question is `这个标着 24 的单位能上普通载荷传送带吗？`. `official_terms.lookup` maps `载荷传送带` to `payload-conveyor`; `cjken.expand` supplies `payload-conveyor payload conveyor`. The active FTS query is the disjunction of these terms and the CJK trigrams:

```text
这个标, 个标着, 的单位, 单位能, 位能上, 能上普, 上普通, 普通载, 通载荷,
载荷传, 荷传送, 传送带, 送带吗, payload-conveyor, payload, conveyor
```

The literal `24` is not an FTS term. This wording has no configured conjunctive boost, and the hyphenated payload alias does not trigger `_ident_terms` ASCII identifier weighting. Without the bilingual alias terms, W08 does not enter the first 40 lexical candidates. With the current alias expansion, W08 enters the runtime `kb.search` candidate list:

| W08 chunk | Baseline rank | Generic expansion rank |
| --- | ---: | ---: |
| lines 48–56 | 7 | 7 |
| lines 41–47 | 27 | 13 |

The target Top-3 remains `GLOSSARY.md:427–454` at rank 1 and two chunks from W15 at ranks 2 and 3 (`140–158`, `121–139`). W15 therefore consumes two of the three slots. Adding the general Chinese-to-English terms `unit can fit` improves the second W08 chunk's broader rank, but neither required W08 chunk reaches Top-3 and the formal score does not change.

The adjudicated W08 range 44–53 crosses the two chunk boundaries. Lines 41–47 overlap four of the ten expected lines; lines 48–56 overlap six. The runner's 80% coverage rule requires both chunks. The live Top-3 contains neither, so this remains a real retrieval miss. The W08 target text and evidence range were not changed.

The candidate policy was evaluated only in an isolated loopback wrapper, SHA-256 `8753cb5e78187e0d01e32ed76a03938af420f943efaca07d96e79802e4c48d7d`. It adds `unit` for `单位` and `can fit` for `能上`, without benchmark-ID or exact-question routing. It did not change any Top-3 row or the strict result, so it is not selected or frozen. No Validation sample was inspected.

The separate multi-page/selector regression uses server-issued fixture references with a patched fixture snapshot. It verifies real HTTP Read behavior; it is not an end-to-end live-index Search demonstration. The C2 run itself used single-page Reads.

## Controlled multilingual ablation for the PR summary

The paired comparison is [the fixed 24-query v6 ablation](issue-55-multilingual-paired-ablation-v6-v1.json), SHA-256 `e09c73e90a44a5e04939b77a1cdb6758ef9e6f1b0b8fd415b2f59146c5781fe8`. All cells use the same query-set SHA, runtime kernel, Sparse settings, CJK expansion, ASCII identifier boost, candidate limit 40, and independent chunks. The data show no translation-only causal gain: at fixed v3 chunking, EN is unchanged while ZH Hit@1/MRR decline from v5 to v6; changing v6 chunking from v3 to v4 leaves hit counts unchanged and increases EN MRR by 0.0069.

## Proposed owner decision

The generic change did not resolve the final strict miss. Keep PR #58 Draft until strict C2 passes, or explicitly move `AMB-V1-003` into a separately owned retrieval follow-up while retaining the current C2 result as FAIL. No merge, deployment, production index activation, or threshold change occurred.
