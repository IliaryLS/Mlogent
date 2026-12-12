# Persistent World Backend Refactor

Updated: 2026-11-19. Scope: `world_server.py`, client/MCP contracts, and generated skill packages. Routing, runtime, and startup assembly consolidation is complete; the user accepted one-slot display and multi-slot projection, while door interactions remain pending acceptance. Git commit messages are authoritative.

## Current modules

| Module | Responsibility |
| --- | --- |
| `world_protocol.py` | JSON-line TCP service, TSV parsing, unit tables; dispatcher injected explicitly |
| `world_runtime.py` | Path and named-service configuration; TCP, background threads, JVM exit, and handshake cleanup |
| `world_cli.py` | CLI argument parsing, startup assembly, handshake publication, and shutdown coordination |
| `world_process.py` | JVM, stdout buffering, process exit, Windows job, and pipe/log cleanup |
| `world_channel.py` | Serialized console, JS file results, text input/output, and startup wait |
| `world_events.py` | Chat, push, building-change event reads, and installation scripts |
| `world_queries.py` | State, map, player, unit, building, and processor-logic queries |
| `world_edits.py` | Place, clear, spawn/clean units, clear buildings, and logic writes |
| `world_maps.py` | Map changes that do not kick players by default, hard reset, and load-result detection |
| `world_schematics.py` | Schematic placement, export, and listing; directory and audit are passed explicitly |
| `world_scenes.py` | Feed reads, scene loading, world-size cache, and layout calculation |
| `world_projection.py` | Projection director loop; invokes world actions through explicit services |
| `world_projection_actions.py` | Projection start/stop and per-world/slot state |
| `world_display.py` | Log board, render deduplication, and boundary markers |
| `world_mirrors.py` | Unit mirrors, feed listeners, generation checks, and stop-time cleanup |
| `world_doors.py` | Door registration/persistence/reload, interaction dispatch, and clearing |

`World` inherits process-management capabilities and composes the control channel; game startup steps are retained. `world_server` continues to export the existing function and script names, and client commands and the MCP schema are unchanged. Business modules do not import the startup module in reverse.

## Fixes and behavior boundaries

- Startup failures, including `SystemExit`, use unified cleanup. Shutdown is idempotent, waits for process exit, force-terminates when necessary, and reclaims the Windows job, pipes, and logs. Cleanup failures are recorded in `cleanup_errors` without masking the original startup exception.
- A stdout-pump exception sets EOF and notifies waiters.
- If a JS result remains unreadable, time out at the configured budget and include recent stdout; do not return an empty success. Polling uses a monotonic clock.
- Initialize anchor coordinates even when no scene file exists and only projection-unit shadows are present; this fixes uninitialized `ax/ay`.
- The log board uses the data directory belonging to the World object. Query, edit, schematic, and door directories and audit settings are passed explicitly.
- Default reset still uses nextmap/gameover; only hard reset uses stop/host. Unit mirrors retain generation checks both before and after installation, plus two cleanup passes on stop.

## Verification record

- Existing feed, text-channel, MCP-schema, and protocol tests passed.
- Added 87 contract tests that do not require a JVM or real TCP. They cover module independence, lifecycle, concurrency isolation, error returns, file channels, queries/edits/maps/schematics, layout, projection startup and slot state, display, mirrors, and door persistence.
- `python gate.py --only world`: 17/17 gates passed.
- Each generated skill package passed the 50-case tool regression, the sidecar contract, and the new World contract.
- Key query/edit/schematic results, audit parameters, and scripts were compared with the pre-commit versions; feed/layout and mirror-function logic remain unchanged.
- A real v160.7 JVM in the isolated temporary directory `out/_world_tests` verified startup without a map, the console, concurrent JS, Chinese/quote/backslash file payloads, JS errors and recovery, normal shutdown, and resource cleanup.
- Full-repository `python gate.py --full`: 52 of 60 passed, 7 skipped, 1 warning, and no failures (188.4 seconds). Skips were quickcheck/rhinoparity/ui/package/gtb/gtbprobe, which require separate projects, plus differential, which requires an active world. The warning was that the local knowledge index is older than the source.
- After extracting the independent toolchain ZIP, the exported source inventory and all World gates passed. The source inventory contains 294 files, and the diff-format check passed.

The local Java installation is not suitable for writing configuration under the system temporary directory, so the real-JVM verification used a project-local temporary directory. Tests did not switch the existing world map or modify its directory or handshake files. The user confirmed one-slot display and multi-slot projection; door interactions remain pending acceptance.

## Consolidation in this change

- `scene/scene_probe` execution moved into the scene module, `tap` into the door module, and generic commands into the control channel. `OperationRouter` validates duplicate registrations and dispatches uniformly while preserving existing operations and error returns.
- `WorldPaths` centralizes directories. `World` receives instance paths and permission policy before startup; queries, edits, schematics, doors, mirrors, and audits use instance configuration. Old globals remain as compatibility defaults.
- Projection actions, the director, control, and the startup factory use named frozen dataclass services, removing `globals()`/`SimpleNamespace` bindings.
- CLI arguments and the startup body moved to `world_cli`; `world_server.main` assembles dependencies and calls the startup entry point.
- `WorldRuntime` closes TCP/JVM, stops background threads and waits for them with a timeout, and cleans the handshake; forced `os._exit` was removed. This fixes ineffective `--no-projection` and `no_push_admin` being assigned after the startup script ran.
- The new interfaces were verified with an isolated real JVM for explicit paths, TCP ping/JS/shutdown, audit location, normal return, and resource cleanup.

## Remaining work

The user confirmed the first projection display and multi-slot projection in the actual game client; door interactions remain pending acceptance. Compatibility entry points and default globals remain; confirm callers and a deprecation policy before removing them. Rebuild the local knowledge index as needed. This round does not split files one operation at a time.

## Online acceptance and hot-swap fix (2026-11-19)

The user confirmed one-slot display and two-slot projection. The two slots used independent transport and mining feeds, centered at `(32,32)` and `(96,32)`.

Acceptance testing found that re-arming kept the old feed for slots that already existed. The implementation now waits for the old director thread to exit, stops all old slots (including their buildings and listeners), then starts the new scene/feed. If the old thread does not exit within 3 seconds, it returns an error and allows a retry; it does not start a second director. The response feed now prefers the new feed list. Three contract tests cover swap order, old-slot cleanup, exit timeout, and polling during stop. An isolated real JVM verified swapping feeds/scenes for two slots, shrinking to one slot, old director exit, and normal resource cleanup; all 17 World gates passed.

The running acceptance service loaded the pre-fix code; the new code takes effect after restart.
