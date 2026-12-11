# Issue #55 — Residual Migration Inventory

Inventory reconciliation for the substantive documentation/path batch. The Stage A file inventory remains pinned to baseline `28e85027b639d4ec5f689521d6389bce012ebbe3`; it is not a completion counter. The before/after Han scans below compare pre-batch PR head `197896fe883a2510801f451c8e82119f04f20761` with the Batch 05 worktree.

## File-level reconciliation

The baseline lists 953 tracked paths. The current Batch 05 tree has 957 tracked paths: 939 original paths remain at their baseline locations, 13 original `DEFER` paths were removed by merged PR #57, one maintained guide moved to its registered English path, and 18 paths have been added since Stage A (including that destination and this batch's two reports). The 13 PR #57 removals are retirement work, not translations.

| Baseline disposition | Baseline paths | Current original paths present | Current original-path files with Han | Han lines outside fences | Han lines inside fences | Han characters |
|---|---:|---:|---:|---:|---:|---:|
| `TRANSLATE` | 245 | 244 | 233 | 7,460 | 504 | 149,547 |
| `LOCALIZE` | 20 | 20 | 18 | 3,172 | 3 | 31,339 |
| `PRESERVE` | 566 | 566 | 194 | 30,376 | 2,728 | 399,370 |
| `GENERATED` | 54 | 54 | 38 | 2,287 | 0 | 16,660 |
| `DEFER` | 68 | 55 | 35 | 2,822 | 808 | 54,136 |

Before Batch 05, the raw `TRANSLATE` scan showed 234 Han-bearing files, 7,526 non-fenced Han lines, 514 fenced Han lines, and 151,741 Han characters. Batch 05 translated 65 maintained prose lines in the structure guide and one active README path line; the corresponding baseline-path residual now shows 233 Han-bearing files, 7,460 non-fenced lines, 504 fenced lines, and 149,547 characters. The moved guide is tracked separately as `DOC.REPO.STRUCTURE.001`; its 116 remaining Han characters are in ten protected diagram lines and two protected `<版本>` code-placeholder lines, not untranslated prose.

The Han scan counts Unicode characters in U+3400–U+9FFF and lines containing at least one such character. Fence counting is lexical and toggles whenever a line starts with a Markdown fence marker. The scan does not determine whether a span is prose, an official localized name, a citation, an identifier, a test value, or generated output. Therefore the `TRANSLATE` line count is a review upper bound, not a translation backlog or completion percentage. It also misses escaped or encoded language and Han outside that range.

## Residual work classes

| Class | Current interpretation and action |
|---|---|
| Ordinary maintained prose | Review the 245 `TRANSLATE` paths by domain. Translate maintained explanations, developer guidance, comments, and natural-language descriptions in coherent batches. Preserve already-correct English. Batch 05 handles the maintained repository-structure guide; the raw Han scan alone is not used to claim completion. |
| Necessary localization | Keep the 20 `LOCALIZE` paths localized where they serve Chinese users, OAuth/MCP Apps presentation, or in-game output. Retain official Chinese game names and attributed localized aliases in mixed technical files; pair them with official English labels/content IDs where the owning data supports that mapping. |
| Historical originals and evidence | Preserve the original materials classified under the 566 `PRESERVE` paths unless their evidence owner explicitly changes scope. This includes frozen B2 inputs, historical reports, original quotations, and source records. A Han hit in this class does not create translation work. |
| Machine identifiers and paths | The path registry contains 15 indexed KB articles whose baseline path has Han. `EXEC.MEM.001` and `MLOG.UNIT.001` overlap open PR #47; the other 13 have no #47 article-file overlap. Article moves remain behind the reviewed #25 Knowledge Runtime sequencing gate. Batch 05 moves an independent, non-indexed developer-document path with explicit ID `DOC.REPO.STRUCTURE.001`. Historical path strings stay as snapshot coordinates. |
| Generated material | Trace the 54 `GENERATED` paths to their authoritative inputs before changing them. Do not translate generated copies or raw exports in place. |
| Deferred ownership | 55 of the original 68 `DEFER` paths remain after the 13 PR #57 retirements. Resolve ownership and legacy status before translation or rename. |

The English-content check's `103/103` result measures that check's configured file set only. It is not a repository-wide migration-completion measure. The separate Knowledge Schema baseline remains 333 warnings; this work must report warning-code deltas and cannot suppress warnings to improve the count.

## Next gates

1. Continue eligible maintained prose in coherent domain batches. Keep ordinary prose distinct from necessary localization, protected historical originals, generated outputs, and machine identifiers. Raw Han counts remain an audit upper bound, not a completion score.
2. Keep `issue55_multilingual_queries_v1.jsonl` and `docs/issue-55-multilingual-evaluation.json` frozen. Treat the 24-query result as exploratory path-coverage diagnostics only; do not tune aliases or report it as runtime admission.
3. If retrieval calibration proceeds, create separately versioned calibration and held-out evaluations with stable document IDs, independently adjudicated evidence labels, acceptable alternative sources/ranges, and unsupported controls. Compare paired before/after corpora with identical settings; measure evidence coverage and valid full paginated Read behavior, alongside ranking, latency, and bytes. Report Sparse and Hybrid separately.
4. Coordinate retrieval and runtime work with #25, the retrieval owner. Use a supported environment with the pinned actual embedding model for admitted-candidate and Search→Read acceptance. Do not add a parallel engine or fabricate embedding metadata.
5. Keep the seven unpinned historical evidence rows stale and freezing blocked. Do not relabel current bytes as old evidence. Exact `50fafb4` replay remains blocked.
6. Reconcile the held paths only after their owners finish: E05 with #25, and E03/M07 with #47. Preserve the reviewed navigation, pin, historical-reference, and warning gates. No production index activation is in scope.

## Post-Batch 06 reconciliation

This is the current inventory checkpoint after the 12 ownership-safe KB path moves and canonical-en pin update. The preceding Batch 05 counts and gates are retained as a historical snapshot. This scan follows 13 translated baseline paths to their registered English destinations: the 12 Batch 06 KB articles and the separately migrated `DOC.REPO.STRUCTURE.001` from Batch 05. It uses the Stage A 953-row inventory and its `TRANSLATE`/`LOCALIZE`/`PRESERVE`/`GENERATED`/`DEFER` dispositions.

| Baseline disposition | Baseline paths | Present at baseline path | Followed to registered destination | Han-bearing files | Han lines outside fences | Han lines inside fences | Han characters |
|---|---:|---:|---:|---:|---:|---:|---:|
| `TRANSLATE` | 245 | 232 | 13 | 232 | 7,513 | 496 | 150,898 |
| `LOCALIZE` | 20 | 20 | 0 | 18 | 3,172 | 3 | 31,287 |
| `PRESERVE` | 566 | 566 | 0 | 194 | 30,376 | 2,728 | 399,353 |
| `GENERATED` | 54 | 54 | 0 | 38 | 2,275 | 0 | 16,517 |
| `DEFER` | 68 | 55 | 0 | 35 | 2,822 | 808 | 54,136 |

For the Han scan, paths are resolved through the registry, then UTF-8 text is scanned for U+3400–U+9FFF. Markdown fence detection trims leading whitespace and toggles on lines beginning with a triple-backtick or triple-tilde marker. `DEFER` has 13 missing baseline paths retired by merged PR #57. Binary inventory assets are not decoded as text.

The Han counts are an upper bound: they include source references, identifiers, protected examples, localized names, and other non-prose spans. The Batch 06 `TRANSLATE` scan follows migrated paths, while the Batch 05 table counted baseline paths only, so the raw counts are not directly comparable and are not a completion percentage. Continue classifying ordinary prose, necessary localization, historical originals, generated material, and machine identifiers separately.

The isolated Sparse evaluation is recorded in [Batch 06](issue-55-batch-06.md) and [its JSON result](issue-55-multilingual-evaluation.json). English hit@6 was 11/12; Chinese hit@6 was 7/12; paired both-language hit@6 was 7/12. This identifies a multilingual retrieval gap in the alias-free Sparse baseline. The result does not establish Search→Read correctness; runtime integration remains under #25 ownership. The canonical-en pin is now 130 files with corpus SHA-256 `8aa27936607e31554a28fe8f02038eb817e14c560d2a9126ba3e2a88796c42a2`; the frozen B2 digest remains `6319a0a6bb8a73068c811074a972de7d37cb3182b7b4fa70a1b715b5aeb41e99`.

## Post-Batch 07 reconciliation

Batch 07 translates the maintained prose in `knowledge/tools/extract_rt.py` and its generated `knowledge/00-data/README.md`. The renderer now lives at the repository path used by the README, preserves the three item/liquid/pump conversion rows and the source-derived `turret_shots.json` evidence appendix, and regenerates the README from the checked-in JSON tables. The JSON tables and their values were not edited. The full server reflection was not rerun because `out/_server160.jar` and `jre21/bin/java.exe` are absent from this checkout.

The generated README remains 319 lines. Its numeric-token multiset matches the pre-migration README, and both migrated files contain no Han or fullwidth characters. The translated README is excluded from the 130-file runtime corpus; neither it nor the extractor source is a retrieval input. The `canonical-en-v1` and retrieval-input pins, frozen `b2-v1` inputs, and Batch 06 query/evaluation artifacts remain unchanged. No runtime index or production state was changed.

Following the baseline registry and the same path-resolution/fence scan, the 245 `TRANSLATE` rows have 232 files at their baseline path and 13 followed to registered destinations. Current `TRANSLATE` contents have 230 Han-bearing files, 7,313 Han lines outside fences, 493 inside fences, and 148,124 Han characters. The two Batch 07 files now scan clean. These are inventory diagnostics, not a prose-completion percentage; other disposition classes were not changed by this batch.

The Knowledge Schema warning baseline remains 333; Batch 07 does not suppress warning codes. Batch details and local validation are in [Batch 07](issue-55-batch-07.md).

## Post-Batch 08 reconciliation

Batch 08 moves the maintained internal-tools architecture guide from `docs/Tools分包.md` to its registered English destination, `docs/tool-package-layout.md`, and adds the destination to the documentation navigation. The guide's 52 inline-code spans and heading structure are unchanged. This move is outside the 130-file runtime corpus and the 11-file retrieval-input pin. Batch 08 also clarifies the generated README's extractor and companion-table descriptions and adds an offline writer regression; it changes no knowledge article, table value, or runtime implementation.

Following the 245 Stage A `TRANSLATE` paths through the registry, 231 are present at their original paths and 14 resolve to registered English destinations. The scan finds 229 Han-bearing files, 7,221 Han lines outside fences, 493 inside fences, and 146,090 Han characters. Raw Han totals remain an audit upper bound: they include localization, identifiers, citations, and protected examples, and are not a migration completion measure.

The canonical corpus remains 130 files at SHA-256 `8aa27936607e31554a28fe8f02038eb817e14c560d2a9126ba3e2a88796c42a2`; the retrieval-input pin remains 11 files at `2a9f2e4b7a925baa2abff2550fa212860b55a18f54c81d880ab33a153b61eef5`, and the frozen B2 pin remains unchanged. The Batch 06 evaluation remains frozen and exploratory. The Knowledge Schema warning count remains 333 with no warning-code delta from Batch 07. The seven unpinned historical refs remain stale; #25 owns runtime acceptance, and the E03/M07 holds remain under #47.


## Post-Batch 09 reconciliation

Batch 09 translates and moves `docs/Simulation VM Spike 设计与验证计划.md` to `docs/simulation-vm-spike-design-and-validation-plan.md`, registers the path, and adds it to the documentation index. Its 72 ordered inline-code spans, heading hierarchy, and fenced architecture diagram match the source; the translated file has no Han or fullwidth characters. The design plan remains explicitly a proposal: no benchmark, VM/container prototype, or default execution change is claimed.

Batch 09 also extracts README coverage calculation into `compute_coverage(tables)` and updates the offline writer test to derive coverage from the eight JSON fixtures. The mutation case demonstrates that changing one populated `blocks.health` value changes the rendered coverage and makes the checked-in README stale. No JSON fact table, generated README, runtime corpus input, retrieval-input pin, frozen B2 data, or v1 evaluation was changed.

Following all 245 Stage A `TRANSLATE` paths through the registry, 230 remain at their baseline paths and 15 resolve to registered English destinations. The scan finds 228 Han-bearing files, 7,082 Han lines outside fences, 493 inside fences, and 141,339 Han characters. The current Knowledge Schema warning baseline remains 333; no warnings were suppressed. See [Batch 09](issue-55-batch-09.md) for exact changes and local validation.

## Post-Batch 10 reconciliation

Batch 10 migrates the maintained MCP server deployment guide from `docs/MCP部署.md` to `docs/mcp-server-deployment.md` under `DOC.MCP.DEPLOY.001`. The old path is now a bilingual compatibility page that links to the canonical English guide. The docs index points directly to the English destination; the root README and tools guide stay linked to the compatibility page because both are pinned `canonical-en-v1` inputs. The release selector already includes the entire `docs/` tree, so it packages both files without a selector change. The localized Chinese README, historical release records, and systemd template remain unchanged; their existing paths still resolve. No deployment or production configuration was changed.

The translated guide retains all 159 ordered inline-code spans, the heading hierarchy, and all 13 fenced examples. The transport-shape annotations and the human-readable `label` values in the profiles example are translated; machine-readable keys, endpoints, identifiers, permission rules, and numeric values are unchanged. The initial README link edits briefly changed the pinned corpus digest; they were reverted to the explicit compatibility page and the frozen `canonical-en-v1` pin remains unchanged. No runtime corpus, retrieval pin, frozen B2 input, v1 evaluation, runtime code, or production infrastructure was changed in the corrected tree.

Following all 245 Stage A `TRANSLATE` paths through the registry, 229 remain at their baseline paths and 16 resolve to registered English destinations. This scan finds 226 Han-bearing files, 6,926 Han lines outside fences, 489 inside fences, and 138,409 Han characters. The old-path compatibility page is intentionally not counted as the translated guide; its Han text is a localized navigation notice. These are inventory diagnostics only, not a completion percentage. The Knowledge Schema warning baseline remains 333 with no warning suppression. See [Batch 10](issue-55-batch-10.md) for the precise changes and validation.

## Post-Batch 11 reconciliation

Batch 11 integrates #61 at main commit `a0e710820a07b0d1e27bfdb5d3939b4e192aa2e9`, preserving its World-control socket ownership and permission ordering, non-root Linux regression, workflow, and trusted-directory guidance. The repository manifest was regenerated to 419 files. The MCP deployment guide now scopes `mlog:mlog` to the checked-in systemd template and makes Ops network diagnostics conditional on target policy and platform compatibility; it does not authorize a live ECS identity or capability change.

The maintained Mindcode integration guide moved to `docs/mindcode-integration.md` under `DOC.MINDCODE.INTEGRATION.001`; its old path is a bilingual compatibility pointer. The docs index links to the canonical English guide. Root README and `tools/README.md` remain on the compatibility path because they are pinned corpus inputs. No in-repository heading-fragment link to either the MCP or Mindcode legacy path was found; external bookmarks were not checked.

Following the Stage A `TRANSLATE` entries through the registry, 228 remain at baseline paths and 17 resolve to migrated destinations; E03, E05, and M07 remain held. The scan finds 227 Han-bearing files, 6,867 Han lines outside fences, 489 inside fences, and 137,455 Han characters. These remain raw inventory diagnostics, not a completion percentage. `canonical-en-v1`, its retrieval-input pin, frozen `b2-v1`, and the exploratory v1 evaluation are unchanged. Schema validation remains at 0 errors and 333 warnings. See [Batch 11](issue-55-batch-11.md) for the integration, protected-span, local-gate, and test results.


## Post-Batch 12 reconciliation

Batch 12 migrates three maintained Phase 2 concurrency/persistence documents under `DOC.PHASE2.0.CONCURRENCY.001`, `DOC.PHASE2.1.RESOURCES.001`, and `DOC.PHASE2.2.PERSISTENCE.001`. Each legacy path remains as a bilingual compatibility pointer; the documentation index links to the English destinations. The linked Phase 2.1 performance comparison remains an unchanged historical record. The path registry now has 23 entries, with 20 migrated destinations and 3 ownership holds. Registry progress is separate from KB article paths: 12 of 15 indexed KB path moves remain migrated, with E05 under #25 and E03/M07 under #47.

Following all 245 Stage A `TRANSLATE` paths through the registry, 225 remain at baseline paths and 20 resolve to migrated destinations. Using the same lexical fence scan as Batch 11, the committed Batch 12 tree has 224 Han-bearing files, 6,648 Han lines outside fences, 489 inside fences, and 129,349 Han characters. Compatibility pointers are excluded by following migrated registry entries to their English destinations. These are raw inventory diagnostics, not a completion percentage. No KB article, runtime corpus input, Retrieval Input Pin, frozen `b2-v1` input, or v1 evaluation changed. The Knowledge Schema baseline remains 0 errors and 333 warnings; no warning was suppressed. See [Batch 12](issue-55-batch-12.md) for document scope and validation evidence.

## Post-Batch 13 reconciliation

Batch 13 translates and moves the Phase 2.3-A Knowledge Runtime architecture plan, the Phase 2.3-B knowledge quality calibration plan, and the active corpus 59-question answer-hit review checklist. Each former Chinese path remains as a bilingual compatibility pointer; the documentation index links to the English destinations. The path registry now contains 26 entries, with 23 migrated destinations and 3 ownership holds. KB article path progress remains 12 of 15; E05 remains under #25 and E03/M07 under #47.

Following all 245 Stage A `TRANSLATE` paths through the registry, 222 remain at baseline paths and 23 resolve to migrated destinations. The same lexical fence scan finds 223 Han-bearing files, 6,471 Han lines outside fences, 489 inside fences, and 124,905 Han characters. Compatibility pointers are excluded by following migrated registry entries to their English destinations. These are raw inventory diagnostics, not a completion percentage.

The 59 checklist query and candidate-answer rows remain unchanged multilingual evaluation data. Batch 13 recorded the then-unresolved discrepancy between its source documents. The owner subsequently resolved it in this [authoritative decision](https://github.com/IliaryLS/Mlogent/pull/58#issuecomment-7618365714): Phase 2.3-B uses single-reviewer evidence adjudication, and second-review confirmation is not required. The historical Batch 13 record is retained as a record of the state at that time. `canonical-en-v1`, its Retrieval Input Pin, frozen `b2-v1`, the v1 evaluation, and the 130-file runtime corpus remain unchanged. The Knowledge Schema baseline remains at 0 errors and 333 warnings, with no warning suppression. See [Batch 13](issue-55-batch-13.md) for document scope and fidelity evidence.

## Post-Batch 14 reconciliation

Batch 14 implements the accepted Batch 12/13 joint-review follow-up in the 59-question answer-hit checklist. The five review-priority procedure bullets are now English. The matched-document column and its accompanying note identify each path as a historical corpus-snapshot reference; this checklist records no snapshot commit or content digest, so these paths are not assertions about current canonical locations and must not be silently remapped.

The 59 `BENCH.*` rows and 59 rationale rows remain byte-identical to Batch 13. Batch 14's claim requiring a second reviewer for all 59 candidates was erroneous and is superseded by this [authoritative owner decision](https://github.com/IliaryLS/Mlogent/pull/58#issuecomment-7618365714): single-reviewer evidence adjudication governs, and the primary reviewer gives final confirmation of labels and evidence scope. These candidate rows are not accepted labels; calibration Manifest and threshold gates remain unmet and unchanged.

The Stage A registry remains at 26 entries (23 migrated destinations, 3 ownership holds); KB path migration remains 12 of 15. Across the 245 Stage A `TRANSLATE` entries, 222 remain at baseline paths and 23 resolve to registered English destinations. The lexical fence scan now finds 223 Han-bearing files, 6,466 Han lines outside fences, 489 inside fences, and 124,787 Han characters. Compatibility pointers are excluded by following migrated registry entries to their English destinations. These are raw inventory diagnostics, not a completion percentage. No runtime corpus, Retrieval Input Pin, frozen B2 input, v1 evaluation, or production infrastructure changed. The Knowledge Schema baseline remains 0 errors and 333 warnings, with no warning suppression. See [Batch 14](issue-55-batch-14.md) for the scope and validation evidence.

## Post-Batch 15 reconciliation

Batch 15 normally merged current main b812b21 before migrating two retained World/data-architecture design documents. It preserves the OAuth scope-upgrade change and its five-file implementation/test/manifest delta from main. The World backend plan and database architecture document now have stable IDs and English destinations; both old paths remain bilingual compatibility pointers, and the docs index links directly to English. The registry now contains 28 entries, with 25 migrated destinations and 3 ownership holds. KB path migration remains 12 of 15; E05 remains under #25 and E03/M07 under #47.

The World document retains its historical references in CHANGELOG, the v1.3.0 release record, and the pinned tools/README input. Those old-path references continue to resolve through the compatibility pointer; none was redirected to translated bytes. The database design retains its existing Chinese audit-report filename and the Chinese Mermaid node labels in its byte-identical code fence.

Following the 245 Stage A TRANSLATE entries through the registry, 220 remain at baseline paths and 25 resolve to English destinations. The same lexical fence scan finds 222 Han-bearing files, 6,364 Han lines outside fences, 489 inside fences, and 120,850 Han characters. Compatibility pointers are excluded by following migrated registry entries to their English destinations. These are raw inventory diagnostics, not a completion percentage. No KB article, runtime corpus input, Retrieval Input Pin, frozen B2 input, v1 evaluation, active index, or production infrastructure changed. The Knowledge Schema baseline remains 0 errors and 333 warnings, with no warning suppression. See [Batch 15](issue-55-batch-15.md) for scope and validation evidence.


## Post-Batch 16 reconciliation

Batch 16 translated comments and human-readable CI labels in .env.example, .gitignore, .github/workflows/ci.yml, and .github/workflows/gates.yml. Environment-variable names and values, ignore patterns, workflow behavior, and all protected path literals remain unchanged. The path registry remains at 28 IDs (25 migrated, 3 ownership holds); KB paths remain 12 of 15.

The branch integrates current main 7da06ea6f02d68d74ed48b8a4d065c6519da33c3. Its six-file update was limited to the repository manifest and OAuth/Ops implementation and tests. The current #25 and #47 changed-file lists do not overlap these four Batch 16 files. No corpus or retrieval pin changed; canonical-en-v1 remains 130 files with corpus SHA-256 8aa27936607e31554a28fe8f02038eb817e14c560d2a9126ba3e2a88796c42a2 and retrieval-input SHA-256 2a9f2e4b7a925baa2abff2550fa212860b55a18f54c81d880ab33a153b61eef5. Frozen b2-v1 remains unchanged.

Following all 245 Stage A TRANSLATE entries through the registry leaves 220 at baseline paths and 25 at English destinations. The scan found 6,309 Han lines outside fences, 489 inside fences, and 120,122 Han characters across all 245 resolved files, with zero missing paths. These raw diagnostics are not a completion percentage. See [Batch 16](issue-55-batch-16.md) for scope and validation.
