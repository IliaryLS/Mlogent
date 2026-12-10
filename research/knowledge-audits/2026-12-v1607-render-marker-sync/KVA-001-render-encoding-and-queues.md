# KVA-001 — Display command encoding, queue transfer, and headless execution

## Proposition and source

Original Mlogent claims under review:

- `knowledge/06-mlog/M05-绘制与文本.md:34–36` maps `draw stroke` to `p1` and says `col` has no parameters.
- M05 `:98–100` says direct `draw color r g b a` takes 0–1 floats and that `packcolor` supplies that command.
- `knowledge/06-mlog/instructions.json:2218` also says `packcolor` is used by `draw color`.
- M05 `:25,108` records 256 processor commands and a 1024-entry display queue from v159.3. `instructions.json:3063–3066` leaves overflow behavior open.
- M05 `:129` infers a headless early return means a display shows nothing, while marking the visual conclusion unverified.

Mindustry v160.7 `17012d61d9e4c3cbd9820d87e81c24495486ac53`; Arc v160.7 dependency `7445105cd2683daf5b9ac7033ebb07265d3e814d`. The v159.3 Mindustry source commit `58118440b981e4f96f75491ba776ca19e6c7ff18` and Arc dependency prefix `c039e0f325` were compared for command color/stroke behavior.

| Subclaim | Status | Evidence |
|---|---|---|
| `draw color` uses normalized float channels | **REFUTED** | SOURCE |
| `packcolor` is the operand form for direct `draw color` | **REFUTED** | SOURCE |
| `draw stroke` consumes `p1` | **REFUTED** | SOURCE |
| 256 / 1024 capacities and queue transfer behavior | **SOURCE_SUPPORTED** | SOURCE |
| Headless server skips command processing before consuming draw-print text | **VERIFIED**, only under the tested condition | SOURCE + RUNTIME |
| Actual display pixels / client visual result | **BLOCKED** | No graphical client |

## Source call path

1. `LStatements.DrawStatement` (`core/src/mindustry/logic/LStatements.java:142–172,181–184,239–254`) labels direct color fields r/g/b/a, defaults alpha to 255, and builds `DrawI` with a `GraphicsType` ordinal. Stroke's UI field is `x`.
2. `LVar.numi()` (`core/src/mindustry/logic/LVar.java:56–80`) casts numeric values to int, truncating fractions toward zero.
3. `LExecutor.DrawI.run` (`core/src/mindustry/logic/LExecutor.java:933–1029`) returns immediately if headless or its graphics buffer is full. `commandColorPack` takes raw double color bits from `x`; ordinary command fields use `numi()` and `packSign`.
4. `LogicDisplay` (`core/src/mindustry/world/blocks/logic/LogicDisplay.java:193–212,315–350`) decodes signed-magnitude fields. `commandColor` passes integer fields to `Color.toFloatBits(x,y,p1,p2)`; `commandStroke` consumes `x`.
5. Arc `Color.toFloatBits(int,int,int,int)` (`arc-core/src/arc/graphics/Color.java:142–164`) documents 0–255 channels and packs them as ABGR. Its float overload is separate. The packed-double form is the virtual `draw col <packedColor>` / `commandColorPack` path; `packcolor` takes normalized channels for this representation.

Both v159.3 and v160.7 Mindustry source use the integer overload for `commandColor`. Both versions set the processor/display capacities to 256/1024 and copy only `min(input, remaining)` commands before clearing the input. v159.3 names the transfer `flushCommands`; v160.7 routes through `LDrawable.draw`. The corresponding Arc `Color` overload at both pinned dependency versions documents 0–255 and packs the integers directly; no relevant version drift was found.

## Corrected rules and queue boundary

- `draw color r g b a` integerizes each argument. Use the normal byte range **0–255**. A fractional value such as `0.5` becomes `0`; it is not interpreted as 50%. Values outside the intended byte range are not clamped before Arc's integer packing.
- In the intended 0–255 range, direct color channels survive the 10-bit signed-magnitude fields exactly; it is not an approximate 8–10-bit normalized-float conversion.
- `packcolor out r g b a` takes normalized components and produces a packed double bit pattern. Use `draw col out` or a color literal for that packed value, not `draw color`.
- `draw stroke width` stores its width in the `x` field. `p1` is not the stroke input.
- Fields are signed magnitude (`abs(value) & 511`, separate sign bit), not float or two's complement. Values in −511…511 are represented exactly; higher magnitudes are masked, not clamped.
- v160.7 has `maxGraphicsBuffer=256` and `maxDisplayBuffer=1024`. `DrawFlushI` calls a target only if it is `LDrawable` and `drawable(exec)` succeeds, then clears the processor buffer unconditionally (`LExecutor.java:1032–1048`). An invalid or unauthorized target drops pending commands.
- A valid display appends only `min(input size, remaining capacity)` commands in order (`LogicDisplay.java:127–140`). If only a prefix fits, the suffix is lost when the entire input buffer is cleared. If no room remains, old queue entries stay and no new ones are appended. A flush/operation counter is not proof that a frame was rendered.

## Experiment and result

[`probes/headless-draw.mlog`](probes/headless-draw.mlog) ran on the official v160.7 `server-release.jar` through Mlogsim's real LExecutor, with Java 21, a headless **micro-processor**, and 5 ticks. The checked-in result records `processor_block: "micro-processor"` and executor text `AB` after `draw print` between the two print operations. This matches `DrawI` returning before the command can expand glyphs or clear the text buffer. This fixture does not establish behavior specific to world processors.

The probe had no linked display and reported no pixels. The source explains the headless skip; the claim “the display appears blank” remains **BLOCKED**. [`probes/draw-color-stroke.mlog`](probes/draw-color-stroke.mlog) is a graphical follow-up input, not a passing visual test.

## Reproduction, counterexamples, and limits

The headless probe source is:

```mlog
draw color 255 0 0 255
print "A"
draw print 10 10 0
print "B"
stop
```

Counterexample: `draw color 0.5 0 0 1` does not encode half-red at full alpha; integerization makes the first and alpha channels 0 and 1. `draw stroke 6` places 6 in `x`.

Queue saturation and partial acceptance are source evidence only: headless `DrawI` never populates a buffer. Not tested here: real pixels, framebuffer dimensions, `draw image` initialization, client-side flush timing, and multi-processor order.

## Mlogent impact and acceptance

No formal KB file is changed here. A later selective promotion should correct M05 color/stroke descriptions, distinguish `draw col` from `draw color`, and describe prefix acceptance, suffix loss and unconditional buffer clearing. Keep headless behavior scoped to the server execution path.

Suggested regressions: (1) semantic assertions for integer RGBA, packed `draw col`, and stroke `x`; (2) real-LExecutor headless `AB` buffer assertion; (3) render-capable queue tests at 1022/1024 and 1024/1024, plus invalid and unauthorized targets. The third group remains **BLOCKED** in this cloud.
