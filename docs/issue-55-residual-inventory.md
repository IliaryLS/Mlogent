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

1. Continue maintained prose by domain, preserving technical values and protected examples.
2. Reconcile the 15 KB path entries with #25/#47, then move evidence-linked article paths only with the reviewed retrieval/runtime sequence, regenerated navigation, links, manifests, and historical-reference tests.
3. Build an isolated `canonical-en-v1` retrieval evaluation with fixed corpus, sample IDs, K, tokenizer/expansion settings, and resource budget. Keep English and paired multilingual queries separate from the frozen B2/C2 results. Run it only against an explicitly pinned candidate index; no production index is involved.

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
