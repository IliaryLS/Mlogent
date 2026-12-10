# KVA-005 — @unit is a retained object reference, not a live-control lease

## Proposition and source

Knowledge claims reviewed:

- knowledge/06-mlog/M07-单位与逻辑控制.md:41 says a unit death clears @unit.
- knowledge/06-mlog/M07-单位与逻辑控制.md:43, 74 says ucontrol unbind leaves @unit null and requires another ubind.
- knowledge/08-evidence/CHEAT.md:48 repeats that unit death makes @unit null.
- knowledge/06-mlog/instructions.json:1394–1397 makes the opposite claim: unbind releases control while keeping @unit.

Target: Mindustry v160.7 commit 17012d61d9e4c3cbd9820d87e81c24495486ac53 and matching official server runtime.

| Subclaim | Status | Evidence type |
|---|---|---|
| ucontrol unbind clears the executor's @unit reference | REFUTED | SOURCE + RUNTIME |
| Removing a bound unit automatically rewrites @unit to null | REFUTED | SOURCE + RUNTIME |
| ucontrol on an invalid retained unit reference still controls it | REFUTED | SOURCE + RUNTIME |
| A later ucontrol can reacquire logic control after unbind when the unit remains valid | VERIFIED in the fixture | SOURCE + RUNTIME |

## Source call chain

- core/src/mindustry/logic/LExecutor.java:180–207 writes the bound unit into exec.unit via setconst.
- core/src/mindustry/logic/LVar.java:38–40 returns the stored objval directly and does not check whether a referenced entity is still valid.
- core/src/mindustry/logic/LExecutor.java:347–377 resets the unit's controller in the unbind branch but never assigns to exec.unit.
- core/src/mindustry/logic/LExecutor.java:322–340 requires unit.isValid() for ordinary controls; invalid objects are rejected and the command does not run.
- core/src/mindustry/entities/comp/UnitComp.java:280, 320–323 reports @dead as 1 when dead or no longer added; its @controller sensor returns null for an invalid unit.

## Runtime experiments

1. unit-control-lifecycle.mlog bound one flare, saved the object reference, tried set @unit null, wrote flag -12.75, unbound, sensed the unit, and issued another move command. Result in results/unit-control-lifecycle-v160.7.json:
   - set @unit null was ignored; strictEqual(@unit, saved) returned 1.
   - after unbind, type remained flare, flag remained -12.75, @controlled returned 0, and strictEqual(@unit, saved) returned 1.
   - the following ucontrol move reacquired logic control: @controlled became 1 and @controller referred to the micro-processor.

2. unit-death-retained-reference.mlog was run by run-unit-death-probe.py. The harness bound a real spawned flare object into the actual LExecutor slot, killed that engine unit before its first Mlog instruction, then let the real Mlog sensor/control instructions run. Result in results/unit-death-retained-reference-v160.7.json:
   - @type still read flare, @dead read 1, and strictEqual(@unit, null) returned 0.
   - ucontrol flag on the invalid object was a no-op; the unit flag stayed 0.

The death case uses a deliberate Mlogsim setup hook to create a dead-reference boundary. It does not claim a normal Mlog instruction killed the unit or prove a multiplayer death race.

## Correct reusable rule

Treat @unit as a stored reference. ucontrol unbind resets the unit controller but retains that reference. If the unit later dies or is removed, the stored reference can remain non-null while the object is invalid. Test @dead or @controller validity as needed; do not use only @unit == null as a liveness test. ucontrol checks validity before changing a unit.

A valid unbound unit may be reclaimed by a later ucontrol instruction using the retained @unit reference. Whether another processor/player takes control between instructions depends on the actual controller state and was not stress-tested here.

## Mlogent impact and follow-up

Correct M07's lifecycle table and common-misconception text in a later promotion proposal; reconcile it with the already-correct structured unbind notes. Search CHEAT.md and P07 liveness prose for the same dead-reference claim. Add regression cases for unbind-retains-reference, dead-reference-nonnull, @dead=1, and invalid ucontrol no-op.

Scope: v160.7 only. Save/load persistence, client death timing, ownership races, and how long dead entities remain reachable through every game subsystem remain unverified.
