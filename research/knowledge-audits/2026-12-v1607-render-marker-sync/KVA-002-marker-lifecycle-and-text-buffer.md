# KVA-002 — Marker IDs and text-buffer consumers

## Proposition and source

`knowledge/06-mlog/instructions.json:4506–4561` documents `makemarker <type> <id> <x> <y> <replace>`, calls ID a unique identifier, and says the flag controls same-ID replacement. Issue #37 asks about collisions, replacement, lifecycle and `flushText` versus `printflush`. The server-only note at `instructions.json:4559` is audited in KVA-003.

Target: Mindustry v160.7 commit `17012d61d9e4c3cbd9820d87e81c24495486ac53`.

| Subclaim | Status | Evidence |
|---|---|---|
| Duplicate IDs with both `replace` values and removal/recreation | **VERIFIED** for the tested v160.7 headless world-processor run | SOURCE + RUNTIME |
| `flushText` on a missing target, a `TextMarker`, and a `ShapeMarker` | **VERIFIED** for the tested v160.7 cases; behavior depends on marker implementation | SOURCE + RUNTIME |
| Other marker subclasses consume text without displaying it | **SOURCE_SUPPORTED**; subclasses inheriting the default no-op `setText` follow this path | SOURCE |
| One world-level integer-key registry, save serialization | **SOURCE_SUPPORTED** | SOURCE |
| Cross-processor collision dynamic integration test | **UNVERIFIED** | Not run |
| Save/load, world transfer, text rendering, late join and client visuals | **BLOCKED** | No client or save-transfer experiment |

## Source call path

1. `MakeMarkerStatement` builds `MakeMarkerI` (`LStatements.java:2532–2567`); `SetMarkerStatement` builds `SetMarkerI` (`:2449–2524`). Both are privileged.
2. `MakeMarkerI.run` (`LExecutor.java:2322–2352`) converts ID with `numi()`, checks `state.markers.size() < 20000`, then creates only if `replace.bool()` or ID is absent.
3. `MapMarkers.add` (`game/MapMarkers.java:27–33`) uses one `IntMap` keyed by integer ID and replaces the prior object while updating visibility lists. `remove`, `write`, and `read` are at `:35–73`; `SaveVersion.writeMarkers/readMarkers` call those methods (`core/src/mindustry/io/SaveVersion.java:463–469`). This is source evidence for a world-level namespace and save serialization; this run did not load or transfer a save.
4. `SetMarkerI.run` (`LExecutor.java:2297–2318`) returns immediately if a non-remove target ID is absent. For an existing target, `flushText` calls `setText` and then clears the processor buffer.
5. `ObjectiveMarker.setText` (`MapObjectives.java:774`) is an empty default method. `TextMarker.setText` (`:1151–1158`) and `ShapeTextMarker.setText` (`:954–962`) override it and assign the buffer contents; they replace, not append. Marker classes such as `ShapeMarker` inherit the no-op method, so their target operation consumes the buffer without changing marker text or displaying that text.
6. `PrintFlushI.run` (`LExecutor.java:1167–1184`) prints only if the target is `LPrintable` and `printable(exec)`, then clears the buffer regardless.

Boundary: the `size < 20000` test occurs before the replace condition. At 20,000 existing markers, `replace=true` cannot replace one. IDs are Java `int` keys after `numi()` conversion; 20,000 is the maximum count, not the ID range.

## Experiment and actual result

[`probes/marker-lifecycle.mlog`](probes/marker-lifecycle.mlog) ran for 15 ticks on the official v160.7 server jar through the real world-processor LExecutor. [`results/marker-lifecycle-v160.7.json`](results/marker-lifecycle-v160.7.json) captures live marker object type, position and text.

| ID | Operation | Captured state |
|---:|---|---|
| 7 | Text at `(8,9)`, then same ID shape at `(30,30)` with `replace=false` | remains text at `(8,9)` |
| 8 | Text at `(10,11)`, then same ID shape at `(30,30)` with `replace=true` | becomes shape at `(30,30)` |
| 9 | Buffer A; missing-ID flush; flush ID 9; buffer B; `printflush`; buffer C; flush ID 9 | text is exactly C, not appended to A |
| 11 | Buffer M; missing-ID flush; flush ID 11 | text is M; the missing target did not consume it |
| 12 | Create text, remove ID, recreate as line | becomes line at `(40,41)` |

The runtime object confirms marker text C/M, but the JSON schema does not expose the message block's stored content. The `printflush` destination payload is supported by source; this output only shows the processor buffer was consumed. The separately generated preview PNG uses Java AWT and is not original-client visual evidence.

[`probes/marker-text-consumers.mlog`](probes/marker-text-consumers.mlog) is a type-specific contrast. It places a `ShapeMarker` at ID 100 and text markers at IDs 101–102, prints `lost at shape`, flushes ID 100, then flushes ID 101; ID 101 ends with empty text. It then prints and flushes `kept at text` to ID 102, which captures that exact text. The matching v160.7 runtime result is [`results/marker-text-consumers-v160.7.json`](results/marker-text-consumers-v160.7.json). This demonstrates buffer consumption and text-capable `TextMarker` assignment in the headless server fixture, not rendered pixels.

## Corrected reusable rule

Marker IDs are world-level integer keys. Allocate distinct IDs unless replacement is intended. For an existing ID, `replace=false` is a no-op; `replace=true` replaces the marker object; `setmarker remove` deletes it. `setmarker flushText` always consumes the processor text buffer when the marker exists. It replaces text only when that marker class implements `setText` (v160.7 `TextMarker` and `ShapeTextMarker`); classes inheriting `ObjectiveMarker`'s no-op method, including `ShapeMarker`, do not display the supplied text. If the marker is absent, it returns before clearing. `printflush` has a different destination and clears its buffer even if the target cannot print.

## Limits, impact, and acceptance

Rich-text tags, escaping, Unicode/font glyph widths, animation states, actual alignment, and rendered pixels were not measured. `marker_preview.py` is approximate. Save serialization is SOURCE_SUPPORTED; save/load and world transfer are not dynamically tested.

No formal `knowledge/` edit here. A later promotion should state the `replace` condition, shared world namespace, full-registry boundary, and marker-type-dependent text behavior. Suggested tests: duplicate with both flags; remove/recreate; missing `flushText` preserves buffer; TextMarker replacement; ShapeMarker no-op with buffer consumption; `printflush` valid/invalid target; 20,000-entry boundary. Real client/save/network tests remain required for their respective claims.
