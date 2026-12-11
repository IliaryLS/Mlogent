---
id: MLOG.EXEC.001
title: "Execution model overview: tick, @counter and the per-tick instruction budget"
domain: mlog
status: active
ver: [v160.7_rt, v159.3_src]
conf: S
src:
  - Mindustry-Source/core/src/mindustry/world/blocks/logic/LogicBlock.java:45-49
  - Mindustry-Source/core/src/mindustry/world/blocks/logic/LogicBlock.java:564-579
  - Mindustry-Source/core/src/mindustry/logic/LExecutor.java:41
  - Mindustry-Source/core/src/mindustry/logic/LExecutor.java:111-121
data:
  - 06-mlog/instructions.json#meta
  - 06-mlog/enums.json#enums
depends: []
tags: [execution model, tick, instruction budget, counter, ipt]
tokens: 598
---

# M01 Execution model overview

## In one sentence

A processor is not a "script interpreter process" but **an accumulator the game nudges once per tick**: every tick it banks `ipt × Δt` points of budget, each whole point runs one instruction, and the execution position is decided by the writable `@counter`.

## Rules / formulas

### 1. Per-tick budget (the accumulator pool)

The body of updateTile() at `LogicBlock.java:564-579`:

```text
accumulator = min(accumulator, maxInstructionScale * ipt)   // clamp first
while(accumulator >= 1):
    executor.runOnce()          // execute one instruction; @counter increments
    if(executor.yield): break   // yield: break occurs before accumulator--
    accumulator -= 1
accumulator += edelta() * ipt   // accumulate after the loop; the order matters
```

| Fact | Evidence |
|---|---|
| The budget is a pool **accumulated across ticks**, not an allowance reset each tick | `accumulator += edelta()*ipt` never clears it |
| A single tick banks at most `maxInstructionScale × ipt` points; the excess is dropped (clamped) | `if(accumulator > maxInstructionScale*ipt) accumulator = maxInstructionScale*ipt` |
| **An instruction that yields does not consume budget** | `break` comes before `accumulator--` |
| Long-run average throughput = `ipt` instructions/tick; 60 tick/s ⇒ `ipt×60` per second | steady state of the formula above | [src: knowledge/VERSION.md:1]

### 2. Processor model parameters

| Model | ipt | maxInstructionsPerTick | Size | Coverage radius (tile) | Source |
|---|---|---|---|---|---|
| micro-processor | 2 | 40 | 1×1 | 80 | Blocks.java:6846-6851 |
| logic-processor | 8 | 40 | 2×2 | 176 (=8×22) | Blocks.java:6853-6859 |
| hyper-processor | 25 | 40 | 3×3 | 336 (=8×42), uses 0.08 cryofluid | Blocks.java:6861-6869 |
| world-processor | 8 | **1000** | 1×1 | unlimited (Float.MAX_VALUE), needs privilege | Blocks.java:6949-6960 |

`range = 8 × tile count`: tilesize = 8 pixels, 1 tile = 8 world units (see the M05 coordinate section).

### 3. Program and pointer

- One mlog statement compiles into one `LInstruction` stored in an array; `@counter` is an index into that array.
- `runOnce()` (LExecutor.java:111-121):
  ```java
  if(counter.numval >= instructions.length || counter.numval < 0) counter.numval = 0;
  instructions[(int)(counter.numval++)].run(this);
  ```
  ⇒ **an out-of-range pointer does not crash, it just wraps to 0**; `@counter` is a double and is cast to int.
- `@counter` is **the only engine built-in variable you can `set`** (created by `LAssembler.putVar`, not a constant); `@unit`/`@ipt` are `putConst`, so `set` on them is silently dropped (see M02).
- The program size cap is `LExecutor.maxInstructions = 1000`; the parser uses the same constant at LParser.java:185, and the editor truncates with `statements.truncate(1000)` at LCanvas.java:148.
- Comments never enter the instruction array and **do not take a `@counter` index** (LParser strips `#`/`//` while parsing).

## Numbers

| Quantity | Value | Unit | Source |
|---|---|---|---|
| Logic frame rate | 60 | tick/s | converted via `Time.delta/60`, LExecutor.java:1206-1234 |
| maxInstructionScale | 5 | × | LogicBlock.java:45 |
| maxInstructionsPerTick (normal) | 40 | instructions/tick | LogicBlock.java:48 |
| maxInstructionsPerTick (world) | 1000 | instructions/tick | Blocks.java:6949-6960 |
| Program cap | 1000 | instructions | LExecutor.java:41 |
| Burst pool cap | 5×ipt (micro 10 / hyper 125) | instructions | product of the two rows above |

## Source anchors

| Location | Content |
|---|---|
| LogicBlock.java:45-49 | `maxInstructionScale=5` / `instructionsPerTick=1` / `maxInstructionsPerTick=40` / `range=8*10` |
| LogicBlock.java:260-265 | `float accumulator = 0`, `int ipt` |
| LogicBlock.java:397 | `asm.putConst("@ipt", instructionsPerTick)` |
| LogicBlock.java:559 | a non-privileged processor sets `ipt = instructionsPerTick` every frame (world processors may override it) |
| LogicBlock.java:564-579 | the budget loop itself (table above) |
| LogicBlock.java:582-599 | `updateLinks()`: `@links` is written with the **valid link count** (not the bound count) |
| Blocks.java:6846-6869 | parameters of the micro/logic/hyper models |
| Blocks.java:6949-6960 | world-processor (ipt=8, max=1000, privileged) |
| LExecutor.java:111-121 | `runOnce()` pointer normalisation + increment |

## Measured facts and counter-examples

- ✅【E】`print @tick` + `end` prints continuously; statements after `end` never run (assertion table L1-01/L1-02, claims.jsonl).
- ✅【E】`jump -1 always` is not a nop: `counter<0` is normalised to 0, which means run from the top (L1-04).
- Counter-example (a boundary that does not hold): **"exactly ipt instructions per tick" does not hold**. With micro, ipt=2: after a one-frame stall the accumulator can reach `5×2=10` and burst over the following ticks — this is the mechanism behind "logic suddenly speeds up after a stall".
- Counter-example: **"a yielding instruction also eats one unit of budget" does not hold**. When `wait` yields, `accumulator` is not decremented, so a wait loop does not slow down from budget being consumed.

## Common misconceptions

1. "It runs exactly `ipt×60` instructions per second." — right on the long-run average, **wrong instantaneously**; a stall clamps and drops budget, and after the stall the pool bursts.
2. "`@counter` can only be changed by jump/end." — `set @counter x` works just as well and is a documented way to jump.
3. "Instruction count is counted by lines, comments included." — comments take no index; `@counter` is a "statement number".
4. "world-processor only has a bigger range." — its max is 1000 (40 for normal processors) and it can run the world instruction set.

## Related

- M02 Variables and scope (`@counter`/`@ipt` writability differences)
- M08 Performance and limits (engineering consequences of the budget cap)
- E01 Execution model and budget (same model, source-level view)
