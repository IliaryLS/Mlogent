# Issue #55 — Batch 10: MCP deployment documentation

**Date:** 2026-12-11  
**Scope:** maintained deployment guide and its active navigation references  
**Status:** Draft migration batch; independent review requested with the next substantive milestone

## Changes

- Moved the maintained guide from `docs/MCP部署.md` to the registered canonical path `docs/mcp-server-deployment.md` as `DOC.MCP.DEPLOY.001`.
- Replaced the former Chinese path's full guide with a short, bilingual compatibility page linking to the canonical English guide. Existing links from the Chinese README, English README, tools guide, and systemd template remain usable; historical releases keep their original snapshots.
- Updated the documentation index and Stage A language inventory. The root README and tools guide are pinned `canonical-en-v1` inputs, so their links deliberately remain on the explicit compatibility path until a new canonical corpus version is reviewed. The existing release selector already packages the complete `docs/` tree, so both files are included without changing packaging logic.
- Preserved the deployment guide's transport contract, authorization boundaries, security requirements, configuration keys, values, commands, numeric limits, and stated rollback behavior. The systemd template and production infrastructure were not modified or activated.

## Fidelity and inventory

- All 159 ordered inline-code spans and the heading-level sequence match the source guide.
- All 13 fenced examples remain. The transport-shape annotations and the human-readable profile `label` values are translated; machine-readable keys, endpoints, permission fields, and numeric values are retained.
- The guide has no Han or fullwidth characters. The independent numeric-token audit matches all 51 source numeric tokens.
- Following the 245 Stage A `TRANSLATE` entries through the path registry, 229 remain at baseline paths and 16 resolve to registered English destinations. The Han scan reports 226 Han-bearing files, 6,926 lines outside fences, 489 inside fences, and 138,409 Han characters. These are inventory diagnostics, not a completion percentage; the compatibility page is a localized pointer and is not scanned as the migrated guide.
- No final runtime corpus or retrieval pin, frozen B2 input, v1 evaluation, knowledge article, or production index was changed. No Schema warning was suppressed.

## Local validation

| Check | Result |
|---|---|
| Protected content audit | PASS — 159 ordered inline-code spans, heading hierarchy, 51 numeric tokens, and 13 fenced examples accounted for; no Han/fullwidth characters in the English guide. |
| Active path references | PASS — the docs index links directly to the canonical path; existing README/tools/systemd links resolve through the bilingual compatibility page. The release selector covers the whole `docs/` tree. |
| `git diff --check` | PASS. |
| `python tools/check_manifest.py --write` then `python tools/check_manifest.py` | PASS — regenerated and verified 418 covered files. |
| `python knowledge/tools/build_index.py --check` | PASS — `knowledge/index.json` matches the source tree. |
| `python tests/kbruntime/test_knowledge_corpus_versions.py` | PASS — 8 tests. |
| `python tests/kbruntime/test_mcp_release_corpus.py` | PASS — canonical `canonical-en-v1` pin restored at 130 files / SHA-256 `8aa27936607e31554a28fe8f02038eb817e14c560d2a9126ba3e2a88796c42a2`; B2 release copy verified at 130 files, and both isolated package indexes published 3,036 chunks. |
| `python knowledge/tools/check_kb.py --root knowledge --all --json` | PASS — 0 errors, 333 warnings; warning baseline unchanged. |
| `python tests/mcphttp/run_mcp_http_tests.py` | PASS — 63 tests. |
| `python tests/kbgrep/run_kbgrep_tests.py` | PASS — 16 tests; the existing test reader emits a non-failing `ResourceWarning`. |
| `python gate.py --full` | Corrected tree: FAIL only at `source-roundtrip` because Java and the Mindustry server JAR are absent; 60/68 steps passed, 1 warning and 6 skips. `mcphttp` and `kbgrep` both pass. `mindcode`, `scenario`, `modifier`, `differential`, `probes`, and `logicd` skipped; local KB freshness warned that `out/_kb/kb.sqlite3` is absent. On the initial push, the README path updates changed the pinned `canonical-en-v1` digest and caused two additional retrieval failures; restoring the README links to the explicit compatibility page removed those failures without changing the reviewed pin. |

The corrected full local gate is not a pass and does not establish canonical Search→Read acceptance. The exact `canonical-en-v1` digest is restored; this batch did not retune retrieval or alter the v1 evaluation. Runtime ownership and the seven stale historical references remain as previously reviewed; this batch does not alter those holds. Exact-head GitHub Actions results are recorded in the PR after the corrected head finishes.
