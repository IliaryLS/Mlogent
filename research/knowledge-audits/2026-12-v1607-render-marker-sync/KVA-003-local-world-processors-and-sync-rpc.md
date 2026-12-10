# KVA-003 — World-processor execution and `sync` RPC

## Proposition and source

Original claims under review:

- `knowledge/06-mlog/instructions.json:4559` says world processors run on the server and have no client-sync issue. This blanket sentence occurs 24 times in that file.
- `instructions.json:4631,4641–4643` says world processors run on the server, variables exist only there by default, and `sync` ensures clients have the same value.
- Issue #53 separates local cross-processor agreement, cross-client business state, rendered output, and network freshness. It also says MDTlink entity-motion evidence is not display-sync evidence.

Target: Mindustry v160.7 commit `17012d61d9e4c3cbd9820d87e81c24495486ac53`.

| Subclaim | Status | Evidence |
|---|---|---|
| World processors execute only on the server | **REFUTED** by the v160.7 source call path | SOURCE |
| `sync` submits one nonconstant variable server-to-all-clients via an unreliable RPC | **SOURCE_SUPPORTED** | SOURCE |
| This guarantees business-state agreement, freshness, recovery, or visual parity | **UNVERIFIED** | No network/client result |
| Real multiplayer behavior | **BLOCKED** | No graphical client or multi-client run |

## Source call chain: local client processor execution

`ClientLauncher.java:177` installs `new Logic()` in the client app. During a running unpaused game, `Logic.update()` reaches `updateEntities()` (`core/src/mindustry/core/Logic.java:519–525,608`). `updateEntities()` calls `Groups.build.update()` without a `net.client()` exclusion (`:464–495`). `BuildingComp.update()` calls `updateTile()` for enabled buildings (`entities/comp/BuildingComp.java:2267–2281`). `LogicBlock.LogicBuild.updateTile()` calls `executor.runOnce()` when enabled/initialized and world processors are not disabled by the rules (`world/blocks/logic/LogicBlock.java:554–571`).

Thus client-local world-processor execution is SOURCE_SUPPORTED when a client has loaded an active unpaused game and the building/rules permit it. This does not prove every privileged side effect is accepted identically on server and client, nor that clients remain in sync.

## Source call chain: `sync`

1. `SyncStatement.privileged()` is true (`LStatements.java:1967–1989`).
2. `SyncI` checks a nonconstant variable, `exec.build != null`, and `Time.timeSinceMillis(syncTime) > 1000/20`; then it updates that variable timestamp and passes one variable ID and its object-or-number value to `Call.syncVariable` (`LExecutor.java:2062–2080`). This per-variable threshold is not a delivery-time guarantee.
3. `syncVariable` is `@Remote(unreliable=true)` (`LExecutor.java:2046–2060`). `@Remote` defaults to server-originated calls and all-client variants (`annotations/Annotations.java:232–249`).
4. `CallGenerator.writeCallMethod` creates the server send path and uses `Vars.net.send(packet, !unreliable)` for the all-client variant (`annotations/remote/CallGenerator.java:291–345`); with `unreliable=true`, it sends with reliability `false`. The client handler invokes `LExecutor.syncVariable`, which resolves the corresponding `LogicBuild.executor.optionalVar(id)` and overwrites the nonconstant number/object variable.

This payload is one variable ID plus one value. The path has no multi-variable transaction, application ACK, sequence/version check, or full-processor snapshot. The unreliable annotation means packet loss/duplication are possible. A client processor may also continue executing its local copy; assignment order relative to its next local instruction requires runtime validation. The supported object types are not fully enumerated here.

## Unit-control boundary in multiplayer

The client-side processor call path does not establish client-side unit movement. UnitComp.update calls controller.updateUnit only under !net.client() (Mindustry v160.7 core/src/mindustry/entities/comp/UnitComp.java:858–860). Thus the source supports local processor execution on clients, but the unit controller's movement/aim AI update in this component is server-gated. A client-side ucontrol instruction can execute in its local processor context; this audit did not trace a complete client command back to authoritative server state or prove remote delivery.

Status: SOURCE_SUPPORTED for the server gate; BLOCKED for client-to-server control, movement freshness, and cross-client unit agreement. This is a unit-specific refinement of the processor-side finding, not a multiplayer experiment.

## MDTlink cross-check and non-equivalence

At MDTlink commit `c1ff0f52fdead465636e216260b56bd9c6fdd4d9`:

- `docs/MOTION_SYNC_AUDIT.md:7–13,34–46` describes stock unit entity snapshots and a custom KEYFRAME/DELTA path reusing `NetClient.readSyncEntity` and native movement interpolation.
- `docs/ARCHITECTURE.md:13–21` reports movement scheduling outcomes and limits.
- `docs/PROTOCOL_RELIABILITY.md:44–47` says its deterministic custom-frame injector does not model IP loss, transport congestion or OS queues.

These documents inform evidence boundaries; they do not test Mlog `sync`, processor-variable races, LogicDisplay queues, marker text or rendered pixels. Their entity-motion measurements are not reused here as display-sync proof.

## Corrected reusable rule

World processors have local copies that execute in the client application's building-update path when game/rules/building state allows. `sync <variable>` is a server-to-all-clients update of one nonconstant processor variable, throttled by a per-variable `>50 ms` check and transported by an unreliable remote call. Treat it as a lossy variable refresh, not a reliable event, atomic snapshot, cross-processor commit, guarantee of authoritative business-state agreement, or framebuffer recovery protocol. Client execution/receipt order, freshness and final values require separate evidence.

## Experiment status, Mlogent impact, acceptance

No network test ran. The cloud shell had no `DISPLAY` and no Xvfb; this chat did not expose desktop-control tools. A headless single-process Mlogsim run cannot establish client delivery, UDP loss/reordering, late join/reconnect, or visual parity. No `NETWORK` or `VISUAL` evidence is claimed.

This selected pass did not separately trace ordinary non-privileged processor permissions, all Mlog read/write objects, built-in entity/game-state snapshots, or the content of `/sync` world-data retransmission. Those remain unverified rather than inferred from the variable RPC or MDTlink motion records.

Do not modify formal `knowledge/` in this PR. A later promotion should audit the 24 repeated server-only notes by instruction rather than blindly replacing every effect description, correct the shared execution-location claim, and narrow `sync` wording from “ensures consistency” to its RPC semantics and limitations.

Follow-up acceptance: run stock v160.7 Host + at least two unmodified clients on a fixed world; record each processor's variable/memory state, received values and sample ages, display state, screenshots, late join/reconnect, and `/sync`. Report local cross-processor agreement, cross-client business-state agreement, rendered-image agreement, and freshness separately. MDTlink protocol changes remain out of scope.
