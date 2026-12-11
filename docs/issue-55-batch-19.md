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

## Evaluation and release checks

The unchanged 24-query paired Sparse evaluation, v4/frozen-B2 release-corpus gate, index consistency check, repository manifest, and corpus-version tests are pending. Results will be appended here after running them from a clean source revision. The evaluation is exploratory path-retrieval evidence only: EN and ZH results will be shown separately, with no claim of answer correctness or formal C2 acceptance.

Formal C2 Search→Read identity/payload, full pagination, evidence path/range adjudication, unsupported/no-evidence controls, and production-model admission remain `NOT_RUN` until their owning gate is run. No thresholds or query samples were tuned.
