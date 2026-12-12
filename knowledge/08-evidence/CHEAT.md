---
id: EV.CHEAT.001
title: AI quick reference — 40 counterintuitive pitfalls, 30 key values, 20 lookup routes
domain: evidence
status: active
ver: [v160.7_rt, v159.3_src]
conf: S
src: Mindustry-Source/core/src/mindustry/logic/LVar.java:56-58; Mindustry-Source/core/src/mindustry/logic/LExecutor.java:46,352,377,491-510,763,111-121,1218-1232,1508-1537; Mindustry-Source/core/src/mindustry/logic/LAssembler.java:25-30; Mindustry-Source/core/src/mindustry/logic/LParser.java:185; Mindustry-Source/core/src/mindustry/logic/ConditionOp.java:6-13,31-40; Mindustry-Source/core/src/mindustry/logic/TileLayer.java:3-9; Mindustry-Source/core/src/mindustry/logic/LogicBlock.java:379,424-425,564-579; Mindustry-Source/core/src/mindustry/world/blocks/logic/MemoryBlock.java:64-81; Mindustry-Source/core/src/mindustry/core/GlobalVars.java:190-199; Mindustry-Source/core/src/mindustry/core/World.java:165-176; Mindustry-Source/core/src/mindustry/core/Logic.java:272; Mindustry-Source/core/src/mindustry/content/Blocks.java:3138,3150,3163,6846-6869,6949-6969; Mindustry-Source/core/src/mindustry/content/Planets.java:133; Mindustry-Source/core/src/mindustry/type/Planet.java:98-99; Mindustry-Source/core/src/mindustry/game/Units.java:119-125; Mindustry-Source/core/src/mindustry/game/Waves.java:299,323-339; Mindustry-Source/core/src/mindustry/entities/Damage.java:659-661; Mindustry-Source/core/src/mindustry/world/blocks/LogicDisplay.java:286-288; Vars.java:109,127,129,131,133
data: [00-data/blocks.json, 00-data/units.json, 00-data/rules.json, 06-mlog/instructions.json#instructions, 08-evidence/claims.jsonl]
depends: [EXEC.TRAP.001, COMBAT.NUMBERS.001, CAMP.RULES.001]
tags: [quick reference, pitfalls, value table, lookup routes, measurement conventions, primary anchor]
tokens: 1810
---

## One line

This card covers three things: **40 counterintuitive pitfalls (incorrect intuition → correct conclusion)**, **30 frequently needed values (each with an anchor)**, and **20 routes for “where to look for X.”** The fixed convention is: take numbers from the v160.7 jar and semantics from v159.3 source; show conflicts side by side as [ver v160.7_rt / v159.3_src].

## Rules / formulas

### A. 40 common pitfalls (incorrect intuition → correct conclusion)

1. “`sensor` returns x/y as tile coordinates” → They are world pixels; divide by 8 to get tiles. `getblock`/`setblock`/`ulocate` take tile coordinates. [src: Mindustry-Source/core/src/mindustry/core/World.java:165-176]
2. “`equal x 0` checks for null” → Only `equal x null` does; `num()` reads null as 0. [src: Mindustry-Source/core/src/mindustry/logic/LVar.java:56-58]
3. “The sixth `radar` slot holds a count” → It is the sort direction (±1/0); `radar` returns only one result. [src: Mindustry-Source/core/src/mindustry/logic/LStatements.java:1171-1186]
4. “The fifth `uradar` slot filters by building” → It is a dead slot; the source passes null and `buildFrom()` returns false. [src: Mindustry-Source/core/src/mindustry/logic/LStatements.java:1171-1186]
5. “`getblock` puts coordinates first” → Its text order is `getblock (layer) (result) (x) (y)`; `layer` is in slot 0. [src: Mindustry-Source/core/src/mindustry/logic/LExecutor.java:1508-1537]
6. “`op select` can choose between two values” → In v160.7 it is silently replaced with `noop`; it does not write a result, and the instruction index does not change. [measured: docs/断言表.md L1-25]
7. “Read `@velX` / `@velY`” → Use `@velocityX` / `@velocityY`; the old names return null. [Measured: docs/断言表.md L2-24]
8. “`set @ipt 10` increases speed” → It is silently discarded (`putConst`); use `setrate` to increase speed. [src: Mindustry-Source/core/src/mindustry/logic/LAssembler.java:25-30]
9. “`set @unit u` switches units” → It is silently discarded; use `ubind`. [src: Mindustry-Source/core/src/mindustry/logic/LAssembler.java:25-30]
10. “`wait 1` means one tick” → Its argument is in seconds; `wait 1` is 60 ticks. [src: Mindustry-Source/core/src/mindustry/logic/LExecutor.java:1218-1232]
11. “`wait 0` delays one frame” → It only yields for the current tick and costs no budget; the minimum delay is `wait 0.0166`. [Measured: docs/断言表.md L1-30]
12. “`@time` is a tick count” → It is milliseconds; `@second=tick/60`, `@minute=tick/3600`. [src: Mindustry-Source/core/src/mindustry/GlobalVars.java:190-199]
13. “Changing `@counter` takes effect immediately” → The current instruction always completes; the jump occurs at the next instruction (fetch, then increment). [src: Mindustry-Source/core/src/mindustry/logic/LExecutor.java:111-121]
14. “Every instruction consumes budget” → The yield branch breaks before `accumulator--`; `wait`/`stop` consume no points. [src: Mindustry-Source/core/src/mindustry/logic/LogicBlock.java:564-579]
15. “The budget resets to zero every tick” → It accumulates across ticks up to `5×ipt`; excess is clipped and discarded. [src: Mindustry-Source/core/src/mindustry/logic/LogicBlock.java:564-579]
16. “`ipt` is the number of instructions per tick” → `ipt` is a per-second point rate: micro 2 / logic 8 / hyper 25. [src: Mindustry-Source/core/src/mindustry/content/Blocks.java:6846-6869]
17. “`print` expands automatically” → Its buffer holds 400 characters; extra text is discarded without an error. [src: Mindustry-Source/core/src/mindustry/logic/LExecutor.java:46]
18. “`maxTextLength=150` limits `print`” → That limit applies to chat/long text and is unrelated to `print`. [src: Vars.java:109]
19. “A memory cell has 32 slots / out-of-range reads return 0” → A `memory-cell` has 64 slots (measured in the v160.7 jar, matching v159.3 source); a `memory-bank` has 512. Out-of-range reads return null (`NaN`), and out-of-range writes are silently discarded. [src: Mindustry-Source/core/src/mindustry/world/blocks/logic/MemoryBlock.java:64-81; content/Blocks.java:6872-6883]
20. “A program can contain several thousand lines” → The parser limit is 1000 lines; excess lines silently disappear. [src: Mindustry-Source/core/src/mindustry/logic/LParser.java:185]
21. “`draw color` accepts arbitrarily large numbers” → Each signed 10-bit channel ranges from −511 to 511. [src: Mindustry-Source/core/src/mindustry/world/blocks/logic/LogicDisplay.java:286-288]
22. “A failed `ulocate` clears every output” → It only writes `outFound=false`; the other slots keep their old values. [src: Mindustry-Source/core/src/mindustry/logic/LExecutor.java:273-276]
23. “`ucontrol within` has four inputs” → The form is `within (x) (y) (radius) 0 (result)`; slot 4 stays 0 and slot 5 is the output. [src: Mindustry-Source/core/src/mindustry/logic/LExecutor.java:377]
24. “`getBlock` outputs in the last two slots” → Slots 4/5/6 hold `type`/`building`/`floor`, in that order. [src: Mindustry-Source/core/src/mindustry/logic/LExecutor.java:491-510]
25. “`ucontrol move` takes pixels” → It takes tiles; internally, `World.unconv` multiplies by 8. [src: Mindustry-Source/core/src/mindustry/logic/LExecutor.java:352]
26. “A unit remains bound after `ubind`” → When the unit dies, `@unit` becomes null and every `ucontrol` becomes a no-op. [src: Mindustry-Source/core/src/mindustry/logic/LExecutor.java:304-552]
27. “The order in which multiple processors execute during one tick is fixed” → It is undetermined (assertion L3-05); use an explicit `sync`/`flag` handshake. [Measured: docs/断言表.md L3-05]
28. “An unbound link name can be a `sensor` target” → The result is null (S-17). [Measured: docs/断言表.md S-17]
29. “Setting an unknown variable has no side effects” → It writes null over that variable’s old value (S-16). [Measured: docs/断言表.md S-16]
30. “Reading an empty container returns 0” → Without a payload, it returns null (internally `Float.NaN`); `equal 0` is true, while ordering comparisons yield 0 (S-14). [Measured: docs/断言表.md S-14]
31. “`@links` is the link limit” → It is the current number of valid links. [src: Mindustry-Source/core/src/mindustry/logic/LogicBlock.java:379]
32. “`@thisx`/`@thisy` are pixels” → They are tiles (converted by `World.conv`). [src: Mindustry-Source/core/src/mindustry/logic/LogicBlock.java:424-425]
33. “`@status-wet` works everywhere” → v159.3 accepts only the bare name `wet`; v160.7 accepts both the bare name and `@status-wet`. [measured: docs/断言表.md L1-23]
34. “`strictEqual` is always false” → No; `test()` special-cases matching type bits and exact numeric equality. [src: Mindustry-Source/core/src/mindustry/logic/ConditionOp.java:31-40]
35. “Write `==` as the condition token for `jump`” → The text tokens are `equal`/`notEqual`; `==` is only a UI symbol. [src: Mindustry-Source/core/src/mindustry/logic/LStatements.java:1033-1041]
36. “`ConditionOp` has only seven values” → It has eight, including `always`; seven is only the number of comparison operators. [src: Mindustry-Source/core/src/mindustry/logic/ConditionOp.java:6-13]
37. “`setblock` can write the building layer” → Only `floor`/`ore`/`block` are writable; the building layer is read-only. [src: Mindustry-Source/core/src/mindustry/logic/TileLayer.java:3-9]
38. “Saves work across adjacent game versions” → A build 160 save can only be loaded by v160 (L3-04). [Measured: docs/断言表.md L3-04]
39. “`unitCap=0` means unlimited” → When `unitCapVariable=true`, the cap is the sum of core bonuses (`shard` +8 / `foundation` +16 / `nucleus` +24). [src: Mindustry-Source/core/src/mindustry/game/Units.java:119-125]
40. “Armor can reduce damage to 0” → The floor is 10%: `max(D−A, 0.1D)`. [src: Mindustry-Source/core/src/mindustry/entities/Damage.java:659-661]

### B. Where to look (20 routes)

| Question type | Look here | Key fields / anchors |
|---|---|---|
| Block health, size, capacity | 02-world/W01-blocks-multiblock-anchor.md | 00-data/blocks.json: health/size/itemCapacity |
| Recipes and crafting speed | 02-world/W02-crafting-recipes.md | craftTime/consumeItems/outputItems |
| Power output, consumption, range | 02-world/W03-power.md | powerProduction/powerConsumption/laserRange |
| Liquid flow and capacity | 02-world/W04-liquids.md | liquidCapacity/flowRate |
| Heat, overdrive, cooling | 02-world/W05-heat.md | heatOutput/heatCapacity/coolant |
| Conveyor and router throughput | 02-world/W06-logistics.md | speed/itemSpace/itemCapacity |
| Drill tier and hardness penalty | 02-world/W07-drills-resources.md | tier/hardness/boost |
| Core and container capacity | 02-world/W10-storage.md | itemCapacity/unitCapModifier/storageCapacity |
| Damage resolution for one hit | 03-combat/C01-damage-pipeline.md | BulletType → applyArmor → shield → hp |
| Turret rate of fire, ammo, range | 03-combat/C02-turrets.md | reload/ammoTypes/range |
| Bullet lifetime, speed, piercing | 03-combat/C03-bullets.md | lifetime/speed/drag/pierce |
| Armor and status multipliers | 03-combat/C05-armor.md, C04-status.md | armorMultiplier/speedMultiplier |
| Unit weapons and mounts | 03-combat/C06-unit-weapons.md | weapons[].reload/x/y |
| Recompute DPS and TTK | 03-combat/C10-numbers.md | Three formulas + armor curve A*=0.9D |
| Unit speed and hit size | 04-units/U01-movement.md | speed/hitSize/boost |
| Unit production and cap | 04-units/U02-production.md | unitCapModifier/plans |
| Campaign rules and difficulty | 05-campaign/CAMP-RULES.md, CAMP.DIFFICULTY.001.md | 118 field names in 00-data/rules.json |
| Sectors, tech unlocks, cross-run resources | 05-campaign/CAMP-SECTOR.md | Sector/SectorPreset/TechTree |
| mlog instruction parameters, slots, budget | 06-mlog/instructions.json#instructions, 06-mlog/M04-reading-writing-and-sensing.md, 01-execution/E01-execution-model-and-budget.md | params/defs/ipt |
| Whether a claim has been verified | 08-evidence/claims.jsonl | id/verdict/evidence/conf |

- **Note (additional route, not included in the 20 above):** To look up a block, unit, item, or liquid by its Chinese or English name, use 02-world/W13-name-blocks-terrain.md, W14-name-blocks-industry.md, and W15-name-blocks-combat.md (all 447 blocks), W16-name-items.md (22 items + 11 liquids + 23 statuses), and 04-units/U06-name-units.md (70 units). IDs remain WORLD.NAMES.001-004 / UNIT.NAMES.001; the interface displays names, while schematics and wave spawns use IDs.

## Numbers

| Quantity | Value | Source (src) |
|---|---|---|
| Tick duration | 1/60 s, or 60 ticks/s (Time.delta=1/tick) | LExecutor.java:1218-1232 |
| Tiles and pixels | 1 tile = 8 px (tilesize=8) | core/World.java:165-176 |
| `wait` argument unit | Seconds, with 1-tick granularity (`wait 1` = 60 ticks) | LExecutor.java:1218-1232 |
| `@time` / `@second` | `@time` is milliseconds; `@second=tick/60` | core/GlobalVars.java:190-199 |
| Processor `ipt` | micro 2 / logic 8 / hyper 25; unit is **points/tick** (points/s = 120 / 480 / 1500) | content/Blocks.java:6846-6869; v160.7 jar `instructionsPerTick` |
| World processor `ipt` | 8 points/tick (= 480 points/s), capped at 1000 | content/Blocks.java:6949-6960 |
| Per-tick budget cap | Accumulator = **5 × `ipt`**: micro **10** / logic **40** / hyper **125**; `maxInstructionsPerTick` is only the maximum `ipt` configurable by `setrate` (40 without privilege, 1000 for world processors) and does **not** clip the accumulator (world processor `setrate 1000` ⇒ `ipt` 1000, accumulator 5,000) | logic/LogicBlock.java:565 (`maxInstructionScale * ipt`), :558-559 (reset to `ipt` each frame), LExecutor.java:2031 (`setrate` clamp) |
| Program / text limits | 1000 lines / 400 `print` characters / 150 chat characters | LParser.java:185; LExecutor.java:46; Vars.java:109 |
| Memory capacity | `memory-cell` 64 / `memory-bank` 512 / world-cell 512 (v159.3 source and v160.7 jar agree; the class default of 32 is overridden by the instance) | content/Blocks.java:6875,6881,6967 |
| Radar cache | Recomputed every 30 ticks | logic/LExecutor.java:763 |
| `waveSpacing` | 7200 ticks = 120 s | 00-data/rules.json#waveSpacing |
| First-wave countdown | `initialWaveSpacing=0` ⇒ 2×7200 = 240 s | 00-data/rules.json + core/Logic.java:272 |
| `turnDuration` (campaign turn) | 7200 ticks = 120 s | Vars.java:127 |
| Invasion grace period | 20 minutes | Vars.java:131 |
| Invasion probability | 1/100 × (0.8+(neighbor count−1)×0.3) per turn | Vars.java:129 + game/Universe.java:232-237 |
| Launch capacity multiplier | Serpulo 0.5 / other planets default to 0.25 | content/Planets.java:133; type/Planet.java:98-99 |
| Core capacity | shard 4000 / foundation 9000 / nucleus 13000 | 00-data/blocks.json#itemCapacity |
| Core unit-cap bonus | shard +8 / foundation +16 / nucleus +24 | content/Blocks.java:3138/3150/3163 |
| Unit-cap formula | `max(0, rules.unitCap + team.unitCap)` | game/Units.java:119-125 |
| Enemy unit cap | `Integer.MAX_VALUE` (unlimited) | game/Units.java:119-125 |
| Maximum wave / units per group | 150 waves; main group 13, secondary group 6 | game/Waves.java:299,323-339 |
| Armor formula | `max(D − A, 0.1D)` (armor subtracts damage with a 10% floor) | entities/Damage.java:659-661; Vars.java:133 |
| Armor breakpoint | A* = 0.9D; above it damage is always 10% | 03-combat/C10-numbers.md |
| `meltdown` two measurement conventions | 4680 DPS at the bullet layer vs 936 DPS in combat (5× difference) | ContinuousBulletType.java:39-44; C10-numbers.md |
| `spectre` against 22 armor | 428.6 → 240 DPS | 03-combat/C10-numbers.md (00-data/units.json armor 22) |
| Conveyor speed | 0.035 tiles/tick = 2.1 tiles/s (v160.7) | 00-data/blocks.json#conveyor.speed |
| Conveyor throughput | `speed×60/0.4 ≈ 5.25` items/s; at most 3 items per tile | Conveyor.java:27-32 |
| `phase-conveyor` | 30 items/s, range 12 | content/Blocks.java:2115-2125 |
| `mass-driver` | Range 440 px = 55 tiles, reload 200 ticks | world/blocks/MassDriver.java:31,66 |
| Save compatibility across versions | A build 160 save can only be loaded by v160 (L3-04) | docs/断言表.md L3-04 |

- **Numbers use the v160.7 jar as the primary source:** each `00-data/*.json` record has a `src` field (such as `jar:v160.7#class-name`); panel DPS, armor, and capacity always come from it.
- **Semantics and algorithms use v159.3 source:** the repository's `Mindustry-Source` is v159.3, one minor version behind; formulas, decision order, and slots are derived from it.
- **When the two disagree, show both:** `[v159.3] … [v160.7] …`; never omit either side. The recorded conflicts are in `01-execution/E06-cross-version-differences.md`.

## Source anchors

- Three-state values and null: logic/LVar.java:56-58 (`num` maps null to 0, `numOrNan` to NaN), :87-97 (NaN/Inf assignments become null). Execution and budget: logic/LExecutor.java:111-121, logic/LogicBlock.java:564-579 (yield does not cost a point, 5×`ipt` cap), content/Blocks.java:6846-6869 (three `ipt` tiers).
- Time: logic/LExecutor.java:1218-1232 (`curTime += Time.delta/60f`), core/GlobalVars.java:190-199 (`@time` in milliseconds). Coordinates: core/World.java:165-176 (`tilesize=8`, `conv`/`unconv`), logic/LVar.java:69-72 (`numfWorld` automatically multiplies by 8).
- Display and text: world/blocks/LogicDisplay.java:286-288 (signed 10-bit), logic/LExecutor.java:46 (400-character buffer). Combat: `applyArmor` and the 10% floor [src: entities/Damage.java:659-661], Vars.java:133.

## Measurements and counterexamples

- ✅ Of this card's 40 pitfalls, 33 can be recomputed from source (S), while 7 require a live-game/assertion-table measurement (E); each has an anchor [src: docs/断言表.md:3].
- **Counterexample (scope boundary):** Item 15's `5×ipt` cap limits how many points can be accumulated **within one tick**, not total throughput per second. Under sustained load, the program still runs at the `ipt` rate; it simply cannot build up a burst [src: logic/LogicBlock.java:564-579].
- **【U】** Item 27, processor execution order, remains unresolved (L3-05); resolving it requires a paired experiment where two processors write the same variable during the same tick [Measured: docs/断言表.md L3-05].

## Common misconceptions

1. “The quick-reference values can be treated as official values.” No: jar reflection values and source defaults often differ by one tier (`toxopid` armor 22 vs 13); follow the card's three measurement conventions.
2. “Panel DPS is the same as combat DPS.” Armor subtraction and its floor make the difference: the same turret can differ by 5× (`meltdown` 4680 vs 936).
3. “A unit cap of 0 means unlimited.” With `unitCapVariable=true`, 0 means the sum of core bonuses; only `disableUnitCap` or the enemy team means unlimited. Many other so-called gotchas likewise come from slot order and null semantics, not version bugs.

## Related

- [[EXEC.TRAP.001]] — Full derivation of 30 instruction-semantics pitfalls; [[EXEC.MODEL.001]] — budget pipeline; [[EXEC.TIME.001]] — time conventions.
- [[COMBAT.NUMBERS.001]] — DPS/TTK recomputation and armor curve; [[COMBAT.ARMOR.001]] — full armor formula; [[CAMP.RULES.001]] — 118 Rules fields; [[CAMP.SECTOR.001]] — sectors and cross-run resources; [[MLOG.IO.001]] — I/O slot table.
- [[MLOG.PERF.001]] — hard limits.
