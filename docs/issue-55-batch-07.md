# Issue #55 — Batch 07: machine-readable fact tables

Batch 07 translates the maintained prose for the machine-readable fact tables and their generator. It follows the accepted Batch 06 review: the v1 multilingual experiment stays frozen and exploratory, and retrieval/runtime acceptance remains with #25.

## Scope and content

- Translated the usage documentation, comments, status text, and README writer in `knowledge/tools/extract_rt.py`.
- Regenerated `knowledge/00-data/README.md` from the eight checked-in JSON tables. Restored the item, liquid, and pump unit-conversion rows and preserved the source-derived `turret_shots.json` appendix, including its confidence level and untested v159.3-to-v160.7 runtime assumption.
- Updated obsolete `kb-stage` paths to the maintained `knowledge` paths used by this checkout.
- Left all JSON data values unchanged. Neither `knowledge/00-data/README.md` nor `knowledge/tools/extract_rt.py` is in the runtime corpus or retrieval inputs. Navigation and all corpus/evaluation pins remain unchanged.

The generated README remains 319 lines. Its numeric-token multiset matches the pre-migration version; the README and generator scan with zero Han and fullwidth characters. Executable sample code and command flags are unchanged; explanatory comments were translated, and stale paths were corrected. The README was rendered from the tracked JSON tables while preserving the recorded extraction timestamp. The official server JAR and JRE are absent from this checkout, so full server reflection was not rerun.

The v1 query set and [Batch 06 evaluation report](issue-55-multilingual-evaluation.json) remain untouched and frozen. The candidate corpus remains `canonical-en-v1`, 130 files, SHA-256 `8aa27936607e31554a28fe8f02038eb817e14c560d2a9126ba3e2a88796c42a2`; the frozen `b2-v1` baseline remains unchanged. No runtime index, service, or production infrastructure was changed.

## Inventory checkpoint

The Stage A 953-row registry remains a point-in-time baseline. Following its registered English destinations and the same Markdown fence scan, the 245 `TRANSLATE` paths currently resolve to 232 files at their original paths and 13 moved destinations. There are 230 Han-bearing files, 7,313 Han lines outside fences, 493 inside fences, and 148,124 Han characters. The two Batch 07 files now scan clean. These are raw audit counts, not a migration completion rate.

## Validation

| Check | Result |
|---|---|
| Python syntax compilation for `extract_rt.py` | PASS |
| `extract_rt.py --help` | PASS; help path does not start the server. |
| `knowledge/tools/build_index.py --check` | PASS; no navigation change required. |
| `knowledge/tools/check_kb.py --root knowledge --all --json` | PASS; 0 errors, 333 warnings; per-code delta 0 (`W_DATA_RECORD=1`, `W_NO_COUNTEREXAMPLE=88`, `W_NUM_NO_SOURCE=206`, `W_SRC_FORMAT=32`, `W_TOKENS_MISSING=5`, `W_TOKENS_STALE=1`). |
| `canonical-en-v1` corpus pin | PASS; 130 files and SHA-256 match the recorded candidate pin. |
| Retrieval-input pin | PASS; 11 inputs match SHA-256 `2a9f2e4b7a925baa2abff2550fa212860b55a18f54c81d880ab33a153b61eef5`. |
| Generated README checks | PASS; 319 lines, numeric-token multiset unchanged, no Han/fullwidth characters. |
| `git diff --check` | PASS. |
| Repository manifest | PASS; all 417 covered code/data files match. The manifest intentionally excludes docs/ and knowledge/. |

The existing 333 Knowledge Schema warnings were not filtered or suppressed. The seven unpinned historical evidence records remain stale and continue to block freezing; exact `50fafb4` replay remains blocked. Batch 06 metrics are not retuned or presented as runtime admission. PR #58 remains Draft and Issue #55 remains open.
