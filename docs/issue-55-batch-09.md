# Issue #55 — Batch 09: coverage regression and Simulation VM plan

Batch 09 addresses the nonblocking coverage-test follow-up from the Batch 08 review and migrates a maintained simulation-isolation design plan. The work remains documentation and offline test tooling; it does not change simulation execution, release behavior, or production infrastructure.

## Scope and changes

- Extracted the existing README coverage calculation into the pure `compute_coverage(tables)` helper in `knowledge/tools/extract_rt.py`. The extractor's `main()` uses the same helper as the offline regression.
- Changed the writer regression to load all eight checked-in JSON tables and derive coverage from their records. It renders and compares the complete generated README, normalizing only the generation timestamp and elapsed-time fields.
- Added a mutation regression: clearing one populated `blocks.health` fixture value reduces the computed count by one, renders a different coverage row, and makes the unchanged checked-in README fail the full-output comparison. No JSON fixture, generated README value, or corpus pin was edited.
- Translated and moved `docs/Simulation VM Spike 设计与验证计划.md` to `docs/simulation-vm-spike-design-and-validation-plan.md`, registered as `DOC.SIMULATION.VM.SPIKE.001`, and added it to the documentation index.
- The translated plan retains the 72 ordered inline-code spans, heading hierarchy, and fenced architecture diagram. The translated document has no Han or fullwidth characters. Its recommendations and disclosed lack of benchmarks/prototypes remain unchanged.

## Inventory checkpoint

The 245 Stage A `TRANSLATE` entries all resolve through the registry: 230 remain at baseline paths and 15 use registered English destinations. The current scan finds 228 Han-bearing files, 7,082 Han-bearing lines outside fences, 493 inside fences, and 141,339 Han characters. These counts are audit diagnostics, not a completion percentage.

## Validation

| Check | Result |
|---|---|
| Offline README writer regression | PASS; 2 tests using all eight checked-in JSON fixtures, with no JVM. |
| Python syntax compilation | PASS for `knowledge/tools/extract_rt.py` and `tests/kbruntime/test_extract_rt_readme.py`. |
| Generated README consistency | PASS; coverage is recomputed from fixture records and the normalized full output matches the checked-in README. |
| Mutation negative case | PASS; a changed source record updates coverage and detects the now-stale README. |
| Protected-span audit | PASS; 72 ordered inline-code spans, heading levels, and the fenced architecture diagram match the original. |
| English-content scan | PASS; the migrated plan has no Han or fullwidth characters. |
| Whitespace check | PASS; `git diff --check`. |
| Exact-head GitHub Actions | PASS on implementation commit `b9223f78bf6ee7a9e0a79d14b980ec1c427c605f`: [Gates](https://github.com/IliaryLS/Mlogent/actions/runs/48737589055), [CI](https://github.com/IliaryLS/Mlogent/actions/runs/48737589175), and [Ops Runtime HTTP integration](https://github.com/IliaryLS/Mlogent/actions/runs/48737589062). Windows CI's offline README writer regression step also succeeded. |

The canonical corpus and retrieval-input pins, frozen B2 inputs, and Batch 06 v1 evaluation are unchanged. The Schema warning baseline remains 333 with no warnings suppressed. The full JAR/JRE reflection and full repository suite were not run. No production index, release, infrastructure, or runtime configuration was changed.
