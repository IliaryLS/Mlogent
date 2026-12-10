---
id: PATTERN.TARGET.001
title: Radar and targeting: filter/sort/order combinations and range checks
domain: pattern
status: active
ver: [v159.3_src, v160.7_rt]
conf: S
src:
  - "Mindustry-Source/core/src/mindustry/logic/LExecutor.java:761-763"
  - "Mindustry-Source/core/src/mindustry/ai/types/LogicAI.java:18"
  - "mindustry-blueprint/PATTERNS.md:1250-1323,936-960,2027-2043"
data: []
depends: [PATTERN.COMM.001]
tags: [radar, targeting, focus-fire, range, uradar, target]
tokens: 532
---

## One line

A single radar instruction already does "filter + sort + take the first", so correct targeting is "use filter to exclude impossible targets, use sort to set priority, use order to set direction" rather than pulling every unit into an array and sorting it yourself; the price is that radar results sit in a 30 tick cache window, so range must be checked again by hand.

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
| Radar result refresh window | 30 tick = 0.5 s | LExecutor.java:761-763 (comment: fixed 30 tick interval) |
| Logic-controlled unit timeout | 600 frames = 10 s | LogicAI.java:18 logicControlTimeout = 60f*10f |
| radar argument count | 7 | mindustry-blueprint/PATTERNS.md:1250-1284 |
| Processor `@range` when used as `radar` source | micro 10 / logic 22 / hyper 42 tiles | [measured: v160.7 mlog_sim] |

Note: around mindustry-blueprint/PATTERNS.md:1300 the text says the radar/uradar result cache is 40 tick, which disagrees with the 30 tick in source at LExecutor.java:761 — take the 30 tick from source (see "Common misconceptions").

## Source anchors

- LExecutor.java:761 comment `//timers update on a fixed 30 tick interval`; :763 `timer.get(30f)` — the refresh criterion for sensor/radar style results.
- LogicAI.java:18 `logicControlTimeout = 60f * 10f`; :22 `controlTimer = logicControlTimeout` — as long as control keeps being refreshed, the unit stays logic-controlled.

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

## Common misconceptions

1. "`radar` puts `<order>` before `<source>`." — the text syntax is `radar <t1> <t2> <t3> <sort> <source> <order> <output>`; swapping `<source>` and `<order>` reads the sort direction as an unbound building and always returns null.
2. "A processor cannot `radar` from `@this` without linking a turret or radar block." — processors implement `Ranged`, so `radar ... @this 1 out` scans around `@this` up to `@this @range` (10 / 22 / 42 tiles `[measured: v160.7 mlog_sim]`).
3. "The radar/uradar cache window is 40 tick, or `spawn` is a valid radar target." — the source timer is 30 tick (`LExecutor.java:761`), and `spawn` is a `ulocate` mode rather than a `RadarTarget` value.

## Related

- `MLOG.UNIT.001` (`06-mlog/M07-单位与逻辑控制.md`)
- `MLOG.IO.001` (`06-mlog/M04-读写与感知.md`)
