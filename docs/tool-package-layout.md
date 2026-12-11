# Internal tools package layout

This split keeps internal Python packages in the same repository and release version; existing CLI files and MCP tool names remain unchanged.
No Python distribution installation is needed, and the standalone skill bundle can still run `python tools/mlog.py` directly.

## Current boundaries

- `tools/mlogent/paths.py`: calculates the tool and workspace directories from the actual installation location, without depending on the current working directory.
- `tools/mlogent/logic/source.py`: shared source conversion for editable form, delivery form, decompiler input, and code review.
- `tools/mlogent/logic/labels.py`: label syntax, shared line scanning, label resolution, and jump round-trip validation; independent of signatures and the CLI.
- `tools/mlogent/logic/payload.py`: signature-payload encoding and validation, plus the shared SignError type.
- `tools/mlogent/logic/slots.py`: selects safe slots from the end backward; does not modify input or move instructions.
- `tools/mlogent/logic/signature.py`: signature recognition, body normalization, hashing, attachment, and verification.
- `tools/mlogent/mcp/analysis.py`: adapts static checks, IR, and variable analysis to MCP results.
- `tools/mlogent/mcp/blueprints.py`: blueprint generation, extraction, injection, preview, and persistent revision rollback.
- `tools/mlogent/mcp/compilation.py`: Mindcode compilation, optional source maps, compiler artifacts, and mlog verification flow.
- `tools/mlogent/mcp/simulation.py`: simulation-parameter validation, projection-path validation, worker calls and timeout cleanup, simulation results, and image responses.
- `tools/mlogent/mcp/tracing.py`: trace parsing, label filtering, pagination, and first-difference location.
- `tools/mlogent/mcp/tasks.py`: task inspection, listing, resumption, notes, and cleanup.
- `tools/mlogent/mcp/queries.py`: knowledge retrieval and simulator-capability queries.
- `tools/mlogent/mcp/experiments.py`: scenario runs, differential checks, observation comparisons, and exploration adapters.
- `tools/mlogent/simulation/process.py`: simulator JVM startup, console queue, command waiting, process cleanup, and orphan-process cleanup.
- `tools/mlogent/simulation/scripts.py`: JS templates and constructors for worlds, scenarios, units, power grids, and projections.
- `tools/mlogent/simulation/results.py`: processor results, unit trajectories, landing-pad state parsing, and trajectory-assertion output.
- `tools/mlogent/scenario/schema.py`: scenario v1/v2 reading, normalization, field validation, and modifier context.
- `tools/mlogent/scenario/scoring.py`: sample aggregation, value comparison, v1/v2/world-side-effect assertions, diagnostics, and report text.
- `tools/mlog_mcp.py`: protocol routing, program reading, artifact caching, and process lifecycle; the original tool functions remain as delegating entry points.

The analysis module receives the program reader and artifact store as parameters. It does not import the MCP entry point in reverse or hold server-side caches.
The blueprints module receives a `BlueprintContext` with tool and workspace directories, path validation, artifact storage, size limits, and author-cache read/write functions. A context is created for each call and reuses the cache held by the entry point, avoiding a second copy of the state.
The revision directory environment variable and JSON format are unchanged, so revisions remain readable and reversible across processes.
The compilation module receives the artifact store and program reader. The compiler, evaluation, and taskstate continue to use their existing implementations; the distinction between compilation failures and static-check failures, and the stage-aggregation rules for batch validation, are preserved.
The simulation module receives a `SimulationContext` for paths, input limits, JS timeouts, trace-variable validation, the worker, and artifact storage. The process executor separately receives the workspace, total timeout, and output-size limit; the entry point reads the current limits on each call. HTTP concurrency control was not moved.
Importing the modules does not start a JVM. `mlog_sim` continues to return the same text, cache references, and MCP image content.
The tracing module uses a read-only callback to read the same artifact cache as `mlog_fetch`; the entry point still owns the lock.
The tasks module continues to call the taskstate facade and preserves `task_id`, record fields, and stage invalidation when source changes. Before migration, `MLOG_TASK_DIR` continues to use JSON; after an explicit snapshot import, Workflow DB stores revisions and events. MCP and evaluation callers do not need to switch interfaces.
Queries and experiments load their original implementations lazily and add no independent cache or persistence directory.
The unused legacy in-process simulation cache and `_run_code` have been removed; simulation now uses only the restricted worker flow.
The checking algorithm remains in its original module for now. It can be migrated independently later, avoiding a one-time move of every file.

## Source conversion

`aigenerated.sign_delivery/restore_text`, `mlog_labelize.labelize_source`, and `mlog.render_extracted_logic` keep their original entry points and delegate to `logic/source.py`.
MCP injection review source uses the same module. Signature encoding, hashing, and safe-slot selection have moved into internal modules; `aigenerated.py` keeps the legacy symbol exports, file operations, and CLI. The internal conversion modules do not import it in reverse.
Low-level label rewriting has moved to `logic/labels.py`; `aigenerated` and `mlog_labelize` keep their legacy exports and error types.
Source conversion calls the internal label engine directly. Labelization prebuilds an instruction-to-source-line index to avoid rescanning for every target.

- Editable form restores labels and comments and keeps one signature comment at the end of the file.
- Delivery form resolves labels, preserves author and payload, and attaches the signature to an existing safe slot; if no slot exists, signing is refused.
- Decompilation removes only signature operands or signature comments. It preserves existing jumps and user strings that merely contain a signature-like prefix.
- Comment restoration locates comments by instruction number. Labels and aliases do not occupy instruction positions; trailing comments remain after end.

`tests/source/run_source_tests.py` covers round trips, comment anchors, decompiled control flow, and CLI error handling. It also covers independent label-engine imports, aliases, out-of-range and unknown jumps, and multiple-target round trips, and is included in the gate and isolated-skill verification.
Signature tests cover independent imports of internal modules, safe-slot scans that do not mutate input, matching hashes for jumps without comparison values, Unicode-payload round trips, and duplicate-label rejection. The payload format, hash algorithm, and signing-refusal rules are unchanged.

## Simulation process

`mlogsim.Server` inherits the internal `SimulatorProcess` and preserves its original constructor arguments and proc/workdir/lines/all, send/wait_for/js/close interfaces. World initialization, the JS console protocol, execution orchestration, and the CLI remain in `mlogsim.py` for now.
The process layer receives only the workspace path and startup options; it does not import the simulator or CLI in reverse.

Windows job binding, the live-instance list, and atexit cleanup each have a single implementation; legacy helpers remain as aliases.
The world backend imports the shared Windows binding function directly instead of loading all of mlogsim just for that function.
Orphan-process cleanup keeps the same filters and dry-run behavior.

If startup fails partway through, the process layer reclaims any child process already created. If writing the close command fails, it also kills and waits for the process; repeated close calls do not release resources twice. `tests/simulation/run_process_tests.py` uses its own fake process to cover lifecycle and timeouts without starting a JVM or touching real orphan processes, and is included in the gate and isolated-skill verification.
Pure JS construction and result parsing have been separated and can be imported without loading the process layer. mlogsim continues to export the legacy template constants, constructors, and parsers; helpers that read runtime state, such as scenario anchors and paths, remain in the execution-orchestration layer.
`tests/simulation/run_data_tests.py` covers per-processor record isolation, types, trajectories, landing pads, and the native power-grid update order.

## Scenario workflow

`scenario.load/validate/warnings` keep their entry points and error types; the schema layer does not load the scenario executor or a JVM.
The workspace root and v1 shadow directory are passed explicitly when reading, preserving the code-path lookup order of scenario directory first, then workspace fallback.
The legacy entry point reads the current ROOT/SHADOW_DIR on every call, so callers can still redirect it to temporary files.
Assertions and reports have moved to scoring.py, which consumes existing execution records without reading files or loading an execution backend.
The old aggregate/compare and assertion helpers remain exported; the sim/world backends remain in scenario.py.
`tests/scenario/run_schema_tests.py` covers independent imports, path precedence, v1 list sources, and validation-error aggregation.
`tests/scenario/run_scoring_tests.py` covers observation precedence, legacy checks, world side effects, missing values, and reports.
Diagnostics prioritize observations and samples explicitly selected by an assertion, so another observation of the same variable is not mistaken for the evidence used in the decision.

## Build and validation

`build_skills.py` preserves the existing top-level payload and recursively copies Python and JSON files under `tools/mlogent/`, including `__init__.py`. It does not recursively collect all of tools, which prevents development directories such as dev and corpus from entering the skill payload.
The skill manifest uses paths relative to tools and covers nested modules; the repository manifest also covers the internal package.
The release's toolchain and MCP file filters already include tools subdirectories, and the skill builder generates the skills package.

The build reads only files in the Git index, so add new modules with `git add` before running `python tools/build_skills.py --verify-only`.
That verification runs the original regression suite in an isolated skill directory and runs `tests/service/run_package_tests.py`.
The `gate.py` packages step covers package imports, path calculation, public MCP analysis tools, blueprint rollback, compiler diagnostics, artifact rereads, simulation image responses, worker output limits, trace-cache queries, task lifecycle, and observation-difference rereads.

## Boundaries for later cleanup

1. The main MCP domain adapters have been extracted. The remaining schema, protocol routing, shared state, and entry-point wrappers stay in the original file for now.
2. Source conversion entry points have been consolidated. The remaining low-level logic and blueprint implementations can move when maintenance needs justify it.
3. Simulation processes, JS construction, and result parsing have been extracted; scenario schema and scoring reports are independent. Sim/world execution orchestration remains in the original entry point. Extract more only when new capabilities require it; do not move code solely to shorten a file.

Do not publish a separate version for each directory, and do not change tool schemas or return formats at the same time.
