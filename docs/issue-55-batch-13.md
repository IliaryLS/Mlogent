# Issue #55 — Batch 13 Migration Report

## Scope

This batch translates and moves three related Phase 2.3 Knowledge Runtime and answerability-review documents:

| Document ID | Canonical English path | Scope |
| --- | --- | --- |
| `DOC.PHASE2.3A.KNOWLEDGE.RUNTIME.001` | `docs/phase2.3a-knowledge-runtime-architecture-and-implementation-plan.md` | Knowledge/code index boundaries, staged index publication, MCP query flow, safeguards, and implementation plan |
| `DOC.PHASE2.3B.KNOWLEDGE.CALIBRATION.001` | `docs/phase2.3b-knowledge-quality-calibration-plan.md` | Answerability labels, evidence adjudication, calibration gates, abstention policy, and current readiness status |
| `DOC.PHASE2.3B.ACTIVE.CORPUS.REVIEW.001` | `docs/phase2.3b-active-corpus-59-answer-hit-review-checklist.md` | Manual-review candidates and their original multilingual query, answer, and evidence data |

Each former Chinese path remains as a bilingual compatibility pointer. The documentation index links to the canonical English destinations, and the path registry now has 26 entries: 23 migrated destinations and 3 ownership holds. This count is separate from KB article path progress, which remains 12 of 15; E05 is held by #25 and E03/M07 by #47.

## Fidelity and review notes

The translations retain the source structure and technical content, including planned versus completed work, safeguards, numeric thresholds, status, commands, identifiers, and acceptance criteria. Protected-span checks against the source found:

- Phase 2.3-A: 43 ordered inline-code spans, 2 byte-identical fenced blocks, and matching heading levels and numeric-token multisets.
- Phase 2.3-B calibration: 69 ordered inline-code spans, no fenced blocks, and matching heading levels and numeric-token multisets.
- The 59-question checklist: 516 inline-code spans and matching heading levels and numeric-token multisets. All 59 `BENCH.*` data rows retain their original multilingual questions, candidate answers, source anchors, and matching-document paths. Their 59 evidence/rationale rows are unchanged except for translating the row label from `↳ 理由` to `↳ Rationale`.

The checklist remains multilingual evaluation data. Its questions and candidate answers have not been translated or altered, and the 59 rows remain prioritization candidates rather than verified answer-quality labels.

The two source documents contain a process discrepancy that translation does not resolve: the calibration plan specifies single-reviewer evidence adjudication and says a second blind reviewer is not required, while the 59-question checklist calls for final confirmation by a second reviewer. Keep this conflict visible for the owning reviewers to resolve before executing calibration; this migration makes no policy choice.

The Phase 2.3-A guide preserves its source CLI example placeholder `--output <临时数据库>` exactly. This is a protected placeholder, not translated prose.

## Inventory

Following all 245 Stage A `TRANSLATE` entries through the registry leaves 222 at their baseline paths and resolves 23 to migrated destinations. With the same lexical fence scan used for Batch 11, the Batch 13 tree contains 223 Han-bearing files, 6,471 Han lines outside fences, 489 inside fences, and 124,905 Han characters. Compatibility pointers are excluded by following migrated registry entries to their English destinations. These are raw inventory diagnostics, not a completion percentage.

The Batch 12 report and residual inventory were reconciled in this batch against the committed Batch 12 tree: the verified figures are 224 Han-bearing files, 6,648 Han lines outside fences, 489 inside fences, and 129,349 Han characters. The baseline-path and destination counts remain 225 and 20 respectively.

## Validation and boundaries

- The source-fidelity audit confirmed ordered protected spans, identical Phase 2.3-A code fences, checklist data-row preservation, heading hierarchy, and numeric-token parity.
- Documentation links and registry targets were checked for the three English destinations and their compatibility pointers. The three ownership-held destinations remain absent.
- `python tools/check_manifest.py --write` and `python tools/check_manifest.py` passed; the manifest covers 419 files. `python knowledge/tools/build_index.py --check` and `git diff --check` passed. Navigation and compatibility-pointer checks passed for all three destinations, and the registry audit found 26 unique IDs/targets, 23 existing migrated destinations, and 3 absent ownership-held destinations. The full `gate.py --full` was not rerun for this documentation-only batch.
- The Knowledge Schema baseline remains 0 errors and 333 warnings. No warning was suppressed.
- No knowledge article, runtime corpus input, Retrieval Input Pin, frozen `b2-v1` input, v1 evaluation, runtime code, active index, production setting, or infrastructure was changed.
- The source documents continue to state that Phase 2.3-B has not passed its sample-count and formal Manifest-freeze criteria. This batch does not enable threshold scanning, probability calibration, production abstention, or publication of an active index.

PR #58 remains Draft and open, and Issue #55 remains open. This batch does not authorize merge, release, production index activation, or deployment. Exact-head GitHub Actions results are recorded in the PR description after they complete.
