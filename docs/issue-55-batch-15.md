# Issue #55 — Batch 15 Migration Report

## Scope

This batch migrates two retained design documents as a World and data-architecture group:

| Document ID | Canonical English path | Scope |
| --- | --- | --- |
| DOC.WORLD.BACKEND.REFRACTOR.001 | docs/world-backend-refactor-plan.md | World module boundaries, lifecycle and failure behavior, verification record, and outstanding acceptance items |
| DOC.DATABASE.ARCHITECTURE.BOUNDARIES.001 | docs/database-architecture-and-data-boundary-design.md | Data authority, database boundaries, proposed schemas, migrations, fencing, transactions, and recovery constraints |

Each former Chinese path remains as a bilingual compatibility pointer. The documentation index links directly to the English documents. The registry now has 28 entries, with 25 migrated destinations and 3 ownership holds. KB article path progress remains separate at 12 of 15; E05 remains held by #25 and E03/M07 by #47.

## Main and ownership synchronization

Before editing, the branch fetched and normally merged current main commit b812b21, which adds an OAuth scope upgrade challenge and related tests. Its five changed files do not overlap these two documentation sources. The merge also updates the repository manifest and is preserved in this branch.

The current changed-file lists for #25 and #47 were checked before the batch. #25 owns the Phase 2.3-C evaluation/runtime files and Knowledge Runtime implementation; #47 owns four KB articles. Neither PR changes the two selected documents. No #25- or #47-owned file was edited.

## Fidelity and cross-references

Protected-span checks against the source documents found:

- World backend plan: 69 lines, 7 heading entries, 40 ordered inline-code spans, and 18 numeric tokens; no fenced code blocks. Historical implementation status and the remaining door-acceptance condition are preserved.
- Database architecture: 443 lines, 23 heading entries, 86 ordered inline-code spans, and 102 numeric tokens. All 7 fenced examples are byte-identical. Implemented versus proposed stages, schema and fencing constraints, and the dated design status are preserved.
- The database document retains its existing Chinese audit-report filename in prose and Chinese node labels inside the Mermaid code block. The audit filename exists in the repository and remains a protected path reference.

The docs index now links directly to both canonical English paths. Existing CHANGELOG and v1.3.0 release-history references to the World plan still resolve through its legacy pointer. The pinned tools/README.md input also remains unchanged and keeps its old path reference, which resolves through that pointer. No historical link was silently retargeted.

## Inventory

Following all 245 Stage A TRANSLATE entries through the registry leaves 220 at their baseline paths and resolves 25 to migrated destinations. Using the same lexical fence scan as prior batches, the updated tree contains 222 Han-bearing files, 6,364 Han lines outside fences, 489 inside fences, and 120,850 Han characters. Compatibility pointers are excluded by following migrated registry entries to their English destinations. These are raw inventory diagnostics, not a completion percentage.

## Validation and boundaries

- Protected-span, heading, numeric-token, and fenced-block audits passed for both translations.
- Registry uniqueness and target checks passed; all 25 migrated destinations exist and all 3 ownership-held destinations remain absent. Documentation navigation and both bilingual compatibility pointers resolve.
- python tools/check_manifest.py --write and python tools/check_manifest.py passed with 419 manifest entries; python knowledge/tools/build_index.py --check and git diff --check passed. The full local gate was not rerun for this documentation batch.
- The migration delta changes documentation, navigation, and the path registry only. No knowledge article, runtime corpus input, Retrieval Input Pin, frozen b2-v1 input, v1 evaluation, active index, or production infrastructure changed. Batch 14's claim requiring second-review confirmation for all 59 candidates was erroneous and is superseded by the [authoritative owner decision](https://github.com/IliaryLS/Mlogent/pull/58#issuecomment-7618365714): single-reviewer evidence adjudication is authoritative, and the primary reviewer gives final confirmation of each label and evidence scope. No candidate row is promoted to an accepted calibration label.

PR #58 remains Draft and open, and Issue #55 remains open. Exact-head Actions results will be recorded in the PR description after completion. No merge of PR #58, release, active-index publication, or deployment is authorized.
