"""tools/mlogent/mcp/router.py -- Consolidated 8-tool MCP v2 surface and v1 compatibility router."""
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
            "Generate mlog from templates/specs, apply structured edits to existing mlog/schematics, "
            "or compile Mindcode (.mnd) to mlog with optional source maps and static checks."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["generate", "modify", "compile"],
                    "description": "'generate' (from template/spec), 'modify' (patch existing mlog/msch), 'compile' (Mindcode -> mlog).",
                },
                "source": {"type": "string", "description": "Existing mlog/msch (for modify) or Mindcode source (for compile)."},
                "logic": {"type": "string", "description": "Inline mlog code (for generate)."},
                "path": {"type": "string", "description": "Workspace-relative input file path."},
                "out": {"type": "string", "description": "Optional workspace-relative output path."},
                "name": {"type": "string"},
                "author": {"type": "string"},
                "allow_unsigned": {"type": "boolean", "default": False},
                "links": {"type": "array", "items": {"type": "string"}},
                "blocks": {"type": "array", "items": {"type": "string"}},
                "template": {"type": "string", "description": "Template ID or structured generation spec (for generate)."},
                "edits": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Structured edit operations (for modify).",
                },
                "params": {"type": "object", "description": "Key-value parameters for template generation or compiler flags."},
                "target": {"type": "string", "default": "7.0"},
                "level": {"type": "string", "enum": ["summary", "diagnostics", "full"], "default": "diagnostics"},
                "optimize": {"type": "boolean", "default": True, "description": "Enable Mindcode optimizer (for compile)."},
                "source_map": {"type": "boolean", "default": False, "description": "Emit Mindcode-to-mlog line mapping."},
                "map": {"type": "boolean", "default": False, "description": "Alias for source_map."},
                "verify": {"type": "boolean", "default": True, "description": "Run static mlog_check on output."},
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
                "source": {"type": "string", "description": "Inline mlog, Mindcode, or .msch Base64."},
                "path": {"type": "string", "description": "Workspace-relative .mlog, .mnd, .msch, or scenario JSON path."},
                "mnd_path": {"type": "string"},
                "scene": {"type": "string"},
                "scene_json": {"type": ["object", "string"]},
                "save": {"type": "string"},
                "project": {"type": "string"},
                "project_every": {"type": "integer"},
                "scenario": {"type": "object", "description": "Inline Scenario v2 definition (blocks, links, ticks, assertions)."},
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
                "trace_vars": {"type": "array", "items": {"type": "string"}},
                "trace_ref": {"type": "string"},
                "baseline_ref": {"type": "string"},
                "template": {"type": "string"},
                "seeds": {"type": "array", "items": {"type": "integer"}},
                "params": {"type": "object"},
                "modifiers": {"type": "array", "items": {"type": "object"}},
                "limit": {"type": "integer"},
                "shrink": {"type": "boolean"},
                "marker_preview": {"type": "boolean", "default": False},
                "world_probe": {"type": "object"},
                "instruction_trace": {"type": "boolean", "default": False},
                "expect": {"type": "object", "description": "Expected variable/block assertions for mode='validate'."},
                "level": {"type": "string", "enum": ["summary", "diagnostics", "full"]},
                "via": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_schem",
        "description": (
            "Decode/extract a Mindustry .msch schematic (Base64 or file) into blocks, links, and processor code, "
            "encode/inject/rollback a verified .msch schematic, or convert SVG markers to mlog draw instructions."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["mode"],
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["decode", "encode", "inspect", "revision", "marker_svg"],
                    "description": "'decode' (msch -> JSON + mlog), 'encode' (inject -> Base64 msch), 'inspect' (inventory), 'revision' (show/rollback), 'marker_svg' (SVG -> mlog).",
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
                "layout": {"type": "object", "description": "Schematic blocks, dimensions, and tags."},
                "include_code": {"type": "boolean", "default": True},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_sig_submit",
        "description": "Submit an observed Mindustry instruction or runtime behavior signature for review.",
        "inputSchema": {
            "type": "object",
            "required": ["signature"],
            "properties": {
                "signature": {"type": "string", "description": "Canonical instruction or behavior signature string."},
                "evidence": {"type": "string", "description": "Minimal reproduction snippet or runtime observation."},
                "version": {"type": "string", "default": "v160"},
                "notes": {"type": "string"},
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
                "include_code": {"type": "boolean", "default": True},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_world_write",
        "description": (
            "Authorized mutation on a connected Mindustry world session: patch processor logic "
            "(with automatic revision snapshot), place a schematic, run an allowed console command, or control world lifecycle."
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
                "schematic": {"type": "string", "description": "Base64 .msch string (for deploy_schem)."},
                "command": {"type": "string", "description": "Allowlisted world command (for exec_cmd)."},
                "map": {"type": "string"},
                "save": {"type": "string"},
                "scene": {"type": "string"},
                "dry_run": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
]

V2_CANONICAL_TOOLS: frozenset[str] = frozenset({tool["name"] for tool in TOOLS_V2} | {"mlog_ops"})


@dataclass(frozen=True)
class NormalizedCall:
    canonical_tool: str
    sub_action: str | None
    arguments: dict[str, Any]      # Clean business arguments (routing selector stripped)
    legacy_name: str | None
    resource_class: str


# Legacy V1 tool name -> (canonical_v2_tool, sub_action)
# sub_action is kept separate from business arguments so domain parameters such as
# `action="list"` on `mlog_task` or `action="rollback"` on `mlog_revision` remain intact.
LEGACY_TOOL_ALIASES: dict[str, tuple[str, str | None]] = {
    # 1. Knowledge, Artifacts & Fidelity
    "mlog_fetch": ("mlog_kb", "artifact"),
    "mlog_fidelity": ("mlog_kb", "fidelity"),

    # 2. Static Analysis & Doctor
    "mlog_doctor": ("mlog_analyze", "doctor"),
    "mlog_check": ("mlog_analyze", "check"),
    "mlog_ir": ("mlog_analyze", "ir"),
    "mlog_values": ("mlog_analyze", "values"),
    "mlog_diff": ("mlog_analyze", "diff"),

    # 3. Code Generation / Modification / Compilation
    "mlog_gen": ("mlog_code", "generate"),
    "mlog_modify": ("mlog_code", "modify"),
    "mindcode_compile": ("mlog_code", "compile"),
    "mlog_compile": ("mlog_code", "compile"),

    # 4. Simulation, Validation, Trace & Exploration
    "mlog_validate": ("mlog_sim", "validate"),
    "mlog_trace": ("mlog_sim", "trace"),
    "mlog_explore": ("mlog_sim", "explore"),
    "scenario_run": ("mlog_sim", "scenario"),

    # 5. Schematics, Revisions & Marker SVG
    "mlog_extract": ("mlog_schem", "decode"),
    "mlog_schem_decode": ("mlog_schem", "decode"),
    "mlog_inject": ("mlog_schem", "encode"),
    "mlog_schem_encode": ("mlog_schem", "encode"),
    "mlog_pack": ("mlog_schem", "encode"),
    "mlog_revision": ("mlog_schem", "revision"),
    "marker_from_svg": ("mlog_schem", "marker_svg"),

    # 6. Signature Submission
    "mlog_signature_submit": ("mlog_sig_submit", None),

    # 7. World Read
    "world_status": ("mlog_world_read", "status"),
    "mlog_world_status": ("mlog_world_read", "status"),
    "world_inspect": ("mlog_world_read", "processors"),
    "mlog_world_inspect": ("mlog_world_read", "processors"),
    "world_blocks": ("mlog_world_read", "blocks"),
    "world_units": ("mlog_world_read", "units"),
    "world_players": ("mlog_world_read", "players"),
    "world_maps": ("mlog_world_read", "maps"),
    "world_schematics": ("mlog_world_read", "schematics"),
    "world_cache_stats": ("mlog_world_read", "cache_stats"),
    "world_dashboard": ("mlog_world_read", "status"),

    # 8. World Write (1-to-1 lifecycle & mutation actions)
    "world_edit": ("mlog_world_write", "patch_logic"),
    "mlog_world_edit": ("mlog_world_write", "patch_logic"),
    "world_schematic": ("mlog_world_write", "deploy_schem"),
    "world_exec": ("mlog_world_write", "exec_cmd"),
    "mlog_world_exec": ("mlog_world_write", "exec_cmd"),
    "world_start": ("mlog_world_write", "start"),
    "world_scene": ("mlog_world_write", "scene"),
    "world_reset": ("mlog_world_write", "reset"),
    "world_load": ("mlog_world_write", "load"),
    "world_switch_map": ("mlog_world_write", "switch_map"),

    # Internal Ops (not in public TOOLS_V2)
    "mlog_task": ("mlog_ops", "task"),
    "mlog_experiment": ("mlog_ops", "experiment"),
    "mlog_observe": ("mlog_ops", "observe"),
}

ACTION_FIELD_MAP: dict[str, tuple[str | None, str | None]] = {
    "mlog_kb": ("kind", "search"),
    "mlog_analyze": ("mode", "check"),
    "mlog_code": ("action", None),
    "mlog_sim": ("mode", "simulate"),
    "mlog_schem": ("mode", None),
    "mlog_sig_submit": (None, None),
    "mlog_world_read": ("target", "status"),
    "mlog_world_write": ("action", None),
    "mlog_ops": ("mode", None),
}


def is_v2_schema_enabled() -> bool:
    return os.environ.get("MLOG_MCP_SCHEMA_VERSION", "v2").strip().lower() == "v2"


def select_tools_catalog(v1_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return TOOLS_V2 when schema v2 is active, else the legacy v1 catalog."""
    return list(TOOLS_V2) if is_v2_schema_enabled() else list(v1_tools)


def _resolve_resource_class(tool: str, sub_action: str | None) -> str:
    if tool == "mlog_kb":
        return "kb"
    if tool == "mlog_sim":
        return "sim_slot"
    if tool == "mlog_code" and sub_action == "compile":
        return "jvm_compile"
    if tool == "mlog_world_read":
        return "world_ro"
    if tool == "mlog_world_write":
        return "world_rw"
    return "cpu_light"


def normalize_tool_call(name: str, raw_args: dict[str, Any] | None) -> NormalizedCall:
    """Resolve legacy v1 tool names or v2 tools into (canonical_tool, sub_action, business_args).

    Routing selectors are stripped from ``business_args`` so domain parameters (such as
    ``action="list"`` on ``mlog_task`` or ``action="rollback"`` on ``mlog_revision``)
    are never clobbered or rejected as conflicts. Explicit conflicting routing selectors
    passed to a V1 alias raise ``ValueError``.
    """
    if raw_args is not None and not isinstance(raw_args, dict):
        raise ValueError("Tool arguments must be an object.")
    args = dict(raw_args or {})
    legacy_name: str | None = None

    if name in LEGACY_TOOL_ALIASES:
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
        if name in ("mindcode_compile", "mlog_compile") and "source_map" in args:
            if "map" in args and args["map"] is not None and bool(args["map"]) != bool(args["source_map"]):
                raise ValueError("Conflicting 'map' and 'source_map' arguments.")
            args.setdefault("map", bool(args.pop("source_map")))
        if name in ("mlog_schem_decode", "mlog_schem_encode") and "schematic" in args:
            if "blueprint_code" in args and args["blueprint_code"] is not None and args["blueprint_code"] != args["schematic"]:
                raise ValueError("Conflicting 'schematic' and 'blueprint_code' arguments.")
            args.setdefault("blueprint_code", args.pop("schematic"))
    else:
        canonical_tool = name
        routing_key, default_val = ACTION_FIELD_MAP.get(canonical_tool, (None, None))
        if canonical_tool == "mlog_kb" and args.get("action") == "read" and "kind" not in args:
            sub_action = "read"
        elif routing_key:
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

    return NormalizedCall(
        canonical_tool=canonical_tool,
        sub_action=sub_action,
        arguments=args,
        legacy_name=legacy_name,
        resource_class=_resolve_resource_class(canonical_tool, sub_action),
    )


def normalize_profile_acl(profile: dict[str, Any]) -> dict[str, Any]:
    """Fold legacy v1 tool allowlists in users.json into canonical v2 tool + sub-action ACLs."""
    raw_tools = profile.get("tools", [])
    repo_code = bool(profile.get("repo_code", False))

    canonical_tools: set[str] = set()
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
        else:
            canonical_tools.add(entry)
            action_allowlist.setdefault(entry, None)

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


def _resolve_mlog_fn(mlog_module: Any, handler_key: str, attr_name: str) -> Callable[..., Any]:
    """Resolve handler supporting both patch.dict(HANDLERS, ...) and patch.object(mlog_mcp, ...)."""
    handlers = getattr(mlog_module, "HANDLERS", {})
    attr_fn = getattr(mlog_module, attr_name, None)
    dict_fn = handlers.get(handler_key) if isinstance(handlers, dict) else None

    if attr_fn is not None and dict_fn is not None and attr_fn is not dict_fn:
        if getattr(attr_fn, "_mock_name", None) is not None or hasattr(attr_fn, "assert_called"):
            return attr_fn
        if getattr(dict_fn, "_mock_name", None) is not None or hasattr(dict_fn, "assert_called"):
            return dict_fn
        return attr_fn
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
    """Normalize and execute any v2 tool or v1 alias using live module handlers.

    Returns ``(handled, result)``. Raises ``ValueError`` for invalid/conflicting
    routing arguments so callers can surface protocol errors consistently.
    """
    call = normalize_tool_call(name, raw_args)
    tool = call.canonical_tool
    args = call.arguments

    if tool not in V2_CANONICAL_TOOLS:
        return False, None

    if tool == "mlog_kb":
        kind = call.sub_action or "search"
        if kind == "artifact":
            return True, _resolve_mlog_fn(mlog_module, "mlog_fetch", "tool_fetch")(args)
        if kind == "fidelity":
            return True, _resolve_mlog_fn(mlog_module, "mlog_fidelity", "tool_fidelity")(args)
        kb_fn = _resolve_mlog_fn(mlog_module, "mlog_kb", "tool_kb")
        if kind == "read" or args.get("action") == "read":
            forwarded = dict(args)
            forwarded["action"] = "read"
            return True, kb_fn(forwarded)
        forwarded = dict(args)
        forwarded.setdefault("action", "search")
        if kind in ("search", "data", "source", "context"):
            forwarded["kind"] = "knowledge"
        else:
            forwarded["kind"] = kind
        return True, kb_fn(forwarded)

    if tool == "mlog_analyze":
        mode = call.sub_action or "check"
        if mode == "doctor":
            return True, _resolve_mlog_fn(mlog_module, "mlog_doctor", "tool_doctor")(args)
        if mode == "check":
            return True, _resolve_mlog_fn(mlog_module, "mlog_check", "tool_check")(args)
        if mode == "ir":
            return True, _resolve_mlog_fn(mlog_module, "mlog_ir", "tool_ir")(args)
        if mode == "values":
            return True, _resolve_mlog_fn(mlog_module, "mlog_values", "tool_values")(args)
        if mode == "diff":
            return True, _resolve_mlog_fn(mlog_module, "mlog_diff", "tool_diff")(args)
        if mode == "full":
            return True, {
                "check": _resolve_mlog_fn(mlog_module, "mlog_check", "tool_check")(args),
                "ir": _resolve_mlog_fn(mlog_module, "mlog_ir", "tool_ir")(args),
                "values": _resolve_mlog_fn(mlog_module, "mlog_values", "tool_values")(args),
            }
        raise ValueError(f"Unsupported mlog_analyze mode: {mode!r}")

    if tool == "mlog_code":
        action = call.sub_action
        if action == "generate":
            return True, _resolve_mlog_fn(mlog_module, "mlog_gen", "tool_gen")(args)
        if action == "modify":
            modify_fn = getattr(mlog_module, "tool_modify", None) or _resolve_mlog_fn(mlog_module, "mlog_inject", "tool_inject")
            return True, modify_fn(args)
        if action == "compile":
            return True, _resolve_mlog_fn(mlog_module, "mindcode_compile", "tool_mindcode_compile")(args)
        raise ValueError(f"Unsupported mlog_code action: {action!r}")

    if tool == "mlog_sim":
        mode = call.sub_action or "simulate"
        if mode == "validate":
            return True, _resolve_mlog_fn(mlog_module, "mlog_validate", "tool_mlog_validate")(args)
        if mode == "trace":
            return True, _resolve_mlog_fn(mlog_module, "mlog_trace", "tool_trace")(args)
        if mode == "explore":
            return True, _resolve_mlog_fn(mlog_module, "mlog_explore", "tool_explore")(args)
        if mode == "scenario":
            return True, _resolve_mlog_fn(mlog_module, "scenario_run", "tool_scenario_run")(args)
        if mode == "simulate":
            sim_fn = _resolve_mlog_fn(mlog_module, "mlog_sim", "tool_sim")
            if images is not None and _accepts_kwarg(sim_fn, "images"):
                return True, sim_fn(args, images=images)
            return True, sim_fn(args)
        raise ValueError(f"Unsupported mlog_sim mode: {mode!r}")

    if tool == "mlog_schem":
        action = call.sub_action
        if action in ("decode", "inspect"):
            return True, _resolve_mlog_fn(mlog_module, "mlog_extract", "tool_extract")(args)
        if action == "encode":
            return True, _resolve_mlog_fn(mlog_module, "mlog_inject", "tool_inject")(args)
        if action == "revision":
            return True, _resolve_mlog_fn(mlog_module, "mlog_revision", "tool_revision")(args)
        if action == "marker_svg":
            return True, _resolve_mlog_fn(mlog_module, "marker_from_svg", "tool_marker_from_svg")(args)
        raise ValueError(f"Unsupported mlog_schem mode: {action!r}")

    if tool == "mlog_sig_submit":
        handlers = getattr(mlog_module, "HANDLERS", {})
        sig_fn = (
            (handlers.get("mlog_sig_submit") if isinstance(handlers, dict) else None)
            or (handlers.get("mlog_signature_submit") if isinstance(handlers, dict) else None)
            or getattr(mlog_module, "tool_sig_submit", None)
            or getattr(mlog_module, "tool_signature_submit", None)
        )
        if sig_fn is None:
            raise ValueError(f"unknown tool {name}")
        return True, sig_fn(args)

    if tool == "mlog_world_read":
        if world_adapter is None:
            raise RuntimeError("World tools are unavailable on this transport")
        target = call.sub_action or "status"
        mapping = {
            "status": "world_status",
            "processors": "world_inspect",
            "blocks": "world_blocks",
            "units": "world_units",
            "players": "world_players",
            "maps": "world_maps",
            "schematics": "world_schematics",
            "cache_stats": "world_cache_stats",
        }
        world_tool = mapping.get(target)
        if not world_tool:
            raise ValueError(f"Unsupported mlog_world_read target: {target!r}")
        return True, world_adapter(world_tool)(args)

    if tool == "mlog_world_write":
        if world_adapter is None:
            raise RuntimeError("World tools are unavailable on this transport")
        action = call.sub_action
        mapping = {
            "patch_logic": "world_edit",
            "deploy_schem": "world_schematic",
            "exec_cmd": "world_exec",
            "start": "world_start",
            "scene": "world_scene",
            "reset": "world_reset",
            "load": "world_load",
            "switch_map": "world_switch_map",
        }
        world_tool = mapping.get(action or "")
        if not world_tool:
            raise ValueError(f"Unsupported mlog_world_write action: {action!r}")
        return True, world_adapter(world_tool)(args)

    if tool == "mlog_ops":
        action = call.sub_action
        if action == "task":
            return True, _resolve_mlog_fn(mlog_module, "mlog_task", "tool_task")(args)
        if action == "experiment":
            return True, _resolve_mlog_fn(mlog_module, "mlog_explore", "tool_explore")(args)
        if action == "observe":
            return True, _resolve_mlog_fn(mlog_module, "mlog_observe", "tool_observe")(args)
        raise ValueError(f"Unsupported mlog_ops mode: {action!r}")

    return False, None


def build_v2_handlers(
    *,
    kb_handler: Callable[[dict[str, Any]], Any],
    fetch_handler: Callable[[dict[str, Any]], Any],
    fidelity_handler: Callable[[dict[str, Any]], Any] | None = None,
    doctor_handler: Callable[[dict[str, Any]], Any] | None = None,
    check_handler: Callable[[dict[str, Any]], Any],
    ir_handler: Callable[[dict[str, Any]], Any],
    values_handler: Callable[[dict[str, Any]], Any],
    diff_handler: Callable[[dict[str, Any]], Any] | None = None,
    gen_handler: Callable[[dict[str, Any]], Any],
    modify_handler: Callable[[dict[str, Any]], Any],
    compile_handler: Callable[[dict[str, Any]], Any],
    sim_handler: Callable[[dict[str, Any]], Any],
    validate_handler: Callable[[dict[str, Any]], Any],
    trace_handler: Callable[[dict[str, Any]], Any] | None = None,
    explore_handler: Callable[[dict[str, Any]], Any] | None = None,
    scenario_handler: Callable[[dict[str, Any]], Any] | None = None,
    schem_decode_handler: Callable[[dict[str, Any]], Any],
    schem_encode_handler: Callable[[dict[str, Any]], Any],
    revision_handler: Callable[[dict[str, Any]], Any] | None = None,
    marker_svg_handler: Callable[[dict[str, Any]], Any] | None = None,
    sig_submit_handler: Callable[[dict[str, Any]], Any],
    world_handlers: dict[str, Callable[[dict[str, Any]], Any]],
    ops_handlers: dict[str, Callable[[dict[str, Any]], Any]],
) -> dict[str, Callable[[dict[str, Any]], Any]]:
    """Wire canonical v2 tools directly onto explicit domain callables."""

    def handle_kb(args: dict[str, Any]) -> Any:
        call = normalize_tool_call("mlog_kb", args)
        kind = call.sub_action or "search"
        clean = call.arguments
        if kind == "artifact":
            return fetch_handler(clean)
        if kind == "fidelity" and fidelity_handler is not None:
            return fidelity_handler(clean)
        if kind == "read" or clean.get("action") == "read":
            forwarded = dict(clean)
            forwarded["action"] = "read"
            return kb_handler(forwarded)
        forwarded = dict(clean)
        forwarded.setdefault("action", "search")
        forwarded["kind"] = "knowledge" if kind in ("search", "data", "source", "context") else kind
        return kb_handler(forwarded)

    def handle_analyze(args: dict[str, Any]) -> Any:
        call = normalize_tool_call("mlog_analyze", args)
        mode = call.sub_action or "check"
        clean = call.arguments
        if mode == "doctor" and doctor_handler is not None:
            return doctor_handler(clean)
        if mode == "check":
            return check_handler(clean)
        if mode == "ir":
            return ir_handler(clean)
        if mode == "values":
            return values_handler(clean)
        if mode == "diff" and diff_handler is not None:
            return diff_handler(clean)
        if mode == "full":
            return {
                "check": check_handler(clean),
                "ir": ir_handler(clean),
                "values": values_handler(clean),
            }
        raise ValueError(f"Unsupported mlog_analyze mode: {mode!r}")

    def handle_code(args: dict[str, Any]) -> Any:
        call = normalize_tool_call("mlog_code", args)
        action = call.sub_action
        clean = call.arguments
        if action == "generate":
            return gen_handler(clean)
        if action == "modify":
            return modify_handler(clean)
        if action == "compile":
            return compile_handler(clean)
        raise ValueError(f"Unsupported mlog_code action: {action!r}")

    def handle_sim(args: dict[str, Any], *, images: list[dict[str, Any]] | None = None) -> Any:
        call = normalize_tool_call("mlog_sim", args)
        mode = call.sub_action or "simulate"
        clean = call.arguments
        if mode == "validate":
            return validate_handler(clean)
        if mode == "simulate":
            if images is not None and _accepts_kwarg(sim_handler, "images"):
                return sim_handler(clean, images=images)
            return sim_handler(clean)
        if mode == "trace" and trace_handler is not None:
            return trace_handler(clean)
        if mode == "explore" and explore_handler is not None:
            return explore_handler(clean)
        if mode == "scenario" and scenario_handler is not None:
            return scenario_handler(clean)
        raise ValueError(f"Unsupported mlog_sim mode: {mode!r}")

    def handle_schem(args: dict[str, Any]) -> Any:
        call = normalize_tool_call("mlog_schem", args)
        action = call.sub_action
        clean = call.arguments
        if action in ("decode", "inspect"):
            return schem_decode_handler(clean)
        if action == "encode":
            return schem_encode_handler(clean)
        if action == "revision" and revision_handler is not None:
            return revision_handler(clean)
        if action == "marker_svg" and marker_svg_handler is not None:
            return marker_svg_handler(clean)
        raise ValueError(f"Unsupported mlog_schem mode: {action!r}")

    def handle_world_read(args: dict[str, Any]) -> Any:
        call = normalize_tool_call("mlog_world_read", args)
        target = call.sub_action or "status"
        fn = world_handlers.get(f"read:{target}")
        if not fn:
            raise ValueError(f"Unsupported mlog_world_read target: {target!r}")
        return fn(call.arguments)

    def handle_world_write(args: dict[str, Any]) -> Any:
        call = normalize_tool_call("mlog_world_write", args)
        action = call.sub_action
        fn = world_handlers.get(f"write:{action}")
        if not fn:
            raise ValueError(f"Unsupported mlog_world_write action: {action!r}")
        return fn(call.arguments)

    def handle_ops(args: dict[str, Any]) -> Any:
        call = normalize_tool_call("mlog_ops", args)
        action = call.sub_action
        fn = ops_handlers.get(action or "")
        if not fn:
            raise ValueError(f"Unsupported mlog_ops mode: {action!r}")
        return fn(call.arguments)

    return {
        "mlog_kb": handle_kb,
        "mlog_analyze": handle_analyze,
        "mlog_code": handle_code,
        "mlog_sim": handle_sim,
        "mlog_schem": handle_schem,
        "mlog_sig_submit": sig_submit_handler,
        "mlog_world_read": handle_world_read,
        "mlog_world_write": handle_world_write,
        "mlog_ops": handle_ops,
    }
