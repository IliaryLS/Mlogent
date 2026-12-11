---
id: PATTERN.TARGET.001
title: Radar and targeting: filter/sort/order combinations and range checks
domain: pattern
status: active
ver: [v159.3_src, v160.7_rt]
conf: S
src:
  - "Mindustry-Source/core/src/mindustry/logic/LExecutor.java:752,761-763,812-814"
  - "Mindustry-Source/core/src/mindustry/ai/types/LogicAI.java:18,22,51-55,125-126"
  - "mindustry-blueprint/PATTERNS.md:1250-1323,936-960,2027-2043"
data: []
depends: [PATTERN.COMM.001]
tags: [radar, targeting, focus-fire, range, uradar, target]
tokens: 579
---

## One line

A building-backed `radar` instruction filters, sorts, and returns one target, refreshing its cached result every 30 ticks. Unit-centered `uradar` uses the bound unit's `LogicAI` per-instruction cache, which resets every 40 ticks. Recheck target validity and weapon range before acting. [src: LExecutor.java:761-763; LogicAI.java:51-55,125-126]

## Rules / formulas

Instruction signature (7 arguments):

```text
radar <target1> <target2> <target3> <sort> <source> <order> <output>
```

- target1/2/3: three filters, logically ANDed, may be any to mean no filtering; the 8 valid `RadarTarget` values are `any`, `enemy`, `ally`, `player`, `attacker`, `flying`, `boss`, `ground` (`spawn` is an `LLocate` mode for `ulocate`, not a `RadarTarget`).
- sort: distance, health, shield, armor, maxHealth.
- source: the radar source building — a `Ranged` building on the same team linked to the processor (such as a turret or radar block), or `@this` itself, which scans within the processor's link range (`micro-processor` 10 tiles, `logic-processor` 22 tiles, `hyper-processor` 42 tiles `[measured: v160.7 mlog_sim]`). To scan around the bound `@unit`, use `uradar` instead. Output is a single target reference, not an array.
- order: 1 = near to far (take the nearest), 0 = far to near. This is the argument people most often get backwards.

Combined filters are best used by exclusion: first work out what you do not want (no flying, no player), then write the filter — more reliable than enumerating what you do want.

## Numbers

| Quantity | Value | Source |
|---|---|---|
| Building-backed `radar` result refresh window | 30 ticks = 0.5 s | LExecutor.java:761-763 |
| Unit-centered `uradar` per-instruction cache reset | 40 ticks | LogicAI.java:51-55,125-126 |
| Logic-controlled unit timeout | 600 frames = 10 s | LogicAI.java:18,22 |
| `ucontrol` refreshes the logic-control timer | each execution | LExecutor.java:351-352 |
| radar argument count | 7 | mindustry-blueprint/PATTERNS.md:1250-1284 |
| Processor `@range` when used as `radar` source | micro 10 / logic 22 / hyper 42 tiles | [measured: v160.7 mlog_sim] |

## Source anchors

- LExecutor.java:761-763 — building-backed radar uses `timer.get(30f)`; the adjacent comment distinguishes the unit-specific timer.
- LExecutor.java:812-814 — all three target predicates must pass for a candidate.
- LogicAI.java:51-55,125-126 — the bound unit's radar set is cleared on a 40-tick timer, and each radar instruction is cached once per reset.
- LogicAI.java:18,22 and LExecutor.java:351-352 — logic control times out after 600 frames; `ucontrol` refreshes `controlTimer`. [src: LogicAI.java:18,22; LExecutor.java:351-352]

## Measurements and counter-examples

Standard targeting skeleton (paste directly, range checked by hand):

```mlog
# 需要：处理器已链接炮塔 tower1（或直接用链接的雷达建筑）
radar enemy any any distance tower1 1 target
jump 无目标 equal target null
sensor tx target x
sensor ty target y
sensor px tower1 x
sensor py tower1 y
op sub dx tx px
op sub dy ty py
op len d dx dy
jump 无目标 greaterThan d 40     # 40 格射程，按实际方块改
control shoot tower1 target 1
end
无目标:
control shoot tower1 0 0
end
```


**Counter-example (stale building-radar target):** a building-backed `radar` call can keep returning its cached target for up to 30 ticks after that unit has moved or died. Treat the result as a candidate, then check null/dead state and calculate the current distance before firing. [src: LExecutor.java:761-763]

**Counter-example (uradar does not refresh control):** repeatedly running `uradar` does not reset the bound unit's 600-frame logic-control timeout. After 600 frames without a `ucontrol` refresh, the unit returns to its normal controller. Include a deliberate `ucontrol` action in the loop if continued logic control is required. [src: LogicAI.java:18,22; LExecutor.java:351-352]

**Counter-example (Manhattan distance):** using `dx + dy` as a range check treats a square boundary as a circle and misclassifies diagonal targets. Use `op len d dx dy` for Euclidean distance.

## Common misconceptions

1. The text signature places `<source>` before `<order>`; swapping them passes the direction argument in the source slot and can make the query return null.
2. A processor can use `@this` as a `radar` source because it implements `Ranged`; its scan uses the processor's link range.
3. `order = 1` does not take the farthest target; for distance sorting it selects the nearest.
4. `target3` may be `any`, but all seven `radar` arguments are still required.
5. Building-backed `radar` and unit-centered `uradar` do not share one cache interval: their refresh windows are 30 and 40 ticks, respectively. [src: LExecutor.java:761-763; LogicAI.java:51-55,125-126]
6. `radar` returns one target, not an array of targets.
7. `uradar` alone does not keep a bound unit under logic control forever; the control timeout is separate from its radar cache.
8. `spawn` is not a `RadarTarget`; it is an `LLocate` mode used by `ulocate`.

## Related

- `MLOG.UNIT.001` (`06-mlog/M07-单位与逻辑控制.md`)
- `MLOG.IO.001` (`06-mlog/M04-读写与感知.md`)
