# Repository Structure and Data Flow

This document describes the main components, common data flows, and maintenance boundaries of the AtomicStates workspace. It is a navigation guide; use each directory's README and `--help` output for command options and complete behavior.

## Repository at a glance

```text
用户的 mlog / 蓝图 / 存档
          │
          ├── tools/mlog.py ── 解析、检查、IR/值域分析、蓝图读写
          ├── tools/mlogsim.py ── 调用 Mindustry 真执行器进行运行期验证
          ├── tools/logicd.py ── 为游戏内 MlogAuxiliary 提供本地 sidecar
          └── tools/kb.py ── 从文档与源码构建本地检索索引

规则与事实 ── rules/*.json、tools/*semantics*.json、data/game/
          │
          ├── tests/ ── 固定样例、规则覆盖、运行期与模组契约校验
          └── gate.py ── 汇总门禁

相关产品/项目：MlogAuxiliary、GriefToBan、MBO、ratio-calc、技能与 Agent 配置
本地资料与生成物：knowledge/、docs/、Logic/、out/、saves/（dist/ 是发布导出，按需由脚本重建）
```

## Main toolchain

| Path | Responsibility | Main inputs/outputs |
|---|---|---|
| `tools/mlog.py` | Unified command entry point for parsing, static checks, analysis, blueprint generation, and queries | `.mlog`, `.msch`, saves; reports or blueprints |
| `tools/mlogcheck.py` | Static checks for an individual processor's logic | Instruction lists and rule/semantics data; findings |
| `tools/mlogir.py`, `mlogval.py`, `mlogcross.py` | Control-flow, value-range, and cross-processor analysis | Parsed program/blueprint data; analysis results |
| `tools/msch.py`, `mschgen.py`, `mlogpack.py` | Read, write, generate, and package blueprints and logic configuration | `.msch` and logic text; blueprints or configuration data |
| `tools/mlogsim.py` | Runs logic with the Mindustry server JAR | Logic or a scenario; traces, assertion results, or saves |
| `tools/logic_templates.py` | Deterministic templates and offline intent matching, without HTTP, a job queue, or a model service | Intent, parameters, and link names; template selection or code lines |
| `tools/logic_links.py` | Link naming and replacement, relative coordinates in configuration payloads, and region candidate analysis | Link tables or region snapshots; link objects and candidate lists |
| `tools/logic_models.py` | Model-address normalization, public configuration views, and model-list queries and probes | Explicit configuration or requests; redacted configuration and diagnostics |
| `tools/logic_service.py` | Independent business layer for analysis, template composition, intent planning, signing, and payload encoding | Code or business requests; findings and configuration payloads |
| `tools/logic_http.py` | HTTP routing, request decoding, response encoding, and status codes; binds an application through `make_handler(application)` | HTTP requests; JSON responses |
| `tools/logic_runtime.py` | Application object that owns model configuration, queues, chat state, storage, and service lifecycle | Startup configuration and calls; application state |
| `tools/logic_cli.py` | CLI arguments and startup wiring; query commands do not create task or chat storage | Command-line arguments; query results or application startup |
| `tools/logicd.py` | Thin startup entry point and compatibility exports for older callers | CLI or existing import calls |
| `tools/kb.py` | Builds and queries the local document/code index | Repository sources; index written to `out/_kb/` |
| `gate.py` | Runs lightweight and full validation steps | Test scripts; summarized PASS/WARN/SKIP/FAIL results |

`tools/` contains core modules, data tables, maintenance scripts, and corpus tooling. Do not assume a file is a runtime dependency just because it lives there; check the imports from the relevant entry point and `tools/README.md`.

## Rules, semantics data, and tests

- `rules/*.json` stores rule declarations, severity, evidence, and matching conditions. `tools/rule_ids.py` associates analyzer findings with stable rule IDs.
- Data files such as `tools/instr_semantics.json` record instruction signatures and argument semantics. Checkers, documentation validation, and in-game quick-check generation use them.
- `data/game/` stores game-content facts; several JSON files under `tools/` are indexes or derived tables for tools.
- `tests/cases/` and `tests/expected.json` lock in static-analysis behavior. `tests/ruleids/` checks that rules match their examples, and `tests/shapes/` checks the analyzer's robustness to statement-shape changes.
- `tests/probes/` and `tests/logicd/` cover the real executor and sidecar contracts. Some cases need a local JRE, game JAR, or external corpus.
- `gate.py` is the aggregate entry point. The root `README.md` describes the default gate, how it differs from `--full`, environment requirements, and skip rules.

## Tool copies and releases

Development and tests import from the root `tools/` directory. The `tools/` directories inside skills are installation or release artifacts; they are no longer version-controlled and do not participate in the development gate.

Run `python tools/build_skills.py --out dist/skills-<版本>` to build two independent skills. The destination must not exist, to avoid overwriting an installed skill. Add `--verify-only` to build and validate in a temporary directory without changing installation state. The builder collects top-level Python/JSON sources tracked by Git, creates an integrity manifest, and bundles the rules. Each skill package validates the manifest and runs 50 regression tests.

The skills package in a formal `python tools/dev/_build_release.py <版本>` release uses the same builder. `sync_mlogagent.py` remains only for explicit compatibility operations on older installations; day-to-day development no longer requires syncing a local or global copy.

## Related projects

These projects are maintained independently. The local paths below describe the historical workspace layout. The locations of GTB and MAI directories do not affect Mlogent gates, releases, or rule exports.

| Path | Relationship to the main toolchain |
|---|---|
| [MlogAuxiliary](https://github.com/IliaryLS/MAI-MlogAuxIliary) | In-game Mindustry helper mod; uses `tools/logicd.py` for local generation and checking |
| [GriefToBan](https://github.com/IliaryLS/Mindustry-GriefToBan) | Independent anti-grief mod with its own scripts and tests |
| `../MBO/` | Blueprint generation, search, optimization, and in-game validation project |
| `../ratio-calc/` | Recipe-ratio calculator website; shares background with MBO rules |
| `../DP-CameraUnbind/`, `../DP-AdjutantDebug/`, `../DP-AdjutantPlugin/` | Related decompilation/debugging plugins |

| Repository path | Description |
|---|---|
| `Logic/`, `logic-corpus/` | Personal logic examples and external/local corpus; not core tool implementation |
| `Arc-Source/`, `Mindustry-Source/` | Upstream source workspaces, each with its own `.git`; not tracked by this repository |

Game assets (`assetsraw`, called `TextureMDT` on disk) have also moved to a sibling directory. The two name generators need only two language bundles; both are copied into `data/game/bundles/` (see that directory's `NOTICE.md`), so they can be rerun and checked from a clean checkout. `knowledge/tools/gen_name_docs.py` searches `$MLOG_BUNDLES`, this repository's `data/game/bundles/`, `assetsraw/`, then the sibling `TextureMDT/` directory.

Export rules with `python tools/rules_export.py --out out/rules.generated.js`. Add `--check` to the same command to verify an existing artifact.
The old mod commands in `tools/README.md` remain in the frozen knowledge corpus. Use the repositories in the table above for independent project tests and packaging.

## Local data and artifacts

- `knowledge/` contains the local knowledge base and its build tools; the SQLite index, models, and dependencies for `tools/kb.py` live in local directories under `out/`.
- `docs/` contains maintenance guides, design records, verification evidence, and quick references.
- `out/` mixes runtime artifacts, scenarios, baselines, temporary probe scripts, and logs. Not everything there is safe to delete. Before cleanup, check the README, `.gitignore`, and the source of each artifact to confirm whether it can be rebuilt.
- `saves/` contains game saves and related tool data; `dist/` is a release-export directory generated by `tools/dev/_build_public_export.py` and is not tracked by default.

## Common change paths

| Task | Main locations | Follow-up validation |
|---|---|---|
| Change static-check behavior | `tools/mlogcheck.py`, related semantics data, `rules/` | `tests/run_tests.py`, `tests/ruleids/`, `gate.py` |
| Add or adjust a rule | `rules/`, `tests/cases/`, coverage manifest | `tools/rule_capture.py lint`, `tests/ruleids/` |
| Change blueprint reading/writing or analysis | `tools/msch*.py`, `tools/mlog*.py` | Relevant goldens, self-checks, or blueprint validation under `tests/` |
| Change runtime simulation | `tools/mlogsim.py`, `tests/probes/` | Probes; requires a local JRE and matching server JAR |
| Change the sidecar | `tools/logicd.py` and its runtime modules | `tests/logicd/`, `tests/cli/`, `tests/http/` |
| Change knowledge content/indexing | `knowledge/`, `tools/kb.py` | Knowledge build and the freshness check in `gate.py` |

For exact test commands, version requirements, and the full gate definition, follow the root `README.md`. This document does not define a new release or cleanup process.

Business call direction: HTTP/CLI → `logic_service`; `jobqueue` → `logic_service`; chat code checking → `logic_service`. The business layer does not import `logicd`, `jobqueue`, `chats`, or the HTTP service. `logicd.analyse/compose/plan` remain compatibility exports. `tests/service/run_service_tests.py` checks independent calls and key payload contracts; `service` is in the default gate.

The HTTP layer does not import `logicd` or create queues/chat storage. `logicd` explicitly binds the default `Application`, which owns configuration, heartbeat, and stop events. `logicd.Handler` remains a compatibility export. `tests/http/run_http_tests.py` verifies that analysis requests work without loading the full runtime and that heartbeat/stop signals stay isolated between two application instances. `http` is in the default gate, and skill-package validation runs these tests too.

Runtime state is centralized in `logic_runtime.Application`. A lock protects lazy queue initialization under concurrency. The chat facade binds an application explicitly and passes that binding into background threads through ContextVar. Chat configuration and storage, running/deletion markers, and workspace thread context all belong to the application; the code no longer scans `sys.modules` or imports `logicd` in reverse. `logicd` retains compatibility exports for the default application; reads of `JOBS`, `JOB_WORKERS`, `LAST_PING`, and similar values forward dynamically to `APP`, and direct configuration uses `logicd.APP`. The default chat directory follows the actual jobs store; explicit `--chats-dir` and environment variables still take precedence.

`logicd.py` no longer implements argument parsing, business logic, or service lifecycle. Importing the compatibility entry point does not create a default application; the same default application is obtained on the first read of a runtime entry point. `logic_cli.main(argv, application=...)` supports explicit wiring. `--plan`, `--print-template`, and `--help` do not need to create task/chat storage. If service or queue startup fails, the wired application is closed. `tests/cli/run_cli_tests.py` verifies the CLI contract and is part of the default gate and skill-package validation. New code should use the corresponding modules; older `logicd.analyse/compose/plan/region`, model-query, and runtime entry points remain available.

Release builds read only the current working-tree content of Git-tracked files; they do not collect untracked scripts, installed copies, or Python caches. Generated caches are cleaned after skill validation, and release ZIP directory order and timestamps are fixed. The standalone tool package does not include skill-authoring documentation and explicitly skips the `skillpack` gate; source checkouts must still validate the skill package. After path replacement, the release script rebuilds the release tree's full integrity manifest so it does not describe the source tree from before replacement.
