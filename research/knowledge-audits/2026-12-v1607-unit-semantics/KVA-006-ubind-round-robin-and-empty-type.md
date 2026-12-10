# KVA-006 — ubind uses a per-executor type cursor

## Proposition and source

Knowledge claims reviewed: knowledge/06-mlog/M07-单位与逻辑控制.md:40 describes ubind as binding an available unit of a type. knowledge/07-patterns/P07-unit-multicontrol.md:124–125 says the implementation has a per-processor round-robin cursor; this audit independently checks that claim.

Target: Mindustry v160.7 commit 17012d61d9e4c3cbd9820d87e81c24495486ac53 and matching official server runtime.

| Subclaim | Status | Evidence type |
|---|---|---|
| Repeated ubind of a present type advances through that type's team cache and wraps | VERIFIED for one executor with two flares | SOURCE + RUNTIME |
| Binding a type with no eligible unit clears the previous @unit reference | VERIFIED for the tested empty dagger cache | SOURCE + RUNTIME |
| UnitBindI writes no shared reservation/lease state | SOURCE_SUPPORTED; cross-processor contention not dynamically tested | SOURCE |
| Same-tick multi-processor ownership and movement outcomes | UNVERIFIED | No multi-processor contention experiment |

## Source call chain

core/src/mindustry/logic/LExecutor.java:183–200 keeps an integer binds array on each LExecutor, indexed by UnitType ID. For a logic-controllable UnitType it reads exec.team.data().unitCache(type), applies the cursor modulo the current sequence size, stores the selected object into exec.unit, and increments that cursor. If the sequence is absent or empty, it stores null. core/src/mindustry/game/Teams.java:214–234 rebuilds unitsByType by adding every unit from Groups.unit under its team and type; it does not filter out units because a logic processor controls them. The selection branch does not inspect which processor currently controls each candidate and does not write a shared allocation or reservation record.

This supports a per-executor ring and no reservation in the bind operation itself. It does not establish all downstream outcomes when multiple processors issue ucontrol in the same tick.

## Runtime experiment

Probe: probes/unit-ubind-rotation.mlog. Mlogsim ran the official v160.7 server LExecutor for 20 ticks with two spawned flares, a team core, and a micro-processor.

Observed result in results/unit-ubind-rotation-v160.7.json:

- First ubind returned Unit #211.
- Second ubind returned Unit #212; strictEqual against the first was 0.
- Third ubind returned Unit #211; strictEqual against the first was 1.
- ubind @dagger with no dagger present changed @unit to null; strictEqual(@unit, null) returned 1.

Unit IDs and the order of initial units are fixture-specific; the round-robin identity pattern is the tested result.

## Correct reusable rule

ubind by type advances a cursor local to that processor for that unit type; it is not a cross-processor lease or reservation. A missing type sets @unit to null rather than preserving the previously bound object. When designing a multi-processor worker pool, do not assume that ubind alone assigns disjoint units. @controller checks and control ownership must be audited separately.

## Mlogent impact and follow-up

Keep P07's per-processor cursor statement but qualify the word available in M07. Add a regression with two same-type units and another absent type. A separate two-processor integration should measure selection order, controller reassignment, and movement when both processors use the same team cache.

Scope: v160.7 only; enemy filtering, privileged world-processor binding, changed cache size while running, and actual two-processor contention remain unverified.
