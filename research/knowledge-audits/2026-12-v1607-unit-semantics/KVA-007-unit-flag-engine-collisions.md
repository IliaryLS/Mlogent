# KVA-007 — Unit flag is a shared engine field, not always inert user metadata

## Proposition and source

Knowledge claim reviewed: knowledge/06-mlog/instructions.json:971–1014 says ucontrol flag stores an arbitrary numeric tag permanently on a unit and can be used for grouping.

Target: Mindustry v160.7 commit 17012d61d9e4c3cbd9820d87e81c24495486ac53 and matching official server runtime.

| Subclaim | Status | Evidence type |
|---|---|---|
| ucontrol flag writes a numeric unit field without integer conversion | VERIFIED for a negative fractional value | SOURCE + RUNTIME |
| The value survives ucontrol unbind while the unit remains alive | VERIFIED in the same lifecycle fixture | SOURCE + RUNTIME |
| Unit flag is universally free of engine meaning and safe for arbitrary tags | REFUTED | SOURCE |
| Flag persistence after processor destruction, save/load, transfer, or multiplayer sync | UNVERIFIED in this audit | No persistence/network experiment |

## Source call chain and engine consumers

- core/src/mindustry/entities/comp/UnitComp.java:55 declares flag as a double field, line 297 senses it directly, and line 384 permits writing it via setProp.
- core/src/mindustry/logic/LExecutor.java:396–397 assigns p1.num() directly for ucontrol flag, so this path does not integerize a finite fractional value.
- With team rules.rtsAi enabled, core/src/mindustry/ai/RtsAI.java:124–128 groups command-controlled units by whether flag is zero versus nonzero; nonzero also participates in the defense squad threshold at line 192.
- With team rules.prebuildAi enabled, core/src/mindustry/core/Logic.java:573–581 uses a unit flag equal to the core position to recognize the unit already spawned for that core.

Therefore the numeric slot exists, but its effects depend on active team/game rules and unit roles. In those modes, changing it can alter engine behavior.

## Runtime experiment

The unit-control-lifecycle probe set flag to -12.75, read back exactly -12.75, executed unbind, and read the same value afterward. The unit remained alive in the Mlogsim v160.7 runtime. This verifies assignment and retention through unbind only; it does not establish permanent save/network persistence or test RTS AI behavior.

## Correct reusable rule

Describe flag as one double-valued field on the unit. Finite negative and fractional values can be stored by the tested ucontrol path. Do not claim that arbitrary values are semantically inert: RTS AI and prebuild-AI code read the same field when their rules are enabled. If using it as application metadata, check the map/team rules and the unit's source/role first.

## Mlogent impact and follow-up

Narrow instructions.json wording that calls the flag permanent and arbitrary unless save/load/network evidence is added. Preserve the accurate single-field description, add the engine-consumer caveat, and add a regression for fractional assignment plus unbind retention. A later runtime suite should test save/load and the relevant AI modes before any persistence guarantee is promoted.

Scope: source and runtime are pinned to v160.7; no RTS-AI or prebuild-AI scenario ran.
