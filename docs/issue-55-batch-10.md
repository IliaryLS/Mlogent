# Issue #55 — Batch 10: MCP deployment documentation

**Date:** 2026-12-11  
**Scope:** maintained deployment guide and its active navigation references  
**Status:** Draft migration batch; independent review requested with the next substantive milestone

## Changes

- Moved the maintained guide from `docs/MCP部署.md` to the registered canonical path `docs/mcp-server-deployment.md` as `DOC.MCP.DEPLOY.001`.
- Replaced the former Chinese path's full guide with a short, explicit compatibility page linking to the canonical English guide. The Chinese README and systemd template can continue using that stable path; historical releases keep their original snapshot.
- Updated the English project README, documentation index, tools index, and Stage A language inventory. The existing release selector already packages the complete `docs/` tree, so the moved guide and compatibility page are both included without changing packaging logic.
- Preserved the deployment guide's transport contract, authorization boundaries, security requirements, configuration keys, values, commands, numeric limits, and stated rollback behavior. The systemd template and production infrastructure were not modified or activated.

## Fidelity and inventory

- All 159 ordered inline-code spans and the heading-level sequence match the source guide.
- All 13 fenced examples remain. The transport-shape annotations and the human-readable profile `label` values are translated; machine-readable keys, endpoints, permission fields, and numeric values are retained.
- The guide has no Han or fullwidth characters. The independent numeric-token audit matches all 51 source numeric tokens.
- Following the 245 Stage A `TRANSLATE` entries through the path registry, 229 remain at baseline paths and 16 resolve to registered English destinations. The Han scan reports 226 Han-bearing files, 6,926 lines outside fences, 489 inside fences, and 138,409 Han characters. These are inventory diagnostics, not a completion percentage; the compatibility page is a localized pointer and is not scanned as the migrated guide.
- No runtime corpus or retrieval pin, frozen B2 input, v1 evaluation, knowledge article, or production index was changed. No Schema warning was suppressed.

## Local validation

| Check | Result |
|---|---|
| Protected content audit | PASS — 159 ordered inline-code spans, heading hierarchy, 51 numeric tokens, and 13 fenced examples accounted for; no Han/fullwidth characters in the English guide. |
| Active path references | PASS — canonical README/index/tools links resolve; the old Chinese path exists as a compatibility page. The release selector covers the whole `docs/` tree. |
| `git diff --check` | PASS. |
| `python tools/check_manifest.py --write` then `python tools/check_manifest.py` | PASS — regenerated and verified 418 covered files. |
| `python knowledge/tools/build_index.py --check` | PASS — `knowledge/index.json` matches the source tree. |
| `python tests/kbruntime/test_knowledge_corpus_versions.py` | PASS — 8 tests. |
| `python knowledge/tools/check_kb.py --root knowledge --all --json` | PASS — 0 errors, 333 warnings; warning baseline unchanged. |
| `python gate.py --full` | FAIL overall: 58/68 steps passed, 1 warning, 6 skips, and 3 failures. `mcphttp` had one `mlog_kb` test receive `corpus_integrity_error` instead of `found`; `kbgrep` returned mode `unavailable` where the test expects `hybrid`, `sparse`, or `keyword`; `source-roundtrip` requires a Java runtime and Mindustry server JAR absent from this checkout. The gate also skipped `mindcode`, `scenario`, `modifier`, `differential`, `probes`, and `logicd`; its local KB freshness step warned that `out/_kb/kb.sqlite3` is absent. These runtime/integration failures were not changed in this documentation batch. |

The full local gate is not a pass and does not establish canonical Search→Read acceptance. Runtime ownership and the seven stale historical references remain as previously reviewed; this batch does not alter those holds. Exact-head GitHub Actions results are recorded in the PR after they finish.
