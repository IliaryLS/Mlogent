# Independent unit-semantics audit — Mindustry v160.7

Research-only follow-up to the original Mlogent independent audit. Related to #31, #37, #39, #41, #53 and Draft PR #54. No formal knowledge file or game/runtime code is changed.

## Results

| ID | Proposition | Status | Evidence |
|---|---|---|---|
| KVA-004 | Unit coordinate and movement-rate units | VERIFIED for tested coordinate use; SOURCE_SUPPORTED for unit/speed formulas; REFUTED that @speed is the instantaneous velocity magnitude | v160.7 source and Mlogsim real LExecutor + Unit.update |
| KVA-005 | @unit reference after unbind and unit death | REFUTED both automatic-clear claims; VERIFIED that a later command can retake a still-valid unit | v160.7 source and two real LExecutor probes |
| KVA-006 | Type ubind round-robin and empty cache | VERIFIED within one executor; cross-processor reservation is SOURCE_SUPPORTED absent, but collision outcome is unverified | v160.7 source and real LExecutor probe |
| KVA-007 | Unit flag numeric semantics and engine consumers | VERIFIED raw negative fractional assignment/retention through unbind; CONDITIONAL engine meaning under RTS/prebuild AI rules | v160.7 source and shared lifecycle probe |

Detailed records: KVA-004-unit-coordinate-and-velocity-units.md, KVA-005-unit-binding-and-control-lifecycle.md, KVA-006-ubind-round-robin-and-empty-type.md, and KVA-007-unit-flag-engine-collisions.md.

## Fixed provenance

| Input | Identity |
|---|---|
| Mlogent research base | research/experimental-kb at 28e85027b639d4ec5f689521d6389bce012ebbe3 |
| Mlogent knowledge note | knowledge/VERSION.md reports v160.7_rt runtime and v159.3_src semantic source |
| Mindustry source | v160.7, commit 17012d61d9e4c3cbd9820d87e81c24495486ac53 |
| Official server jar | /tmp/mlogent-audit-v1607/server-release.jar; SHA-256 f7b899a4038b95b14a824d5f8993984f79d73baa3254c385b6538327f9c0befd |
| Mlogsim code | Mlogent research base commit 28e85027b639d4ec5f689521d6389bce012ebbe3 |
| Java runtime | OpenJDK 21.0.13, explicit path /usr/bin/java |

No v159.3 runtime comparison was made for these unit propositions.

## Reproduction artifacts

- probes/unit-coordinate-units.mlog and results/unit-coordinate-units-v160.7.json
- probes/unit-control-lifecycle.mlog and results/unit-control-lifecycle-v160.7.json
- probes/unit-ubind-rotation.mlog and results/unit-ubind-rotation-v160.7.json
- probes/unit-death-retained-reference.mlog, probes/run-unit-death-probe.py, and results/unit-death-retained-reference-v160.7.json
- results/unit-coordinate-trace.csv contains a separate, same-argument 370-tick trace run; it is a repeat, not the exact run serialized in the JSON result

For the three ordinary probes, run from the repository root:

~~~sh
python tools/mlogsim.py research/knowledge-audits/2026-12-v1607-unit-semantics/probes/unit-control-lifecycle.mlog --java /usr/bin/java --jar /tmp/mlogent-audit-v1607/server-release.jar --units flare:1 --unit-pos 6,4 --core-items copper:400 --ticks 30 --json
python tools/mlogsim.py research/knowledge-audits/2026-12-v1607-unit-semantics/probes/unit-ubind-rotation.mlog --java /usr/bin/java --jar /tmp/mlogent-audit-v1607/server-release.jar --units flare:2 --unit-pos 6,4 --core-items copper:400 --ticks 20 --json
python tools/mlogsim.py research/knowledge-audits/2026-12-v1607-unit-semantics/probes/unit-coordinate-units.mlog --java /usr/bin/java --jar /tmp/mlogent-audit-v1607/server-release.jar --units flare:1 --unit-pos 6,4 --core-items copper:400 --ticks 370 --json
python research/knowledge-audits/2026-12-v1607-unit-semantics/probes/run-unit-death-probe.py --java /usr/bin/java --jar /tmp/mlogent-audit-v1607/server-release.jar
~~~

The combined research-only runtime gate reruns these unit probes together with the KVA-001/002 probes and checks their expected outcomes:

~~~sh
python research/knowledge-audits/2026-12-v1607-render-marker-sync/probes/verify-runtime.py --java /usr/bin/java --jar /tmp/mlogent-audit-v1607/server-release.jar
~~~

The blank world requires a core to give the spawned team units a nonzero unit cap. The harness sets logicUnitControl=true and uses update=all, which advances real Unit.update and LogicAI behavior. The death probe additionally uses Mlogsim's documented setup hook to bind and kill the real unit before the Mlog instructions. These are fixed local runtime fixtures, not a graphical client, multiplayer session, or full campaign map.

## Artifact hashes

| Artifact | SHA-256 |
|---|---|
| probes/unit-coordinate-units.mlog | 388f23121289b188193086666ecb01043c44c2ba9dd58dddb43f9d8d4e3d7e76 |
| probes/unit-control-lifecycle.mlog | e0d56184af6ceb4283c40b0aa9e0dd522837c645d2d233161646b1e001d24479 |
| probes/unit-ubind-rotation.mlog | 0c78a2271e585c8da3e786ddc47e10ed5340455c00eb86fa9b63560e7885d91f |
| probes/unit-death-retained-reference.mlog | 7628017d69f48564f988e34c785c11afa154fe123d030cb334c84ea3e6ef3df2 |
| probes/run-unit-death-probe.py | d19269ba75528901802c0428485464ad8f182747a615af7e945f6be336cd5372 |
| results/unit-coordinate-units-v160.7.json | 2c420178578cb7ead9d6459ad5608daa61457faeb915cfb0cba83b2577505bd9 |
| results/unit-control-lifecycle-v160.7.json | ad5fc01d5c60d67966fb437f9545d61769edea3ed4d4d1ff8632fcfaee827ff1 |
| results/unit-ubind-rotation-v160.7.json | b58a8c065f040bbbdaad5e3164a5f2daa2f04a748744ce619a08ce021b542cd1 |
| results/unit-death-retained-reference-v160.7.json | 9b4fd6f591010ebe9de0cbf33966dbcb0a7d0ea0ab24a6dbed7266bc4b84beae |
| results/unit-coordinate-trace.csv | 88b0c45761ea6d55f4c75ae28f4439c650d40fd83fb0a2ff331aae7260faddf5 |

## Boundary and evidence limits

- SOURCE and RUNTIME are kept separate; Mlogsim runs the official v160.7 LExecutor, but the headless fixture is not a full player-hosted game.
- No RTS AI, prebuild AI, persistence after processor removal, save/load, or multiplayer flag synchronization test ran.
- No two-processor simultaneous binding/ownership experiment ran.
- Unit controls and conversions were not compared against a graphical client's visual result.
- No conclusion here changes formal knowledge. Corrective wording should enter as a later promotion proposal under Issue #31.
