# Issue #55 — Stage B, Batch 05

**Status:** prepared for independent review; PR #58 stays Draft. No merge, release, publication, index activation, or production change.

## Domain and path migration

This batch migrates the retained repository-structure/data-flow developer guide as one coherent document domain. The document is not one of the 130 canonical knowledge-corpus inputs and has no evidence token or public API identity.

| Document ID | Previous path and SHA-256 | Candidate path and SHA-256 | Change |
|---|---|---|---|
| `DOC.REPO.STRUCTURE.001` | `docs/项目结构与数据流.md`<br>`d0ae30e0ec1f1f114b6d2dcfae65a423d5d8afd1fc5da5ccfafe204c73b3d1ae` | `docs/repository-structure-and-data-flow.md`<br>`fd7d9179aec882952af4a8bf60212230955cb62a0f3cdd22b2bbf98f1d86f753` | Translate maintained prose and migrate the active README link; preserve the fenced diagram and all command/code spans. |

The approved path map now contains 15 indexed KB article entries plus this separately identified developer document. `docs/README.md` uses the English path. `docs/issue-56-repository-boundary-audit.md` retains the old path as a historical audit reference. No other active repository link to the old path was found.

## Residual inventory and corpus boundary

See [the reconciled residual inventory](issue-55-residual-inventory.md) for per-disposition counts, Han-scan method/limits, localization and historical classes, generated/deferred ownership, and the remaining path/evaluation gates. The report is tied to pre-batch PR head `197896fe883a2510801f451c8e82119f04f20761`.

The move and translation are outside `canonical-en-v1`. The exact corpus-input checkpoint remains the `knowledge/` snapshot at `197896fe883a2510801f451c8e82119f04f20761`; Batch 05 changes no pinned knowledge or retrieval-input path. The candidate corpus count/digest remain 130 / `37b7f68b5b671e1b7b67f0efd2ed0c2844e980a7dc9fe052ac4814a36000b8d6`; the retrieval-input pin remains `379cd69f934707d2a6178d899b71ee4308bafd970dcfe0242785237adbd0d88a`. The frozen B2 corpus pin remains `6319a0a6bb8a73068c811074a972de7d37cb3182b7b4fa70a1b715b5aeb41e99`. No knowledge article, B2 file, benchmark label, query sample, or index artifact was changed or published.

## Protected-span and link checks

- Source and candidate both contain 113 lines. The fenced diagram is byte-for-byte identical, and the ordered sequence of all 135 inline code spans is identical. Two lines retain the Chinese `<版本>` placeholder inside code spans; those examples remain protected.
- Registry IDs and proposed targets are unique after NFC normalization and case-folding. All 15 KB targets are collision-free against the Stage A paths; both old KB source paths and proposed targets remain unmoved/uncreated. The new document ID maps only to its new path.
- The old path is absent, the English target exists, and `docs/README.md` links to it. The old path remains only in the Stage A inventory, migration registry, this batch record, and the historical #56 boundary audit.
- `git diff --check` — PASS.

## Retrieval evaluation status

No retrieval-quality result is claimed for this document-only batch. The local environment has no `fastembed` module, and `gate.py` confirms that no local `out/_kb/kb.sqlite3` index is built. The active #25 workstream owns the cross-language Sparse evaluator/runtime changes; frozen B2 metrics are not reused as canonical-en results. Canonical-en multilingual quality metrics remain NOT_RUN and must be collected from a pinned isolated candidate index with fixed matched samples/settings after that boundary is available.

## Schema warning delta and validation

`python knowledge/tools/check_kb.py --json` — 0 errors, 333 warnings, matching the accepted Batch 04 baseline (delta 0). This batch changes no `knowledge/` source or checker inputs. No warning was filtered or suppressed.

## Local validation

- `python gate.py` — 57/62 PASS, four optional SKIP (`mindcode`, `scenario`, `modifier`, `differential`), one WARN because `out/_kb/kb.sqlite3` is absent. Runtime: 111.1 seconds.
- `python knowledge/tools/check_en.py` — 103/103 clean; this is only that check's file set, not repository completion.
- `python knowledge/tools/check_kb.py --json` — 0 errors, 333 warnings.
- `python tools/check_manifest.py` — 411 files verified.
- Protected-span, path-registry uniqueness/collision, README target, and old-path reference checks — PASS.
- `python knowledge/tools/build_index.py --check` — FAIL: reports `knowledge/index.json` as stale. The `knowledge/` tree and generator are identical to pre-batch head `197896f`; this documentation/path batch did not cause the stale result. Root cause is not yet established.
- Multilingual ranking evaluation — NOT_RUN: required local embedding package/index is unavailable and the active #25 evaluator changes remain separately owned.
