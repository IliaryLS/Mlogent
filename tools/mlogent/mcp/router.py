"""tools/mlogent/mcp/router.py -- Authoritative V2 8-tool MCP surface & V1 compatibility router."""
from __future__ import annotations

from dataclasses import dataclass
import inspect
import os
from typing import Any, Callable


TOOLS_V2: list[dict[str, Any]] = [
    {
        "name": "mlog_kb",
        "description": (
            "Query Mindustry v160 knowledge articles, structured entity tables "
            "(blocks, units, turrets, bullets, items, liquids, status, rules, formulas), "
            "source anchors, simulator fidelity, or cached artifact references. "
            "Supports compact Search -> Read with hash-bound evidence references. "
            "kind=code searches tracked Python AST symbols only and requires the repo_code "
            "profile permission (false by default for readers)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["search", "read", "list", "show", "explain"],
                    "description": "Domain sub-action (e.g. 'search'/'read' for KB, 'list'/'show'/'explain' for fidelity).",
                },
                "kind": {
                    "type": "string",
                    "enum": [
                        "search",
                        "read",
                        "data",
                        "knowledge",
                        "all",
                        "code",
                        "source",
                        "context",
                        "artifact",
                        "fidelity",
                    ],
                    "default": "search",
                    "description": (
                        "Operation or corpus scope: 'search' / 'knowledge' / 'all' (BM25/hybrid KB search), "
                        "'read' (read article/evidence lines), 'data' (exact lookup in 00-data/*.json), "
                        "'code' (tracked Python AST symbols, requires repo_code ACL), "
                        "'source' (game source anchor), 'context' (topic bundle), "
                        "'artifact' (fetch stashed ref), 'fidelity' (simulator capability boundary)."
                    ),
                },
                "response_mode": {
                    "type": "string",
                    "enum": ["full", "compact"],
                    "default": "full",
                    "description": "compact is opt-in; the legacy full response remains the default.",
                },
                "query": {"type": "string", "description": "Search query, entity ID, or topic expression."},
                "capability": {"type": "string", "description": "Fidelity capability ID (for kind='fidelity')."},
                "difference": {"type": "object", "description": "Observed difference payload (for kind='fidelity')."},
                "path": {"type": "string", "description": "Relative knowledge path or table name."},
                "evidence_ref": {"type": "string", "description": "Opaque reference issued by compact Search."},
                "ref": {"type": "string", "description": "Artifact reference ID (for kind='artifact')."},
                "start_line": {"type": "integer", "minimum": 1, "description": "1-based start line for read."},
                "end_line": {"type": "integer", "minimum": 1, "description": "1-based end line for read (max 120 lines)."},
                "max_lines": {"type": "integer", "minimum": 1, "maximum": 400, "default": 120},
                "max_bytes": {"type": "integer", "minimum": 1024, "maximum": 32768, "default": 4096},
                "budget_bytes": {"type": "integer", "minimum": 1024, "maximum": 32768, "default": 8192},
                "offset": {"type": "integer", "minimum": 0, "maximum": 20},
                "k": {"type": "integer", "minimum": 1, "maximum": 20, "default": 6},
                "domain": {"type": "string", "description": "Optional domain filter (e.g. '06-mlog', '00-data')."},
                "status": {"type": "string", "description": "Optional document status filter."},
                "version": {"type": "string", "default": "v160"},
                "rerank": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_analyze",
        "description": (
            "Static analysis and environment diagnostics for Mindustry Logic (.mlog or every processor "
            "inside a .msch schematic): lint/rule diagnostics, IR dump, value propagation, diff, or doctor."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["check", "ir", "values", "full", "diff", "doctor"],
                    "default": "check",
                    "description": "'check' (lint & rules), 'ir' (control-flow IR), 'values' (constant propagation), 'full' (all), 'diff', 'doctor'.",
                },
                "source": {"type": "string", "description": "Inline mlog source text or Base64 .msch string."},
                "path": {"type": "string", "description": "Workspace-relative .mlog or .msch file path."},
                "level": {"type": "string", "enum": ["summary", "diagnostics", "full", "error", "warn", "info"], "default": "summary"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
                "cost": {"type": "boolean", "default": False},
                "spec": {"type": "object"},
                "target_version": {"type": "string", "default": "v160"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_code",
        "description": (
            "Generate mlog from templates/specs or compile Mindcode (.mnd) to mlog "
            "with optional source maps and static checks."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["generate", "compile"],
                    "description": "'generate' (from mlog source/logic) or 'compile' (Mindcode -> mlog).",
                },
                "source": {"type": "string", "description": "Workspace-relative .mlog (generate) or Mindcode source (compile)."},
                "logic": {"type": "string", "description": "Inline mlog code (for generate)."},
                "path": {"type": "string", "description": "Workspace-relative input file path."},
                "out": {"type": "string", "description": "Optional workspace-relative output path."},
                "name": {"type": "string"},
                "author": {"type": "string"},
                "allow_unsigned": {"type": "boolean", "default": False},
                "links": {"type": "array", "items": {"type": "string"}},
                "blocks": {"type": "array", "items": {"type": "string"}},
                "target": {"type": "string", "default": "7.0"},
                "level": {"type": "string", "enum": ["summary", "diagnostics", "full"], "default": "diagnostics"},
                "optimize": {"type": "boolean", "default": True, "description": "Enable Mindcode optimizer (for compile)."},
                "source_map": {"type": "boolean", "default": False, "description": "Emit Mindcode-to-mlog line mapping."},
                "map": {"type": "boolean", "default": False, "description": "Alias for source_map."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_sim",
        "description": (
            "Run deterministic headless Mindustry v160 simulation on mlog, Mindcode, or a scenario, "
            "returning processor outputs, instruction traces, exploration runs, and assertion verdicts."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["simulate", "validate", "trace", "explore", "scenario"],
                    "default": "simulate",
                    "description": "'simulate' (raw execution), 'validate' (compile + run + assertion envelope), 'trace', 'explore', or 'scenario'.",
                },
                "action": {"type": "string", "description": "Domain sub-action (e.g. 'list' or 'run' for mode='explore')."},
                "logic": {"type": "string", "description": "Inline mlog code."},
                "mind": {"type": "string", "description": "Inline Mindcode source (for validate)."},
                "mlog": {"type": "string", "description": "Inline mlog source (for trace label resolution)."},
                "path": {"type": "string", "description": "Workspace-relative .mlog, .mnd, .msch, or scenario JSON path."},
                "mnd_path": {"type": "string"},
                "scene": {"type": "string"},
                "scene_json": {"type": ["object", "string"]},
                "save": {"type": "string"},
                "project": {"type": "string"},
                "project_every": {"type": "integer"},
                "ticks": {"type": "integer", "minimum": 1, "maximum": 1800, "default": 60},
                "steps": {"type": "integer", "minimum": 1, "maximum": 50000},
                "rt": {"type": "number"},
                "processor": {"type": "string", "enum": ["auto", "micro", "world"]},
                "power": {"type": "string", "enum": ["full", "none", "grid"]},
                "power_profile": {"type": "object"},
                "power_target": {"type": "string"},
                "units": {"type": "string"},
                "unit_pos": {"type": "string"},
                "core_items": {"type": "string"},
                "update": {"type": "string", "enum": ["all", "none"]},
                "links": {"type": "string", "enum": ["auto", "off"]},
                "trace": {"type": "string"},
                "trace_ref": {"type": "string"},
                "baseline_trace": {"type": "string"},
                "baseline_ref": {"type": "string"},
                "trace_vars": {"type": "array", "items": {"type": "string"}},
                "vars": {"type": "array", "items": {"type": "string"}},
                "label": {"type": "string"},
                "offset": {"type": "integer"},
                "template": {"type": "string"},
                "seeds": {"type": "array", "items": {"type": "integer"}},
                "params": {"type": "object"},
                "modifiers": {"type": "array", "items": {"type": "object"}},
                "limit": {"type": "integer"},
                "shrink": {"type": "boolean"},
                "marker_preview": {"type": "boolean", "default": False},
                "world_probe": {"type": "object"},
                "expect": {"type": "object", "description": "Expected variable/block assertions for mode='validate'."},
                "level": {"type": "string", "enum": ["summary", "diagnostics", "full"]},
                "via": {"type": "string"},
                "task": {"type": "string"},
                "task_id": {"type": "string"},
                "hypothesis": {"type": "string"},
                "next_step": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_schem",
        "description": (
            "Decode/extract a Mindustry .msch schematic (Base64 or file) into blocks, links, and processor code, or symbolize standalone raw .mlog into L* labels with @counter/address-sensitivity diagnostics (mode='decode'; mlog or .mlog path); "
            "encode/inject/rollback a verified .msch schematic, or convert SVG markers to mlog draw instructions."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["mode"],
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["decode", "encode", "inspect", "revision", "marker_svg"],
                    "description": "'decode' (extract .msch or symbolize raw mlog via mlog text or .mlog path; reports conversion and recompilation safety), 'encode' (mlog is replacement logic; inject -> Base64 msch), 'inspect' (inventory), 'revision' (show/rollback), 'marker_svg' (SVG -> mlog).",
                },
                "action": {
                    "type": "string",
                    "enum": ["show", "rollback"],
                    "description": "Domain sub-action for mode='revision' ('show' or 'rollback').",
                },
                "blueprint_code": {"type": "string", "description": "Base64-encoded .msch string."},
                "schematic": {"type": "string", "description": "Alias for blueprint_code."},
                "mlog": {"type": "string", "description": "Inline mlog code."},
                "svg": {"type": "string", "description": "Inline SVG text (for mode='marker_svg')."},
                "path": {"type": "string", "description": "Workspace-relative .msch, .mlog, .svg, or layout JSON path."},
                "index": {"type": "integer", "minimum": 0},
                "all": {"type": "boolean", "default": False},
                "format": {"type": "string", "enum": ["mlog", "mindcode"], "default": "mlog"},
                "author": {"type": "string"},
                "allow_unsigned": {"type": "boolean", "default": False},
                "preview": {"type": "boolean", "default": False},
                "expected_sha256": {"type": "string"},
                "revision": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_world_read",
        "description": (
            "Read-only inspection of a connected Mindustry world session: bridge status, "
            "processor code/variables, blocks, units, players, or loaded map metadata."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "enum": ["status", "processors", "blocks", "units", "players", "maps", "schematics", "cache_stats"],
                    "default": "status",
                },
                "x": {"type": "integer", "description": "Optional tile X coordinate filter."},
                "y": {"type": "integer", "description": "Optional tile Y coordinate filter."},
                "radius": {"type": "integer", "minimum": 1, "maximum": 128, "default": 16},
                "limit": {"type": "integer", "minimum": 1, "maximum": 1024},
                "block": {"type": "string"},
                "team": {"type": "string"},
                "cache": {"type": "string", "enum": ["auto", "fresh"]},
                "include_code": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_world_write",
        "description": (
            "Authorized mutation on a connected Mindustry world session: patch processor logic, "
            "place a schematic, run an allowed console command, or control world lifecycle."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "patch_logic",
                        "deploy_schem",
                        "exec_cmd",
                        "start",
                        "scene",
                        "reset",
                        "load",
                        "switch_map",
                    ],
                },
                "x": {"type": "integer", "description": "Target processor/anchor tile X."},
                "y": {"type": "integer", "description": "Target processor/anchor tile Y."},
                "code": {"type": "string", "description": "New mlog code (for patch_logic)."},
                "expected_revision": {"type": "string", "pattern": "^[0-9a-f]{64}$",
                                     "description": "Required by patch_logic; copied from world_logic_code."},
                "link_changes": {"type": "object", "description": "Optional add/remove links for patch_logic."},
                "schematic": {"type": "string", "description": "Base64 .msch string (for deploy_schem)."},
                "command": {"type": "string", "description": "Allowlisted world command (for exec_cmd)."},
                "purpose": {"type": "string", "minLength": 8, "maxLength": 240,
                            "description": "Required by patch_logic/scene/reset/load/switch_map/exec_cmd; shown during the in-game veto period."},
                "map": {"type": "string"},
                "save": {"type": "string"},
                "scene": {"type": "string"},
                "path": {"type": "string"},
                "team": {"type": "string"},
                "at": {"type": "array", "items": {"type": "number"}},
                "door": {"type": "boolean"},
                "door_kind": {"type": "string"},
                "door_unit": {"type": "string"},
                "door_label": {"type": "string"},
                "mirror_feed": {"type": "string"},
                "mirror_dx": {"type": "number"},
                "mirror_dy": {"type": "number"},
                "hard": {"type": "boolean"},
                "paused": {"type": "boolean"},
                "restart": {"type": "boolean"},
                "game_port": {"type": "integer", "minimum": 1, "maximum": 65535},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_ops",
        "description": (
            "Workflow task state persistence and simulation/world observation diffing."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["mode"],
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["task", "observe"],
                    "description": "'task' (taskstate show/list/resume/note/clear) or 'observe' (compare two observation JSON snapshots).",
                },
                "action": {
                    "type": "string",
                    "enum": ["show", "list", "resume", "note", "clear"],
                    "description": "Domain sub-action for mode='task'.",
                },
                "task_id": {"type": "string"},
                "source": {"type": "string"},
                "hypothesis": {"type": "string"},
                "next_step": {"type": "string"},
                "a": {"type": "string", "description": "First observation JSON path (for mode='observe')."},
                "b": {"type": "string", "description": "Second observation JSON path (for mode='observe')."},
                "spec": {"type": "object"},
                "level": {"type": "string", "enum": ["summary", "diagnostics", "full"]},
            },
            "additionalProperties": False,
        },
    },
]

V2_CANONICAL_TOOLS: frozenset[str] = frozenset(tool["name"] for tool in TOOLS_V2)

# MCP Apps opt-in UI tools (managed by mlogent.mcp.apps.Apps, not mlog_mcp.HANDLERS).
# Note: `mlog_sig_submit` does NOT exist in mlog_mcp.HANDLERS; interactive signature submission
# is implemented exclusively by `mlog_signature_request` -> `mlog_signature_submit` in Apps.
MCP_APPS_TOOLS: frozenset[str] = frozenset({
    "mlog_signature_request",
    "mlog_signature_submit",
    "world_dashboard",
})


@dataclass(frozen=True)
class NormalizedCall:
    canonical_tool: str
    sub_action: str | None
    arguments: dict[str, Any]      # Clean business arguments (routing selector stripped)
    legacy_name: str | None
    resource_class: str
    is_passthrough_legacy: bool = False


# Authoritative V1 mlog_mcp.HANDLERS (16/16) + mapped world_mcp.HANDLERS -> (canonical_v2_tool, sub_action)
LEGACY_TOOL_ALIASES: dict[str, tuple[str, str | None]] = {
    # 1. mlog_kb (3 V1 handlers)
    "mlog_kb": ("mlog_kb", "search"),
    "mlog_fetch": ("mlog_kb", "artifact"),
    "mlog_fidelity": ("mlog_kb", "fidelity"),

    # 2. mlog_analyze (5 V1 handlers)
    "mlog_doctor": ("mlog_analyze", "doctor"),
    "mlog_check": ("mlog_analyze", "check"),
    "mlog_ir": ("mlog_analyze", "ir"),
    "mlog_values": ("mlog_analyze", "values"),
    "mlog_diff": ("mlog_analyze", "diff"),

    # 3. mlog_code (2 V1 handlers)
    "mlog_gen": ("mlog_code", "generate"),
    "mindcode_compile": ("mlog_code", "compile"),

    # 4. mlog_sim (5 V1 handlers)
    "mlog_sim": ("mlog_sim", "simulate"),
    "mlog_validate": ("mlog_sim", "validate"),
    "mlog_trace": ("mlog_sim", "trace"),
    "mlog_explore": ("mlog_sim", "explore"),
    "scenario_run": ("mlog_sim", "scenario"),

    # 5. mlog_schem (4 V1 handlers)
    "mlog_extract": ("mlog_schem", "decode"),
    "mlog_inject": ("mlog_schem", "encode"),
    "mlog_revision": ("mlog_schem", "revision"),
    "marker_from_svg": ("mlog_schem", "marker_svg"),

    # 6. mlog_world_read (8 V1 world handlers)
    "world_status": ("mlog_world_read", "status"),
    "world_inspect": ("mlog_world_read", "processors"),
    "world_logic": ("mlog_world_read", "processors"),
    "world_blocks": ("mlog_world_read", "blocks"),
    "world_buildings": ("mlog_world_read", "blocks"),
    "world_units": ("mlog_world_read", "units"),
    "world_players": ("mlog_world_read", "players"),
    "world_maps": ("mlog_world_read", "maps"),
    "world_schematics": ("mlog_world_read", "schematics"),
    "world_cache_stats": ("mlog_world_read", "cache_stats"),

    # 7. mlog_world_write (8 V1 world handlers)
    "world_edit": ("mlog_world_write", "patch_logic"),
    "world_logic_set": ("mlog_world_write", "patch_logic"),
    "world_schematic": ("mlog_world_write", "deploy_schem"),
    "world_exec": ("mlog_world_write", "exec_cmd"),
    "world_console": ("mlog_world_write", "exec_cmd"),
    "world_start": ("mlog_world_write", "start"),
    "world_scene": ("mlog_world_write", "scene"),
    "world_reset": ("mlog_world_write", "reset"),
    "world_load": ("mlog_world_write", "load"),
    "world_switch_map": ("mlog_world_write", "switch_map"),

    # 8. mlog_ops (2 V1 handlers)
    "mlog_task": ("mlog_ops", "task"),
    "mlog_observe": ("mlog_ops", "observe"),
}

# Authoritative mapping from (canonical_tool, sub_action) -> backing V1 handler name
V2_SUBACTION_TO_HANDLER: dict[tuple[str, str], tuple[str, str]] = {
    ("mlog_kb", "search"): ("mlog", "mlog_kb"),
    ("mlog_kb", "read"): ("mlog", "mlog_kb"),
    ("mlog_kb", "data"): ("mlog", "mlog_kb"),
    ("mlog_kb", "knowledge"): ("mlog", "mlog_kb"),
    ("mlog_kb", "all"): ("mlog", "mlog_kb"),
    ("mlog_kb", "code"): ("mlog", "mlog_kb"),
    ("mlog_kb", "source"): ("mlog", "mlog_kb"),
    ("mlog_kb", "context"): ("mlog", "mlog_kb"),
    ("mlog_kb", "artifact"): ("mlog", "mlog_fetch"),
    ("mlog_kb", "fidelity"): ("mlog", "mlog_fidelity"),

    ("mlog_analyze", "doctor"): ("mlog", "mlog_doctor"),
    ("mlog_analyze", "check"): ("mlog", "mlog_check"),
    ("mlog_analyze", "ir"): ("mlog", "mlog_ir"),
    ("mlog_analyze", "values"): ("mlog", "mlog_values"),
    ("mlog_analyze", "diff"): ("mlog", "mlog_diff"),

    ("mlog_code", "generate"): ("mlog", "mlog_gen"),
    ("mlog_code", "compile"): ("mlog", "mindcode_compile"),

    ("mlog_sim", "simulate"): ("mlog", "mlog_sim"),
    ("mlog_sim", "validate"): ("mlog", "mlog_validate"),
    ("mlog_sim", "trace"): ("mlog", "mlog_trace"),
    ("mlog_sim", "explore"): ("mlog", "mlog_explore"),
    ("mlog_sim", "scenario"): ("mlog", "scenario_run"),

    ("mlog_schem", "decode"): ("mlog", "mlog_extract"),
    ("mlog_schem", "inspect"): ("mlog", "mlog_extract"),
    ("mlog_schem", "encode"): ("mlog", "mlog_inject"),
    ("mlog_schem", "revision"): ("mlog", "mlog_revision"),
    ("mlog_schem", "marker_svg"): ("mlog", "marker_from_svg"),

    ("mlog_world_read", "status"): ("world", "world_status"),
    ("mlog_world_read", "processors"): ("world", "world_logic"),
    ("mlog_world_read", "blocks"): ("world", "world_buildings"),
    ("mlog_world_read", "units"): ("world", "world_units"),
    ("mlog_world_read", "players"): ("world", "world_players"),
    ("mlog_world_read", "maps"): ("world", "world_maps"),
    ("mlog_world_read", "schematics"): ("world", "world_schematics"),
    ("mlog_world_read", "cache_stats"): ("world", "world_cache_stats"),

    ("mlog_world_write", "patch_logic"): ("world", "world_logic_set"),
    ("mlog_world_write", "deploy_schem"): ("world", "world_schematic"),
    ("mlog_world_write", "exec_cmd"): ("world", "world_console"),
    ("mlog_world_write", "start"): ("world", "world_start"),
    ("mlog_world_write", "scene"): ("world", "world_scene"),
    ("mlog_world_write", "reset"): ("world", "world_reset"),
    ("mlog_world_write", "load"): ("world", "world_load"),
    ("mlog_world_write", "switch_map"): ("world", "world_switch_map"),

    ("mlog_ops", "task"): ("mlog", "mlog_task"),
    ("mlog_ops", "observe"): ("mlog", "mlog_observe"),
}

ACTION_FIELD_MAP: dict[str, tuple[str | None, str | None]] = {
    "mlog_kb": ("kind", "search"),
    "mlog_analyze": ("mode", "check"),
    "mlog_code": ("action", None),
    "mlog_sim": ("mode", "simulate"),
    "mlog_schem": ("mode", None),
    "mlog_world_read": ("target", "status"),
    "mlog_world_write": ("action", None),
    "mlog_ops": ("mode", None),
}

# Same-name tools whose V2 schema adds a routing selector (`kind` on mlog_kb, `mode` on mlog_sim).
SAME_NAME_V2_TOOLS: frozenset[str] = frozenset({"mlog_kb", "mlog_sim"})


def is_v2_schema_enabled() -> bool:
    return os.environ.get("MLOG_MCP_SCHEMA_VERSION", "v2").strip().lower() == "v2"


def select_tools_catalog(v1_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the selected core catalog, retaining unmapped World tools in V2."""
    return list(TOOLS_V2) if is_v2_schema_enabled() else list(v1_tools)


def select_tools_catalog_with_world(
    v1_tools: list[dict[str, Any]], world_tools: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """Select a schema catalog with the matching World compatibility surface.

    V1 appends all legacy World tools. V2 maps the World operations to
    ``mlog_world_read`` / ``mlog_world_write`` and appends only unmapped tools.
    The shared selector keeps stdio and HTTP fallback catalogs aligned.
    """
    catalog = select_tools_catalog(v1_tools)
    if not world_tools:
        return catalog
    known = {tool.get("name") for tool in catalog if isinstance(tool, dict)}
    if not is_v2_schema_enabled():
        for tool in world_tools:
            if not isinstance(tool, dict):
                continue
            name = tool.get("name")
            if isinstance(name, str) and name not in known:
                catalog.append(tool)
                known.add(name)
        return catalog
    for tool in world_tools:
        if not isinstance(tool, dict):
            continue
        name = tool.get("name")
        if not isinstance(name, str) or name in known or name in LEGACY_TOOL_ALIASES:
            continue
        catalog.append(tool)
        known.add(name)
    return catalog


def _resolve_resource_class(tool: str, sub_action: str | None) -> str:
    if tool == "mlog_kb":
        return "kb"
    if tool == "mlog_sim":
        return "sim_slot"
    if tool == "mlog_code" and sub_action == "compile":
        return "jvm_compile"
    if tool == "mlog_analyze" and sub_action == "diff":
        return "sim_world_diff"
    if tool == "mlog_world_read":
        return "world_ro"
    if tool == "mlog_world_write":
        return "world_rw"
    return "cpu_light"


def normalize_tool_call(name: str, raw_args: dict[str, Any] | None) -> NormalizedCall:
    """Resolve V2 consolidated calls, V1 mapped aliases, or passthrough legacy tools."""
    if raw_args is not None and not isinstance(raw_args, dict):
        raise ValueError("Tool arguments must be an object.")
    args = dict(raw_args or {})
    legacy_name: str | None = None

    selector_tool = LEGACY_TOOL_ALIASES.get(name, (name, None))[0]
    selector_key, _ = ACTION_FIELD_MAP.get(selector_tool, (None, None))
    if selector_key and selector_key in args:
        selector = args[selector_key]
        if selector is not None and not isinstance(selector, str):
            raise ValueError(f"Routing argument '{selector_key}' must be a string.")

    if name in SAME_NAME_V2_TOOLS:
        canonical_tool = name
        routing_key, default_val = ACTION_FIELD_MAP[canonical_tool]
        if canonical_tool == "mlog_kb":
            selector = args.pop(routing_key, None)
            action = args.get("action")
            if action == "read":
                if selector in ("search", "artifact", "fidelity"):
                    raise ValueError(
                        f"Routing argument '{routing_key}={selector}' conflicts with action='read'."
                    )
                # `action` selects the operation; `kind` may carry the evidence
                # scope, but it must not make a read look like a search to ACL.
                sub_action = "read"
            elif selector == "read":
                if action not in (None, "read"):
                    raise ValueError(
                        f"Routing argument '{routing_key}=read' conflicts with action={action!r}."
                    )
                sub_action = "read"
            else:
                sub_action = selector if selector is not None else default_val
        elif routing_key:
            raw_selector = args.pop(routing_key, None)
            sub_action = raw_selector if raw_selector is not None else default_val
        else:
            sub_action = None
        if sub_action == default_val and routing_key not in (raw_args or {}):
            legacy_name = name
    elif name in LEGACY_TOOL_ALIASES:
        legacy_name = name
        canonical_tool, expected_sub = LEGACY_TOOL_ALIASES[name]
        routing_key, _ = ACTION_FIELD_MAP.get(canonical_tool, (None, None))
        if routing_key and expected_sub is not None and routing_key in args:
            supplied = args.pop(routing_key)
            if supplied is not None and supplied != expected_sub:
                raise ValueError(
                    f"Conflicting routing argument {routing_key}={supplied!r} for legacy tool {name!r} (expected {expected_sub!r})."
                )
        sub_action = expected_sub
        if name == "mindcode_compile" and "source_map" in args:
            if "map" in args and args["map"] is not None and bool(args["map"]) != bool(args["source_map"]):
                raise ValueError("Conflicting 'map' and 'source_map' arguments.")
            args.setdefault("map", bool(args.pop("source_map")))
    elif name in V2_CANONICAL_TOOLS:
        canonical_tool = name
        routing_key, default_val = ACTION_FIELD_MAP.get(canonical_tool, (None, None))
        if routing_key:
            raw_selector = args.pop(routing_key, None)
            sub_action = raw_selector if raw_selector is not None else default_val
        else:
            sub_action = None

        if canonical_tool == "mlog_code" and "source_map" in args:
            if "map" in args and args["map"] is not None and bool(args["map"]) != bool(args["source_map"]):
                raise ValueError("Conflicting 'map' and 'source_map' arguments.")
            args.setdefault("map", bool(args.pop("source_map")))
        if canonical_tool == "mlog_schem" and "schematic" in args:
            if "blueprint_code" in args and args["blueprint_code"] is not None and args["blueprint_code"] != args["schematic"]:
                raise ValueError("Conflicting 'schematic' and 'blueprint_code' arguments.")
            args.setdefault("blueprint_code", args.pop("schematic"))
    else:
        # Unconsolidated legacy world / MCP Apps tool: preserve explicit passthrough path
        return NormalizedCall(
            canonical_tool=name,
            sub_action=None,
            arguments=args,
            legacy_name=name,
            resource_class="world_rw" if name.startswith("world_") else "cpu_light",
            is_passthrough_legacy=True,
        )

    return NormalizedCall(
        canonical_tool=canonical_tool,
        sub_action=sub_action,
        arguments=args,
        legacy_name=legacy_name,
        resource_class=_resolve_resource_class(canonical_tool, sub_action),
        is_passthrough_legacy=False,
    )


def normalize_profile_acl(profile: dict[str, Any]) -> dict[str, Any]:
    """Fold legacy V1 tool allowlists in users.json into canonical V2 tool + sub-action ACLs.

    Unconsolidated passthrough legacy tools (e.g. ``world_js``, ``world_logic_vars``,
    ``mlog_signature_request``) are preserved verbatim in ``passthrough_tools``.
    """
    raw_tools = profile.get("tools", [])
    repo_code = bool(profile.get("repo_code", False))

    canonical_tools: set[str] = set()
    passthrough_tools: set[str] = set()
    action_allowlist: dict[str, set[str] | None] = {}

    for entry in raw_tools:
        if entry == "*":
            canonical_tools.add("*")
            continue
        if entry in LEGACY_TOOL_ALIASES:
            v2_tool, expected_sub = LEGACY_TOOL_ALIASES[entry]
            canonical_tools.add(v2_tool)
            if expected_sub is not None:
                if v2_tool not in action_allowlist:
                    action_allowlist[v2_tool] = set()
                existing = action_allowlist[v2_tool]
                if existing is not None:
                    existing.add(expected_sub)
                    if v2_tool == "mlog_kb" and expected_sub == "search":
                        existing.update({"knowledge", "all", "data", "source", "context", "read"})
                        if repo_code:
                            existing.add("code")
            else:
                action_allowlist[v2_tool] = None
        elif entry in V2_CANONICAL_TOOLS:
            canonical_tools.add(entry)
            action_allowlist.setdefault(entry, None)
        else:
            passthrough_tools.add(entry)

    if "mlog_kb" in canonical_tools and not repo_code:
        kb_kinds = {"search", "read", "data", "knowledge", "all", "source", "context", "artifact", "fidelity"}
        if action_allowlist.get("mlog_kb") is None:
            action_allowlist["mlog_kb"] = kb_kinds
        else:
            action_allowlist["mlog_kb"].discard("code")

    explicit_actions = profile.get("tool_actions", {})
    for tool_name, allowed_set in explicit_actions.items():
        if tool_name in canonical_tools:
            action_allowlist[tool_name] = set(allowed_set)

    return {
        "tools": sorted(canonical_tools),
        "passthrough_tools": sorted(passthrough_tools),
        "tool_actions": action_allowlist,
        "repo_code": repo_code,
    }


def _accepts_kwarg(fn: Callable[..., Any], kwarg: str) -> bool:
    """Return True if ``fn`` explicitly declares ``kwarg`` or accepts ``**kwargs``."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
        if param.name == kwarg and param.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            return True
    return False


_MLOG_HANDLER_ATTRS: dict[str, str] = {
    "mlog_doctor": "tool_doctor",
    "mlog_check": "tool_check",
    "mlog_ir": "tool_ir",
    "mlog_values": "tool_values",
    "mlog_gen": "tool_gen",
    "mlog_extract": "tool_extract",
    "mlog_inject": "tool_inject",
    "mlog_revision": "tool_revision",
    "mlog_sim": "tool_sim",
    "mlog_trace": "tool_trace",
    "marker_from_svg": "tool_marker_from_svg",
    "mindcode_compile": "tool_mindcode_compile",
    "mlog_validate": "tool_mlog_validate",
    "mlog_task": "tool_task",
    "scenario_run": "tool_scenario_run",
    "mlog_diff": "tool_diff",
    "mlog_fidelity": "tool_fidelity",
    "mlog_observe": "tool_observe",
    "mlog_explore": "tool_explore",
    "mlog_fetch": "tool_fetch",
    "mlog_kb": "tool_kb",
}


def _resolve_mlog_fn(mlog_module: Any, handler_key: str) -> Callable[..., Any]:
    """Resolve from the authoritative handler registry, falling back to the module attribute."""
    handlers = getattr(mlog_module, "HANDLERS", {})
    attr_name = _MLOG_HANDLER_ATTRS.get(handler_key, "")
    attr_fn = getattr(mlog_module, attr_name, None) if attr_name else None
    dict_fn = handlers.get(handler_key) if isinstance(handlers, dict) else None
    if dict_fn is not None:
        return dict_fn
    if attr_fn is not None:
        return attr_fn
    raise ValueError(f"Handler {handler_key!r} is unavailable")


def dispatch_v2_tool(
    name: str,
    raw_args: dict[str, Any] | None,
    *,
    mlog_module: Any,
    world_adapter: Callable[[str], Callable[[dict[str, Any]], Any]] | None = None,
    images: list[dict[str, Any]] | None = None,
) -> tuple[bool, Any]:
    """Normalize and execute any V2 tool or mapped V1 alias using authoritative handlers.

    Returns ``(handled, result)``. Passthrough legacy tools return ``(False, None)`` so
    the caller routes them to their existing legacy handler unchanged.
    """
    call = normalize_tool_call(name, raw_args)
    if call.is_passthrough_legacy:
        return False, None

    tool = call.canonical_tool
    sub = call.sub_action
    args = call.arguments

    if tool == "mlog_analyze" and sub == "full":
        return True, {
            "check": _resolve_mlog_fn(mlog_module, "mlog_check")(args),
            "ir": _resolve_mlog_fn(mlog_module, "mlog_ir")(args),
            "values": _resolve_mlog_fn(mlog_module, "mlog_values")(args),
        }

    if sub is None:
        raise ValueError(f"Missing sub-operation selector for tool {tool!r}")

    target = V2_SUBACTION_TO_HANDLER.get((tool, sub))
    if target is None:
        routing_key, _ = ACTION_FIELD_MAP.get(tool, ("mode", None))
        raise ValueError(f"Unsupported {tool} {routing_key}: {sub!r}")

    domain, handler_name = target
    if domain == "world":
        if world_adapter is None:
            raise RuntimeError("World tools are unavailable on this transport")
        handler_name, world_args = _adapt_world_call(tool, sub, handler_name, args)
        return True, world_adapter(handler_name)(world_args)

    fn = _resolve_mlog_fn(mlog_module, handler_name)
    if handler_name == "mlog_kb":
        if sub == "read" or args.get("action") == "read":
            forwarded = dict(args)
            forwarded["action"] = "read"
            return True, fn(forwarded)
        forwarded = dict(args)
        forwarded.setdefault("action", "search")
        forwarded["kind"] = "knowledge" if sub in ("search", "data", "source", "context") else sub
        return True, fn(forwarded)

    if handler_name == "mlog_sim" and images is not None and _accepts_kwarg(fn, "images"):
        return True, fn(args, images=images)

    return True, fn(args)


def invoke_world_tool(world_module: Any, handler_name: str, arguments: dict[str, Any]) -> Any:
    """Validate against the real World MCP schema, then invoke its actual dispatcher."""
    if world_module is None or handler_name not in getattr(world_module, "HANDLERS", {}):
        raise RuntimeError(f"World tool {handler_name!r} is unavailable")
    spec = next((tool for tool in getattr(world_module, "TOOLS", [])
                 if tool.get("name") == handler_name), None)
    if spec is None:
        raise RuntimeError(f"World tool {handler_name!r} has no published schema")
    schema = spec.get("inputSchema") or {}
    properties = schema.get("properties") or {}
    if not isinstance(arguments, dict):
        raise ValueError("World tool arguments must be an object")
    extra = set(arguments) - set(properties)
    if extra:
        raise ValueError("Unsupported arguments for %s: %s" %
                         (handler_name, ", ".join(sorted(extra))))
    missing = [key for key in schema.get("required", []) if key not in arguments]
    if missing:
        raise ValueError("Missing required World arguments for %s: %s" %
                         (handler_name, ", ".join(missing)))
    collected: list[dict[str, Any]] = []
    world_module.handle({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": handler_name, "arguments": arguments},
    }, emit=collected.append)
    if not collected:
        raise RuntimeError("World tool returned no response")
    result = collected[0].get("result") or {}
    text = ((result.get("content") or [{}])[0]).get("text", "{}")
    if result.get("isError"):
        raise RuntimeError(text)
    try:
        import json
        return json.loads(text)
    except (TypeError, ValueError):
        return {"text": text}


def _adapt_world_call(
    tool: str, sub: str, handler_name: str, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    """Adapt V2's action envelope to the real ``world_mcp`` handler contract."""
    args = dict(arguments)
    if tool == "mlog_world_read":
        args.pop("target", None)
        if sub == "processors":
            include_code = args.pop("include_code", False)
            if type(include_code) is not bool:
                raise ValueError("include_code must be a boolean.")
            if include_code:
                missing = [key for key in ("x", "y") if key not in args]
                if missing:
                    raise ValueError(
                        "include_code=true requires both processor coordinates x and y."
                    )
                handler_name = "world_logic_code"
                args = {key: args[key] for key in ("x", "y", "cache") if key in args}
            else:
                handler_name = "world_logic"
                args = {key: args[key] for key in ("x", "y", "radius", "limit", "cache") if key in args}
        elif sub == "blocks":
            handler_name = "world_buildings"
            args = {key: args[key] for key in ("team", "block", "x", "y", "radius", "limit", "cache") if key in args}
        return handler_name, args

    if tool == "mlog_world_write":
        args.pop("action", None)
        if sub == "exec_cmd":
            if "command" in args and "cmd" not in args:
                args["cmd"] = args.pop("command")
        elif sub == "deploy_schem":
            if "schematic" in args and "b64" not in args:
                args["b64"] = args.pop("schematic")
        elif sub == "scene":
            if "scene" in args and "path" not in args:
                args["path"] = args.pop("scene")
        elif sub == "load":
            if "save" in args and "name" not in args:
                args["name"] = args.pop("save")
        if sub == "patch_logic":
            args = {key: args[key] for key in
                    ("x", "y", "code", "expected_revision", "link_changes", "purpose") if key in args}
        required = {
            "patch_logic": ("x", "y", "expected_revision", "purpose"),
            "exec_cmd": ("cmd", "purpose"),
            "scene": ("path", "purpose"),
            "reset": ("purpose",),
            "load": ("name", "purpose"),
            "switch_map": ("purpose",),
        }.get(sub, ())
        missing = [key for key in required if key not in args]
        if missing:
            raise ValueError("Missing required World arguments for %s: %s" %
                             (sub, ", ".join(missing)))
        return handler_name, args

    return handler_name, args


def registry_coverage_report(
    mlog_handlers: dict[str, Any],
    world_handlers: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute exact handler coverage counts across mlog_mcp and world_mcp registries."""
    mlog_keys = set(mlog_handlers.keys())
    world_keys = set((world_handlers or {}).keys())
    all_keys = mlog_keys | world_keys

    mapped_mlog = sorted(k for k in mlog_keys if k in LEGACY_TOOL_ALIASES)
    mapped_world = sorted(k for k in world_keys if k in LEGACY_TOOL_ALIASES)
    mapped_all = sorted(k for k in all_keys if k in LEGACY_TOOL_ALIASES)

    passthrough_mlog = sorted(mlog_keys - set(mapped_mlog))
    passthrough_world = sorted(world_keys - set(mapped_world))
    passthrough_all = sorted(all_keys - set(mapped_all))

    # Every V2 sub-operation must point to a real registered handler
    broken_v2_targets: list[str] = []
    for (v2_tool, sub), (domain, h_name) in sorted(V2_SUBACTION_TO_HANDLER.items()):
        pool = mlog_keys if domain == "mlog" else world_keys
        if domain == "world" and world_handlers is None:
            continue
        if h_name not in pool:
            broken_v2_targets.append(f"{v2_tool}:{sub}->{domain}:{h_name}")

    return {
        "total_legacy_handlers": len(all_keys),
        "mlog_handlers_total": len(mlog_keys),
        "world_handlers_total": len(world_keys),
        "mapped_to_v2_count": len(mapped_all),
        "mapped_mlog_count": len(mapped_mlog),
        "mapped_world_count": len(mapped_world),
        "passthrough_legacy_count": len(passthrough_all),
        "passthrough_mlog_handlers": passthrough_mlog,
        "passthrough_world_handlers": passthrough_world,
        "uncovered_count": len(broken_v2_targets),
        "broken_v2_targets": broken_v2_targets,
    }
