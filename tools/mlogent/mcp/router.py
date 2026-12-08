"""tools/mlogent/mcp/router.py -- Consolidated 8-tool MCP v2 surface and v1 compatibility router."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


TOOLS_V2: list[dict[str, Any]] = [
    {
        "name": "mlog_kb",
        "description": (
            "Query Mindustry v160 knowledge articles, structured entity tables "
            "(blocks, units, turrets, bullets, items, liquids, status, rules, formulas), "
            "source anchors, or cached artifact references."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["search", "read", "data", "code", "source", "context", "artifact"],
                    "default": "search",
                    "description": (
                        "Operation mode: 'search' (BM25/hybrid KB search), 'read' (read article/evidence lines), "
                        "'data' (exact lookup in 00-data/*.json tables), 'code' (repo code search, requires repo_code ACL), "
                        "'source' (game source anchor lookup), 'context' (topic bundle), 'artifact' (fetch stashed ref)."
                    ),
                },
                "query": {"type": "string", "description": "Search query, entity ID, or topic expression."},
                "path": {"type": "string", "description": "Relative knowledge path (for kind='read') or table name (for kind='data')."},
                "evidence_ref": {"type": "string", "description": "Opaque evidence reference returned by a prior search."},
                "ref": {"type": "string", "description": "Artifact reference ID (for kind='artifact')."},
                "start_line": {"type": "integer", "minimum": 1, "description": "1-based start line for paginated read."},
                "max_lines": {"type": "integer", "minimum": 1, "maximum": 400, "default": 120},
                "k": {"type": "integer", "minimum": 1, "maximum": 20, "default": 6},
                "domain": {"type": "string", "description": "Optional domain filter (e.g. '06-mlog', '00-data')."},
                "version": {"type": "string", "default": "v160"},
                "rerank": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_analyze",
        "description": (
            "Static analysis for Mindustry Logic (.mlog or every processor inside a .msch schematic): "
            "syntax/type/limit diagnostics, IR dump, or static value/constant propagation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["check", "ir", "values", "full"],
                    "default": "check",
                    "description": "'check' (lint & rules), 'ir' (control-flow IR), 'values' (constant/domain propagation), 'full' (all).",
                },
                "source": {"type": "string", "description": "Inline mlog source text or Base64 .msch string."},
                "path": {"type": "string", "description": "Workspace-relative .mlog or .msch file path."},
                "level": {"type": "string", "enum": ["error", "warn", "info"], "default": "warn"},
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
                "path": {"type": "string", "description": "Workspace-relative input file path."},
                "template": {"type": "string", "description": "Template ID or structured generation spec (for generate)."},
                "edits": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Structured edit operations (for modify).",
                },
                "params": {"type": "object", "description": "Key-value parameters for template generation or compiler flags."},
                "optimize": {"type": "boolean", "default": True, "description": "Enable Mindcode optimizer (for compile)."},
                "source_map": {"type": "boolean", "default": False, "description": "Emit Mindcode-to-mlog line mapping."},
                "verify": {"type": "boolean", "default": True, "description": "Run static mlog_check on output."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_sim",
        "description": (
            "Run deterministic headless Mindustry v160 simulation on mlog, Mindcode, or a scenario, "
            "returning processor outputs, traces, and assertion verdicts."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["simulate", "validate"],
                    "default": "simulate",
                    "description": "'simulate' (raw execution & trace) or 'validate' (compile + run + assertion envelope).",
                },
                "source": {"type": "string", "description": "Inline mlog, Mindcode, or .msch Base64."},
                "path": {"type": "string", "description": "Workspace-relative .mlog, .mnd, .msch, or scenario JSON path."},
                "scenario": {"type": "object", "description": "Inline Scenario v2 definition (blocks, links, ticks, assertions)."},
                "ticks": {"type": "integer", "minimum": 1, "maximum": 3600, "default": 120},
                "instruction_trace": {"type": "boolean", "default": False},
                "expect": {"type": "object", "description": "Expected variable/block assertions for mode='validate'."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mlog_schem",
        "description": (
            "Decode a Mindustry .msch schematic (Base64 or file) into blocks, links, and processor code, "
            "or encode a structured layout back into a verified .msch schematic."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["decode", "encode", "inspect"],
                    "description": "'decode' (msch -> JSON + mlog), 'encode' (JSON + mlog -> Base64 msch), 'inspect' (summary & bounds).",
                },
                "schematic": {"type": "string", "description": "Base64-encoded .msch string (for decode/inspect)."},
                "path": {"type": "string", "description": "Workspace-relative .msch or layout JSON path."},
                "layout": {"type": "object", "description": "Schematic blocks, dimensions, and tags (for encode)."},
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
            "processor code/variables, blocks, units, or loaded map metadata."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "enum": ["status", "processors", "blocks", "units", "maps"],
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
            "(with automatic revision snapshot), place a schematic, or run an allowed console command."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["patch_logic", "deploy_schem", "exec_cmd", "rollback"],
                },
                "x": {"type": "integer", "description": "Target processor/anchor tile X."},
                "y": {"type": "integer", "description": "Target processor/anchor tile Y."},
                "code": {"type": "string", "description": "New mlog code (for patch_logic)."},
                "schematic": {"type": "string", "description": "Base64 .msch string (for deploy_schem)."},
                "command": {"type": "string", "description": "Allowlisted world command (for exec_cmd)."},
                "revision_id": {"type": "string", "description": "Revision UUID (for rollback)."},
                "dry_run": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
]


@dataclass(frozen=True)
class NormalizedCall:
    canonical_tool: str
    sub_action: str | None
    arguments: dict[str, Any]
    legacy_name: str | None
    resource_class: str


LEGACY_TOOL_ALIASES: dict[str, tuple[str, dict[str, Any]]] = {
    "mlog_fetch": ("mlog_kb", {"kind": "artifact"}),
    "mlog_check": ("mlog_analyze", {"mode": "check"}),
    "mlog_ir": ("mlog_analyze", {"mode": "ir"}),
    "mlog_values": ("mlog_analyze", {"mode": "values"}),
    "mlog_gen": ("mlog_code", {"action": "generate"}),
    "mlog_modify": ("mlog_code", {"action": "modify"}),
    "mindcode_compile": ("mlog_code", {"action": "compile"}),
    "mlog_compile": ("mlog_code", {"action": "compile"}),
    "mlog_validate": ("mlog_sim", {"mode": "validate"}),
    "mlog_schem_decode": ("mlog_schem", {"action": "decode"}),
    "mlog_schem_encode": ("mlog_schem", {"action": "encode"}),
    "mlog_pack": ("mlog_schem", {"action": "encode"}),
    "world_status": ("mlog_world_read", {"target": "status"}),
    "mlog_world_status": ("mlog_world_read", {"target": "status"}),
    "world_inspect": ("mlog_world_read", {"target": "processors"}),
    "mlog_world_inspect": ("mlog_world_read", {"target": "processors"}),
    "world_maps": ("mlog_world_read", {"target": "maps"}),
    "world_edit": ("mlog_world_write", {"action": "patch_logic"}),
    "mlog_world_edit": ("mlog_world_write", {"action": "patch_logic"}),
    "world_exec": ("mlog_world_write", {"action": "exec_cmd"}),
    "mlog_world_exec": ("mlog_world_write", {"action": "exec_cmd"}),
    "mlog_task": ("mlog_ops", {"action": "task"}),
    "mlog_experiment": ("mlog_ops", {"action": "experiment"}),
    "mlog_trace": ("mlog_ops", {"action": "trace"}),
}

ACTION_FIELD_MAP: dict[str, tuple[str | None, str | None]] = {
    "mlog_kb": ("kind", "search"),
    "mlog_analyze": ("mode", "check"),
    "mlog_code": ("action", None),
    "mlog_sim": ("mode", "simulate"),
    "mlog_schem": ("action", None),
    "mlog_sig_submit": (None, None),
    "mlog_world_read": ("target", "status"),
    "mlog_world_write": ("action", None),
    "mlog_ops": ("action", None),
}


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
    """Resolve legacy v1 tool names into canonical v2 tool + sub_action."""
    args = dict(raw_args or {})
    legacy_name: str | None = None

    if name in LEGACY_TOOL_ALIASES:
        legacy_name = name
        canonical_tool, injected = LEGACY_TOOL_ALIASES[name]
        if name in ("mindcode_compile", "mlog_compile") and "map" in args and "source_map" not in args:
            args["source_map"] = bool(args.pop("map"))
        for k, v in injected.items():
            args.setdefault(k, v)
    else:
        canonical_tool = name

    action_key, default_val = ACTION_FIELD_MAP.get(canonical_tool, (None, None))
    sub_action = args.get(action_key, default_val) if action_key else None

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
        if entry in LEGACY_TOOL_ALIASES:
            v2_tool, injected = LEGACY_TOOL_ALIASES[entry]
            canonical_tools.add(v2_tool)
            action_key, _ = ACTION_FIELD_MAP.get(v2_tool, (None, None))
            if action_key and action_key in injected:
                existing = action_allowlist.get(v2_tool)
                if existing is not None:
                    action_allowlist.setdefault(v2_tool, set()).add(injected[action_key])
            else:
                action_allowlist[v2_tool] = None
        else:
            canonical_tools.add(entry)
            action_allowlist.setdefault(entry, None)

    if "mlog_kb" in canonical_tools and not repo_code:
        kb_kinds = {"search", "read", "data", "source", "context", "artifact"}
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


def build_v2_handlers(
    *,
    kb_handler: Callable[[dict[str, Any]], Any],
    fetch_handler: Callable[[dict[str, Any]], Any],
    check_handler: Callable[[dict[str, Any]], Any],
    ir_handler: Callable[[dict[str, Any]], Any],
    values_handler: Callable[[dict[str, Any]], Any],
    gen_handler: Callable[[dict[str, Any]], Any],
    modify_handler: Callable[[dict[str, Any]], Any],
    compile_handler: Callable[[dict[str, Any]], Any],
    sim_handler: Callable[[dict[str, Any]], Any],
    validate_handler: Callable[[dict[str, Any]], Any],
    schem_decode_handler: Callable[[dict[str, Any]], Any],
    schem_encode_handler: Callable[[dict[str, Any]], Any],
    sig_submit_handler: Callable[[dict[str, Any]], Any],
    world_handlers: dict[str, Callable[[dict[str, Any]], Any]],
    ops_handlers: dict[str, Callable[[dict[str, Any]], Any]],
) -> dict[str, Callable[[dict[str, Any]], Any]]:
    """Wire canonical v2 tools directly onto existing domain implementations."""

    def handle_kb(args: dict[str, Any]) -> Any:
        if args.get("kind", "search") == "artifact":
            return fetch_handler(args)
        return kb_handler(args)

    def handle_analyze(args: dict[str, Any]) -> Any:
        mode = args.get("mode", "check")
        if mode == "check":
            return check_handler(args)
        if mode == "ir":
            return ir_handler(args)
        if mode == "values":
            return values_handler(args)
        if mode == "full":
            return {
                "check": check_handler(args),
                "ir": ir_handler(args),
                "values": values_handler(args),
            }
        raise ValueError(f"Unsupported mlog_analyze mode: {mode!r}")

    def handle_code(args: dict[str, Any]) -> Any:
        action = args.get("action")
        if action == "generate":
            return gen_handler(args)
        if action == "modify":
            return modify_handler(args)
        if action == "compile":
            return compile_handler(args)
        raise ValueError(f"Unsupported mlog_code action: {action!r}")

    def handle_sim(args: dict[str, Any]) -> Any:
        mode = args.get("mode", "simulate")
        if mode == "validate":
            return validate_handler(args)
        if mode == "simulate":
            return sim_handler(args)
        raise ValueError(f"Unsupported mlog_sim mode: {mode!r}")

    def handle_schem(args: dict[str, Any]) -> Any:
        action = args.get("action")
        if action in ("decode", "inspect"):
            return schem_decode_handler(args)
        if action == "encode":
            return schem_encode_handler(args)
        raise ValueError(f"Unsupported mlog_schem action: {action!r}")

    def handle_world_read(args: dict[str, Any]) -> Any:
        target = args.get("target", "status")
        fn = world_handlers.get(f"read:{target}")
        if not fn:
            raise ValueError(f"Unsupported mlog_world_read target: {target!r}")
        return fn(args)

    def handle_world_write(args: dict[str, Any]) -> Any:
        action = args.get("action")
        fn = world_handlers.get(f"write:{action}")
        if not fn:
            raise ValueError(f"Unsupported mlog_world_write action: {action!r}")
        return fn(args)

    def handle_ops(args: dict[str, Any]) -> Any:
        action = args.get("action")
        fn = ops_handlers.get(action or "")
        if not fn:
            raise ValueError(f"Unsupported mlog_ops action: {action!r}")
        return fn(args)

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
