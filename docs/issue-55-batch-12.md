# Issue #55 — Batch 12 Migration Report

## Scope

This batch translates and moves three maintained Phase 2 documents as one concurrency and persistence documentation group:

| Document ID | Canonical English path | Scope |
| --- | --- | --- |
| `DOC.PHASE2.0.CONCURRENCY.001` | `docs/phase2.0-concurrency-stress-baseline.md` | Phase 2.0 workload, environment, measurements, observations, and limits |
| `DOC.PHASE2.1.RESOURCES.001` | `docs/phase2.1-resource-boundaries-and-scheduling-design.md` | Resource/lock inventory, scheduling model, metrics, implementation sequence, risks, and recorded acceptance |
| `DOC.PHASE2.2.PERSISTENCE.001` | `docs/phase2.2-persistence-implementation-plan.md` | Frozen B0–B7 plan, JSON migration procedure, rollback, test matrix, risks, and review conclusions |

Each former Chinese path is retained as a bilingual compatibility pointer. `docs/README.md` now links directly to the English guides, and `docs/issue-55-english-paths.tsv` records all three stable IDs and destinations. Links to the historical Phase 2.1 performance report continue to its original path; that report was not edited.

The Batch 11 report's truncated `canonical-en-v1` SHA-256 was corrected from 63 to 64 characters, ending in `c42a2`. This fixes report text only; no corpus pin or evaluation record was changed.

## Fidelity and inventory

The translations preserve their source document structure and technical content, including planned versus completed status, measurements, limits, commands, identifiers, error states, and acceptance conditions. Protected-span checks against the source files found:

- Phase 2.0: 27 ordered inline-code spans and 1 byte-identical fenced example.
- Phase 2.1: 89 ordered inline-code spans and no fenced examples.
- Phase 2.2: 73 ordered inline-code spans and no fenced examples.
- Heading levels and numeric-token multisets match in all three guides. The maintained English documents contain no Han characters.

The path registry now has 23 entries: 20 migrated destinations and 3 ownership holds. This overall registry count remains separate from KB path progress: 12 of 15 indexed KB article paths are migrated; E05 remains held by #25 and E03/M07 by #47.

Following the 245 Stage A `TRANSLATE` entries through the registry leaves 225 at their baseline paths and resolves 20 to migrated destinations. With the same lexical fence scan used for Batch 11, the inventory contains 224 Han-bearing files, 6,648 Han lines outside fences, 489 inside fences, and 129,349 Han characters. Compatibility pointers are excluded from the scan by following migrated registry rows to their English destinations. These are raw inventory diagnostics, not a completion percentage; the values were reconciled against the committed Batch 12 tree in Batch 13.

## Validation and boundaries

- `python tools/check_manifest.py --write` and `python tools/check_manifest.py` passed; the manifest covers 419 files, unchanged by this documentation-only batch.
- `python knowledge/tools/build_index.py --check` passed.
- Local link checks passed for the three English guides, their compatibility pointers, and the documentation index. Registry validation found no duplicate IDs or normalized target collisions; all migrated targets exist and all three held destinations remain absent.
- The historical `docs/Phase2.1性能对比与风险报告.md` is byte-identical to the Batch 11 base.
- No knowledge article, runtime corpus input, Retrieval Input Pin, frozen `b2-v1` input, v1 evaluation, runtime source, production index, or production infrastructure changed. Schema remains at 0 errors and 333 warnings; no warning was suppressed.
- The local full `gate.py --full` was not rerun for this documentation-only batch. Batch 11's environment failure remains visible: 60/68 passed, 6 skipped, one local-index warning, and `source-roundtrip` could not run because Java and the Mindustry server JAR are absent from this checkout.

PR #58 remains Draft and open, and Issue #55 remains open. This batch does not authorize merge, release, production index activation, or deployment. Exact-head GitHub Actions results are recorded in the PR description after they complete.
