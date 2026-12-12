# Issue #55 — Batch 11: Mindcode integration and upstream deployment reconciliation

**Date:** 2026-12-11  
**Scope:** integrate #61, reconcile target-specific deployment guidance, and migrate the maintained Mindcode integration guide  
**Status:** Draft migration batch; exact-head GitHub workflows are tracked in PR #58

## Upstream integration and deployment guidance

- Merged `origin/main` at `a0e710820a07b0d1e27bfdb5d3939b4e192aa2e9` into the migration branch using a normal merge. The integration retains #61's World-control socket setup, including socket ownership/mode configuration before `listen`, fatal handling of permission failures, the non-root Linux permission regression, the Linux workflow job, and the complete socket-path directory trust guidance.
- Regenerated `MANIFEST.repo.sha256` against the combined tree; it covers 419 files. No production service, identity, firewall, group membership, ECS task, or index was changed.
- Clarified `docs/mcp-server-deployment.md`: `mlog:mlog` describes the checked-in systemd template only, not the identity of an ECS or Compose target. Identity, volume, permission, and capability changes require target-specific Ops/ECS compatibility review and approved maintenance. `network` diagnostics depend on the target Runtime `subjects` policy and platform compatibility; the guide no longer implies they are universally available.
- Audited tracked Markdown references to the MCP and Mindcode legacy paths. No in-repository links use heading fragments on either path. External bookmarks were not audited, so this batch does not claim full external fragment compatibility.

## Mindcode integration guide migration

- Moved the maintained guide from `docs/Mindcode集成.md` to `docs/mindcode-integration.md` as `DOC.MINDCODE.INTEGRATION.001` in the path registry.
- Kept `docs/Mindcode集成.md` as a bilingual compatibility pointer. `docs/README.md` links directly to the English guide; pinned root README and `tools/README.md` references remain on the old path and continue through the pointer.
- The guide retains its workstation-specific v3.21.0 deadlock report as scoped evidence, the 3.19.3 integration baseline, Java 22+ requirement, discovery order, failure behavior, output fields, and unimplemented items. No implementation or version claim was retested as part of translation.
- Protected-span audit: all 80 ordered inline-code spans match; all 6 fenced examples match byte-for-byte; heading levels match; all 72 numeric tokens match; maintained prose outside fences has no Han or fullwidth characters. Chinese comments inside the original fenced API examples remain unchanged as protected example text.

## Inventory and pins

Following the 245 Stage A `TRANSLATE` entries through the current path registry yields 228 baseline paths and 17 migrated destinations; the three E03, E05, and M07 destinations remain held. The current scan finds 227 Han-bearing files, 6,867 Han lines outside fences, 489 inside fences, and 137,455 Han characters. These raw counts include protected/localized material and are diagnostics, not a completion percentage.

No KB article, runtime corpus input, or retrieval input changed. `canonical-en-v1` remains 130 files at SHA-256 `8aa27936607e31554a28fe8f02038eb817e14c560d2a9126ba3e2a88796c42a2`; the 11-file retrieval-input pin remains `2a9f2e4b7a925baa2abff2550fa212860b55a18f54c81d880ab33a153b61eef5`; frozen `b2-v1` remains 130 files at SHA-256 `6319a0a6bb8a73068c811074a972de7d37cb3182b7b4fa70a1b715b5aeb41e99`. The exploratory v1 evaluation was not changed. Schema validation remains 0 errors and 333 warnings; no warning was suppressed.

## Local validation

| Check | Result |
|---|---|
| Protected-span and structure audit | PASS — 80 inline spans, 6 byte-identical fences, matching heading levels and 72 numeric tokens; no Han/fullwidth text outside fences. |
| Path registry and compatibility links | PASS — 20 rows, no normalized duplicate targets or baseline collisions; all 17 migrated targets exist, and the 3 held targets remain absent. No tracked legacy-path heading-fragment links found. |
| `python tools/check_manifest.py --write` then `python tools/check_manifest.py` | PASS — regenerated and verified 419 files after #61 integration. |
| `python knowledge/tools/build_index.py --check` | PASS — `knowledge/index.json` matches the current source tree. |
| `python tests/kbruntime/test_knowledge_corpus_versions.py` | PASS — 8 tests. |
| `python tests/kbruntime/test_mcp_release_corpus.py` | PASS — canonical EN and B2 each verified at 130 files; both isolated package indexes published 3,036 chunks. Canonical EN and B2 hashes match their reviewed pins. |
| `python tests/mcphttp/run_mcp_http_tests.py` | PASS — 63 tests. |
| `python tests/kbgrep/run_kbgrep_tests.py` | PASS — 16 tests; one existing non-failing `ResourceWarning`. |
| `python knowledge/tools/check_kb.py --root knowledge --all --json` | PASS — 0 errors, 333 warnings. |
| `python gate.py --full` | FAIL only at `source-roundtrip`: Java and the Mindustry server JAR are absent. Summary: 60/68 steps passed, 6 skipped (`mindcode`, `scenario`, `modifier`, `differential`, `probes`, `logicd`), one warning because the local `out/_kb/kb.sqlite3` is absent, and one environment failure. All other listed gate steps passed, including `worldsleep`, `mcphttp`, `resourcescheduler`, `kbgrep`, corpus, and coverage. |

The real Linux UID/GID permission regression was not run on this Windows workstation; it is covered by #61's Linux Actions job and must pass on the exact final head. No release, production index activation, deployment, or service restart was performed.
