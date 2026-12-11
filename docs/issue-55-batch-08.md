# Issue #55 — Batch 08: internal tools documentation and data README

Batch 08 continues the accepted English-canonical migration in a maintained developer-documentation area. It also completes the nonblocking README-writer follow-up from the Batch 07 review. The open retrieval/runtime acceptance hold, frozen v1 exploratory evaluation, and #25/#47 ownership boundaries remain unchanged.

## Scope and content

- Translated and moved `docs/Tools分包.md` to [`docs/tool-package-layout.md`](tool-package-layout.md), registered as `DOC.TOOLS.LAYOUT.001`. The original document's 52 inline-code spans and heading hierarchy are preserved; the migrated file contains no Han or fullwidth characters.
- Added the English guide to [`docs/README.md`](README.md). No inbound references to the old path existed; the Stage A language inventory remains a historical baseline and the path registry records the old-to-new mapping.
- Corrected the generated data README's extractor path to `knowledge/tools/extract_rt.py`. Clarified that the repository's 28-record `turret_shots.json` is a separately generated companion table and is not an output of `extract_rt.py`; the extractor command now describes the JAR-reflected tables it actually generates.
- Added an offline deterministic writer regression using the eight checked-in JSON tables. It calls `write_readme` into a temporary directory without starting a JVM, compares the generated README to the checked-in output while normalizing only timestamp and elapsed-time fields, and asserts the restored item/liquid/pump conversion rows and companion-table provenance wording. The regression is wired into the Windows CI workflow.
- JSON values, knowledge article paths, the knowledge navigation index, runtime corpus pins, retrieval-input pin, frozen B2 data, and the Batch 06 query/evaluation artifacts are unchanged. Neither the translated developer guide nor the extractor README is an admitted runtime corpus input.

## Inventory checkpoint

Following the 245 Stage A `TRANSLATE` paths through the path registry, all 245 resolve: 231 remain at their baseline path and 14 are at registered English destinations. The current contents have 229 Han-bearing files, 7,221 Han-bearing lines outside fences, 493 inside fences, and 146,090 Han characters. These are audit counts, not a completion percentage.

## Validation

| Check | Result |
|---|---|
| Offline README writer regression | PASS; one test, all eight checked-in table fixtures, no JVM. |
| Python syntax compilation | PASS for `knowledge/tools/extract_rt.py` and the new regression. |
| Knowledge index consistency | PASS; `knowledge/tools/build_index.py --check` reports the index is current. |
| Versioned corpus regression | PASS; all eight tests in `test_knowledge_corpus_versions.py`. |
| Knowledge Schema check | PASS; 0 errors and 333 warnings, with no warning-code delta from Batch 07 (`W_DATA_RECORD=1`, `W_NO_COUNTEREXAMPLE=88`, `W_NUM_NO_SOURCE=206`, `W_SRC_FORMAT=32`, `W_TOKENS_MISSING=5`, `W_TOKENS_STALE=1`). |
| Documentation protected-span audit | PASS; 52 inline-code spans and heading levels match the source document. |
| Generated README fact audit | PASS; numeric-token multiset unchanged from Batch 07; all 319 lines are generated deterministically from the checked-in output fixtures apart from normalized time fields. |
| Path and whitespace audit | PASS; registry resolves the new path, no operational references remain on the old path, and `git diff --check` is clean. |

The full reflection extractor was not run because the official server JAR and JRE are not present in this checkout. The 333 schema warnings were not suppressed. The seven unpinned historical evidence rows remain stale, exact `50fafb4` replay remains blocked, and the admitted canonical Search→Read evaluation remains with #25. PR #58 stays Draft and Issue #55 stays open; no merge, release, index publication, production activation, or deployment was performed.
