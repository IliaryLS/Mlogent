# Issue #55 — Knowledge Runtime Corpus Candidate Plan

Status: candidate plan for PR #58; not a release or production-index approval.

## Scope and baseline

The inventory in [`issue-55-corpus-inventory.tsv`](issue-55-corpus-inventory.tsv) is an exact, selector-derived snapshot from branch revision `99e19c505224ad157101f6d5c9b24295fea0c9a4`, after main `7da06ea6f02d68d74ed48b8a4d065c6519da33c3` was integrated.

| Input | Baseline |
|---|---|
| Selected corpus | 130 files; `canonical-en-v1`; SHA-256 `8aa27936607e31554a28fe8f02038eb817e14c560d2a9126ba3e2a88796c42a2` |
| Retrieval inputs | 11 files; SHA-256 `2a9f2e4b7a925baa2abff2550fa212860b55a18f54c81d880ab33a153b61eef5` |
| Frozen B2 | `b2-v1`; 130 files; SHA-256 `6319a0a6bb8a73068c811074a972de7d37cb3182b7b4fa70a1b715b5aeb41e99` |
| Corpus composition | 95 indexed articles, 20 indexed data files, 14 allowlisted documents, and 1 evidence ledger |
| Read-only lexical scan | 102 files contain 92,754 Han characters, including aliases, frozen evidence, source references, historical filenames, and examples. This is an audit signal, not a backlog or completion metric. |

The 11 pinned retrieval inputs are:

| Path | SHA-256 |
|---|---|
| `knowledge/CORPUS-VERSION` | `e5b13261fce829d14133d8f551f7489754a57c497b3fb87ba8dc4de83abd7336` |
| `knowledge/index.json` | `c54145d1780f2605dc861bdd0ec76291171db5bd556bf45ffaf96b8506c9daca` |
| `data/game/aliases.json` | `b01e1932e47509b267eb758edf67a88b3811c2c7ba581259883dd931cb6e540d` |
| `data/game/blocks.json` | `86fc40d4562aa1d5062a213a9200e9c27804bbc246dc9277d7a0ab3833167cd9` |
| `data/game/items.json` | `9c1bcba48e7ad4659bc885d0ba2cefc6862fc7f58536431e58d22100f6b86f96` |
| `data/game/liquids.json` | `a8c317165aac5a86963a9b87965a269383b18c0f08dc261ac00cea2fa3741fd` |
| `data/game/meta.json` | `2845e9611b2b90142e496e1d2d08c0e8a040beda8deef975995ea91b57571941` |
| `data/game/units.json` | `5374406a85ecdc9276fdb481b07fe13dd723bbe68bfa045271ecf9711af14282` |
| `data/game/bundles/bundle.properties` | `39d206967bc8a952296580aac12b3e50b37f2d9fc64d19daec1ba0f839833db0` |
| `data/game/bundles/bundle_zh_CN.properties` | `0ddb0ae868e9769e8e25d39a07d1c51ee78783693ca039c05d064738a45af722` |
| `data/game/bundles/NOTICE.md` | `809905bb0eaf609fd5b66913eaecc46b21c09c2422e496a4139d11d0eb57c306` |

## Disposition and ownership

The inventory records all 130 selected corpus files, per-file SHA-256 and size, Han counts outside/inside Markdown fences, JSON field names containing Han, disposition, and owner/reason.

| Disposition | Count | Treatment |
|---|---:|---|
| `TRANSLATE_NL_FIELDS` | 1 | Curated formula labels, explanations, examples, and provenance text in `knowledge/00-data/formulas.json`; keep equations, identifiers, source coordinates, values, and units intact. |
| `TRANSLATE_GENERATED_NOTES` | 1 | `src_anchors.json` note text, with its authoritative strings in `knowledge/tools/extract_src.py`; keep IDs, source paths, line numbers, code, values, and versions unchanged. |
| `TRANSLATE_GENERATED_DESCRIPTIONS` | 1 | `turret_shots.json` note/pattern descriptions, with source strings in `knowledge/tools/gen_turret_shots.py`; keep `shots`, barrels, delays, class names, evidence rows, and version unchanged. |
| `DEFER_FIELD_CONTRACT` | 1 | `constants_rules_difficulty_drill_heat.json`; its Han is concentrated in serialized `unit`, `name`, `src`, `rt`, and `value` strings. Review field consumers and official-name/unit contracts before changing them. |
| `HOLD_PR25` | 1 | `EXEC.LINK.001` / E05 remains coordinated with the C2/runtime owner. |
| `HOLD_PR47` | 4 | E03, M07, P05, and P08 remain owned by PR #47. |
| Evidence, terms, examples, and history | 89 | Preserve claims, historical records, official localized names, glossary aliases, source paths, frozen B2 inputs, and code/sample payloads. The per-file inventory has the exact sub-disposition. |
| English or machine data with no Han | 28 | Keep current English or structured machine values unchanged. |
| Allowlisted prose filtered out of C2 scope | 2 | `Logic/…` and `rules/README.md` are in the broad allowlist but are filtered out of runtime `scope=knowledge`; do not include them in this migration. |
| Localized README edges | 2 | Keep root `README.md` and `dsh-preset-mlog/README.md` in their current localized/legacy role. |

`tools/README.md` is separately marked `PRESERVE_FROZEN_B2` in the inventory and is not part of a candidate edit. Blueprint research sources and the historical assertion/validation records are also preserved. No `knowledge/index.json` path, article ID, data schema key, or `data/game` retrieval input is changed.

Ownership holds checked against the current open pull requests:

| Workstream | Current owner | Migration boundary |
|---|---|---|
| PR #58 | English migration | Inventory, eligible Knowledge Runtime prose/data descriptions, candidate version manifest, and isolated paired evaluation. |
| PR #25 | Knowledge Runtime/C2 | C2 matching, Search → Read implementation/evidence, and its owned tests/docs. Do not edit its files or claim its acceptance. E05 remains held for coordination. |
| PR #47 | KB technical evidence | E03, M07, P05, and P08. Do not edit those articles or take over their review. |
| Production index/service | Production owner | No build publication, index replacement, restart, configuration change, or deployment in this work. |

## Paired before/after evaluation

### Frozen reference results

- The frozen exploratory v1 record is [`issue-55-multilingual-evaluation.json`](issue-55-multilingual-evaluation.json), bound to dataset `tests/kbruntime/issue55_multilingual_queries_v1.jsonl` (SHA-256 `b09ad387c0fc892055e8942f8c2b9bc520dee006474fe54264ea9b5463e4c984`). It contains 24 queries in 12 EN/ZH pairs. Its pinned `canonical-en-v1` result is EN Hit@6 `11/12`, ZH Hit@6 `7/12`, and paired-both Hit@6 `7/12`.
- That run is an isolated FTS5 trigram Sparse path-hit diagnostic (`k=6`, candidate limit 64, no alias expansion, no ASCII boost, dedupe on, rerank off, no vectors). It is not Search → Read acceptance or final-answer evaluation.
- The frozen B2 Calibration/C2 evidence remains in `docs/phase2.3c-sparse-recall-evaluation.*`. Its reported 15-row slice Search path/range coverage was `11/14`; the three misses and expected-no-evidence row remain visible. Read integrity was `NOT_RUN` in that offline check. The older 131-row Calibration path metrics and controlled-term comparison are historical B2 results, not before/after results for this translation candidate.

### Candidate pair

The candidate changes only natural-language descriptions in the three eligible data files above. It keeps every existing corpus path and article ID stable. Mathematical expressions and numeric tokens, units, identifiers, source locators/ranges, version fields, evidence labels, and machine schema remain unchanged. `src_anchors.json` and `turret_shots.json` were synchronized with their authoritative generator strings. The Mindustry-Source checkout required to run those generators is absent, so end-to-end regeneration was not available; item-to-generator note/pattern parity and every protected field were checked directly.

The existing runtime-generated `（N 条）` data-summary heading in `tools/kb.py` remains with the active PR #25 implementation owner; this batch does not change that shared runtime file. The evaluator uses the same current summary-generation logic for both query languages.

The candidate is admitted under a new `canonical-en-v2` corpus pin on this Draft branch. `canonical-en-v1` and frozen `b2-v1` pins/evaluations remain byte-for-byte intact. The branch marker and new pin's retrieval-input digest agree. The computed v2 pin is 130 files at corpus SHA-256 `4adc48d2407a54ece95c2d2de1df0c44915d4ea6ee91791ec6618ee79c1aced3`; its 11 retrieval inputs are pinned at SHA-256 `8cb82d7af2dbf840fae1317f80f37e63b50c375489f74c6372e1c135aeb9205c`. `knowledge/index.json` was regenerated after the three JSON file sizes changed. Its paths, article IDs, keys, and counts are unchanged; three `bytes` fields and the generated timestamp changed, and its new bytes are covered by the v2 retrieval-input digest. `data/game` and all 130 corpus paths remain unchanged. This is a reviewable candidate version, not production activation.

The frozen v1 report was generated at `c0c7290aceacc8957ceb864da85d016e6b07cb2b`. A byte comparison from that revision to the candidate's pre-migration base `99e19c505224ad157101f6d5c9b24295fea0c9a4` found no differences in `tools/kb.py`, the v1 evaluator, the fixed query data, `knowledge/index.json`, the corpus registry, or `data/game`. This confirms that the historical v1 path-hit results use the same Sparse kernel, targets, and retrieval switches used for the v2 comparison.

| Side | Corpus/version | Evaluation |
|---|---|---|
| Before | `canonical-en-v1`, 130 files, SHA-256 `8aa27936607e31554a28fe8f02038eb817e14c560d2a9126ba3e2a88796c42a2` | Reuse the frozen v1 query file and the isolated Sparse settings recorded above. |
| After | `canonical-en-v2`, same 130 paths, corpus SHA-256 `4adc48d2407a54ece95c2d2de1df0c44915d4ea6ee91791ec6618ee79c1aced3`, retrieval-input SHA-256 `8cb82d7af2dbf840fae1317f80f37e63b50c375489f74c6372e1c135aeb9205c` | Run the same 24-query file, labels, engine, settings, K, and candidate limit in a temporary FTS-only database. Report EN and ZH Hit@1/3/6 and MRR separately, paired-both hit rate, changed target ranks/paths, chunk count, build/query time, source/index/query/result byte sizes, and per-query latency. |

### Candidate outcome — exploratory path-hit only

The generated candidate result is [`issue-55-multilingual-evaluation-v2-candidate.json`](issue-55-multilingual-evaluation-v2-candidate.json), evaluated at clean source revision `761263c3c2e232d9547cdf00f1b83af4ac060e1d`. It uses the same dataset hash and Sparse settings as v1 and has 3,036 chunks.

| Locale | Version | Hit@1 | Hit@3 | Hit@6 | MRR |
|---|---|---:|---:|---:|---:|
| EN | v1 → v2 | 6/12 → 6/12 | 11/12 → 11/12 | 11/12 → 11/12 | 0.6806 → 0.6806 |
| ZH | v1 → v2 | 2/12 → 2/12 | 5/12 → 5/12 | 7/12 → 8/12 | 0.3222 → 0.3361 |

Paired-both Hit@6 remains 7/12. One target rank changed (`MIG.0007.ZH`: miss → rank 6); no target rank worsened. Five ZH top-6 path orderings changed. This fixed sample shows one additional ZH path hit at rank 6; it does not establish answer correctness or formal C2 improvement.

| Measurement | Frozen v1 | Candidate v2 |
|---|---:|---:|
| Corpus source bytes | 2,469,912 from the selector-derived v1 inventory | 2,473,002 |
| Query UTF-8 bytes | 1,437 | 1,437 |
| Compact serialized top-6 path/range JSON bytes | 15,968, derived from the frozen report's `top6` rows | 15,779 |
| Temporary SQLite index bytes | Not recorded | 13,148,160 |
| Index build seconds | 0.991 | 1.173 |
| Total query seconds | 0.673 | 0.720 |
| Mean / p95 per-query latency | Not recorded | 29.942 ms / 36.235 ms |

The frozen v1 runner called its 0.991-second field `index_build_including_pin_checks`, although its timer starts after pin and dataset validation; it therefore measures index build only. V2 reports pin/dataset validation separately (`0.438` seconds), the temporary-index build, query total, byte counts, and per-query timings. Single-run timings are diagnostic and host dependent. The isolated database was deleted after evaluation.

Before comparing, confirm the Sparse kernel, query file, target IDs/paths, article/navigation metadata, and retrieval switches are unchanged from the v1 run. In this candidate, `knowledge/index.json` differs only in its generated timestamp and the three data-file byte counts. Do not modify queries, aliases, K, candidate limits, target labels, or weights to improve this sample. Report an observed regression as-is.

### Acceptance boundary

The 24-row exploratory result can identify a lexical retrieval change, but cannot pass the formal C2 gate. C2 still requires an owner-coordinated candidate run with evidence path/range verification, full pagination, unsupported/no-evidence controls, and real canonical Search → Read identity/payload checks. The candidate evaluator's result-byte count is a UTF-8 serialization of its ranked path/range rows, not an MCP response envelope or Read payload. Keep EN and ZH results separate; do not label a Sparse result as Hybrid, treat unmatched candidates as false positives, or imply answer correctness. No threshold changes or Validation tuning are authorized. If the local checkout lacks the required pinned runtime/model or an owned runner, mark that gate `NOT_RUN` and leave the PR Draft.

## Migration and rollback

1. Preserve the base commit, B2 pin, v1 pin, query data, and frozen historical reports.
2. Translate only the three approved description surfaces while preserving source fields and generator parity.
3. Add `canonical-en-v2` as a separate candidate pin and select it only on this feature branch. Do not overwrite v1's digest or change C2 historical labels.
4. Build/evaluate only in a temporary isolated directory. Never point candidate commands at `out/_kb/kb.sqlite3` or a remote production endpoint.
5. Roll back by reverting the candidate commit or selecting the existing `canonical-en-v1` marker/pin on the branch; production is unchanged. Do not delete historical candidate artifacts or repoint old content hashes.

The 333 existing Schema Warnings remain a tracked baseline. Report any warning-code deltas; do not suppress warnings to lower the count.

## Addendum — Batch 18 field-contract resolution (2026-12-11)

The baseline inventory’s `DEFER_FIELD_CONTRACT` row for `knowledge/00-data/constants_rules_difficulty_drill_heat.json` is resolved for the Batch 18 candidate. Runtime inspection found that `tools/kb.py::_data_summaries` uses each record’s stable `id` for identity, displays `name`, and indexes the remaining fields as descriptive key-value text or citation text. No dedicated parser or producer consumes this table’s localized wording.

Batch 18 therefore translates only the Chinese natural-language fragments in `name`, `unit`, `src`, `rt`, and `value`. The 58-row shape, key order, IDs, table names, values, units, formulas, code/API identifiers, source paths and line locators, versions, and verification fields remain intact. This addendum records the candidate disposition without rewriting the Stage A snapshot.

The resulting corpus is pinned as `canonical-en-v3`; v1, v2, and frozen B2 pins and historical reports remain unchanged. See [Batch 18](issue-55-batch-18.md) for the exact delta, paired evaluation, checks, and limitations.

## Addendum — corpus-only residual audit and Batch 19 plan (2026-12-11)

The owner-approved Issue #55 amendment narrows active work to the Knowledge Runtime corpus and retrieval inputs. The new [selector-derived residual inventory](issue-55-corpus-inventory-2026-12-11.tsv) records all 130 corpus paths, committed-byte SHA-256 values, Han counts inside and outside Markdown fences, field paths, ownership, and a translation/preservation disposition at source revision `32dea00ce600ba1d859766438c6a21b8cc999468` (`canonical-en-v3`, corpus SHA-256 `9d4977ff838ca65edec8d6c4567f9fbbdfb79c88e7f56a35c302f97fcd776e67`). The snapshot has 99 Han-bearing files. This is an inventory signal, not a completion percentage.

The earlier `PRESERVE_REFERENCES_EXAMPLES` disposition was too coarse for indexed prose: Chinese natural-language formula labels and inline comments inside fenced examples remain maintained explanatory text. Batch 19 translates those annotations and selected indexed evidence-article prose while preserving equations, code/API tokens, all numeric values and units, IDs, source paths/ranges, evidence labels, official localized names, and original evidence records.

| Batch 19 area | Files | Disposition |
|---|---:|---|
| Combat (`C01`–`C10`, `T101`–`T118`, `T201`–`T210`) | 38 | Translate formula labels, inline explanations, and the repeated runtime-provenance label. |
| World (`W01`–`W06`) | 6 | Translate indexed natural-language formula annotations; preserve W07's historical source path and W13–W16 name maps. |
| Units (`U01`–`U05`) | 5 | Translate explanatory formula and mechanics annotations; preserve U06 name map. |
| Campaign (`CAMP-*`) | 6 | Translate indexed rule, wave, sector, and win/loss annotations. |
| Patterns (`P02`, `P06`, `P07`, `P09`) | 4 | Translate explanatory prose and formula/code comments; P05/P08 stay held by #47, and P03's localized blueprint name remains unchanged. |
| Evidence articles (`CHEAT.md`, `anti-patterns.md`) | 2 | Translate maintained article prose, titles, and descriptive tags; preserve technical claims and citations. |
| **Total selected for Batch 19** | **61** | No non-corpus files or runtime implementation are in scope. |

The remaining five article holds stay unchanged: E05 for #25 and E03/M07/P05/P08 for #47. Open-PR heads were rechecked before editing (#25 `f134a9cc78f18036e9036bed13fb7ab23b5e0e39`; #47 `3ec4c95b55bca68cb232779d6a0f21672294be1a`); their current changed-file sets do not include the Batch 19 candidate paths. Official Chinese entity-name maps and glossary aliases, frozen `claims.jsonl`, historical assertions/validation records, the frozen `tools/README.md` input, sample payloads, and localized README edges remain preserved.

Batch 19 is now represented by the separate `canonical-en-v4` candidate pin (130 files; corpus SHA-256 `cdcaa759f4c5b49a7b4f399b4b6761e12b4be0152784500f11aaf90396fc7c9f`) and 11-input retrieval pin (SHA-256 `a1b46271f12d2139ba22e1fb2a8611a042e435e74f2bc4bae38c718163ab182d`). The navigation index is regenerated. Batch 19 is recorded in [its report](issue-55-batch-19.md) and the complete [v4 evaluation artifact](issue-55-multilingual-evaluation-v4-candidate.json). The fixed exploratory result has three target-rank improvements and no target regressions; paired-both Hit@6 remains 7/12. The v4/frozen-B2 release-corpus gate passed (3,040/3,036 chunks), corpus-version tests passed 8/8, and index/manifest checks passed. See the report for separate EN/ZH metrics and the 333→335 schema-warning delta. These path-hit results are not C2 acceptance or answer support. v1/v2/v3/B2 history remains intact. Formal C2 Search→Read identity/payload, pagination, path/range adjudication, unsupported/no-evidence controls, and production-model admission remain separate required gates. PR #58 stays Draft; no merge, deployment, or live-index activation is authorized.


## Addendum — Batch 20 residual indexed annotations (2026-12-11)

The refreshed [v5 inventory](issue-55-corpus-inventory-v5.tsv) is derived from the current 130-file corpus selector at clean source revision `bf60a47886bf4f0bc7c5c24a1984ccd7a74b8889`. It updates each corpus file's byte count and SHA-256, rescans Markdown fence regions and structured JSON fields, and reconciles the prior Batch 17/18/19 disposition labels. It is a residual classification, not a completion percentage. No unclassified `TRANSLATE_*` disposition remains: prior translated rows are marked by batch, while remaining rows are classified as holds, preserved aliases/names, historical references/evidence, protected examples, localized edges, research, or outside C2 scope.

Batch 20 translated seven maintenance-command comments in indexed `knowledge/KB.md` and the five descriptive labels in the diagnostic-format example in `knowledge/06-mlog/M09-Mindcode.md`. It retained bilingual query examples, official Chinese names and glossary aliases, historical Chinese source paths, original localized program inputs, frozen claims, and #25/#47 held articles. Commands, field order, parser behavior, numeric facts, stable IDs and paths are unchanged. The navigation index, M09 token estimate and repository manifest were refreshed.

The content is pinned separately as `canonical-en-v5`: 130 corpus files, SHA-256 `2525cec02033887f068076b1fdc7a3b28bad3332377dff40cfc9ae7e401c07fa`; 11 retrieval inputs, SHA-256 `599b9ba6c18e32d5055f0cd5ab02c2a50b27b725d3b3fdf9b41833c95303c53a`. Frozen B2 and canonical v1/v2/v3/v4 pins and evaluation artifacts remain intact. The matched exploratory Sparse evaluation has unchanged EN and ZH metrics from v4, with identical Top-6 paths and line ranges across all 24 queries. See [Batch 20](issue-55-batch-20.md) and the [v5 evaluation artifact](issue-55-multilingual-evaluation-v5-candidate.json). This is not formal C2 or Search→Read acceptance.


The initial v5 retrieval-input digest `15d477...` came from the CRLF Windows working-tree marker rather than the LF committed Git blob. Linux Gates caught the mismatch on `24ba977`; the pin was recomputed from all 11 committed inputs and corrected to `599b9ba6c18e32d5055f0cd5ab02c2a50b27b725d3b3fdf9b41833c95303c53a` at `56d2c72`. The corpus digest and candidate content are unchanged. The regenerated v5 evaluation uses clean revision `56d2c72`; exact-head Gates, CI, and Ops Runtime HTTP integration all passed there.
