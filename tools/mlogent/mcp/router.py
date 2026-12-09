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
            "source anchors, or cached artifact references. Supports compact Search -> Read "
            "with hash-bound evidence references. kind=code searches tracked Python AST symbols "
            "only and requires the repo_code profile permission (false by default for readers)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["search", "read"],
                    "default": "search",
                    "description": "Legacy/compact mode selector ('search' or 'read').",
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
            "returning processor outputs, instruction traces, and assertion verdicts."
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
            "or encode/inject/rollback a verified .msch schematic."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["decode", "encode", "inspect", "revision"],
                    "description": "'decode' (msch -> JSON + mlog), 'encode' (inject/build -> Base64 msch), 'inspect' (inventory), 'revision' (show/rollback).",
                },
                "blueprint_code": {"type": "string", "description": "Base64-encoded .msch string."},
                "schematic": {"type": "string", "description": "Alias for blueprint_code."},
                "mlog": {"type": "string", "description": "Inline mlog code."},
                "path": {"type": "string", "description": "Workspace-relative .msch, .mlog, or layout JSON path."},
                "index": {"type": "integer", "minimum": 0},
                "all": {"type": "boolean", "default": False},
                "format": {"type": "string", "enum": ["mlog", "mindcode"], "default": "mlog"},
                "author": {"type": "string"},
                "allow_unsigned": {"type": "boolean", "default": False},
                "preview": {"type": "boolean", "default": False},
                "expected_sha256": {"type": "string"},
                "revision": {"type": "string"},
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
            "processor code/variables, blocks, units, players, or loaded map metadata."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "enum": ["status", "processors", "blocks", "units", "players", "maps", "schematics"],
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
                    "enum": ["patch_logic", "deploy_schem", "exec_cmd", "rollback", "lifecycle"],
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
    # 1. Knowledge, Artifacts & Fidelity
    "mlog_fetch": ("mlog_kb", {"kind": "artifact"}),
    "mlog_fidelity": ("mlog_kb", {"kind": "fidelity"}),

    # 2. Static Analysis & Doctor
    "mlog_doctor": ("mlog_analyze", {"mode": "doctor"}),
    "mlog_check": ("mlog_analyze", {"mode": "check"}),
    "mlog_ir": ("mlog_analyze", {"mode": "ir"}),
    "mlog_values": ("mlog_analyze", {"mode": "values"}),
    "mlog_diff": ("mlog_analyze", {"mode": "diff"}),

    # 3. Code Generation / Modification / Compilation
    "mlog_gen": ("mlog_code", {"action": "generate"}),
    "mlog_modify": ("mlog_code", {"action": "modify"}),
    "mindcode_compile": ("mlog_code", {"action": "compile"}),
    "mlog_compile": ("mlog_code", {"action": "compile"}),

    # 4. Simulation, Validation, Trace & Exploration
    "mlog_validate": ("mlog_sim", {"mode": "validate"}),
    "mlog_trace": ("mlog_sim", {"mode": "trace"}),
    "mlog_explore": ("mlog_sim", {"mode": "explore"}),
    "scenario_run": ("mlog_sim", {"mode": "scenario"}),

    # 5. Schematics & Revisions
    "mlog_extract": ("mlog_schem", {"action": "decode"}),
    "mlog_schem_decode": ("mlog_schem", {"action": "decode"}),
    "mlog_inject": ("mlog_schem", {"action": "encode"}),
    "mlog_schem_encode": ("mlog_schem", {"action": "encode"}),
    "mlog_pack": ("mlog_schem", {"action": "encode"}),
    "marker_from_svg": ("mlog_schem", {"action": "encode"}),
    "mlog_revision": ("mlog_schem", {"action": "revision"}),

    # 6. Signature Submission
    "mlog_signature_submit": ("mlog_sig_submit", {}),

    # 7. World Read
    "world_status": ("mlog_world_read", {"target": "status"}),
    "mlog_world_status": ("mlog_world_read", {"target": "status"}),
    "world_inspect": ("mlog_world_read", {"target": "processors"}),
    "mlog_world_inspect": ("mlog_world_read", {"target": "processors"}),
    "world_players": ("mlog_world_read", {"target": "players"}),
    "world_maps": ("mlog_world_read", {"target": "maps"}),
    "world_schematics": ("mlog_world_read", {"target": "schematics"}),
    "world_dashboard": ("mlog_world_read", {"target": "status"}),

    # 8. World Write
    "world_edit": ("mlog_world_write", {"action": "patch_logic"}),
    "mlog_world_edit": ("mlog_world_write", {"action": "patch_logic"}),
    "world_exec": ("mlog_world_write", {"action": "exec_cmd"}),
    "mlog_world_exec": ("mlog_world_write", {"action": "exec_cmd"}),
    "world_schematic": ("mlog_world_write", {"action": "deploy_schem"}),
    "world_start": ("mlog_world_write", {"action": "lifecycle"}),
    "world_scene": ("mlog_world_write", {"action": "lifecycle"}),
    "world_reset": ("mlog_world_write", {"action": "lifecycle"}),
    "world_load": ("mlog_world_write", {"action": "lifecycle"}),
    "world_switch_map": ("mlog_world_write", {"action": "lifecycle"}),

    # Internal Ops (not in public TOOLS_V2)
    "mlog_task": ("mlog_ops", {"action": "task"}),
    "mlog_experiment": ("mlog_ops", {"action": "experiment"}),
    "mlog_observe": ("mlog_ops", {"action": "observe"}),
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
            args["source_map"] = bool(args["map"])
        if name in ("mlog_schem_decode", "mlog_schem_encode") and "schematic" in args and "blueprint_code" not in args:
            args["blueprint_code"] = args["schematic"]
        for k, v in injected.items():
            args.setdefault(k, v)
    else:
        canonical_tool = name
        if canonical_tool == "mlog_code" and "source_map" in args and "map" not in args:
            args["map"] = bool(args["source_map"])
        if canonical_tool == "mlog_schem" and "schematic" in args and "blueprint_code" not in args:
            args["blueprint_code"] = args["schematic"]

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
        if entry == "*":
            canonical_tools.add("*")
            continue
        if entry in LEGACY_TOOL_ALIASES:
            v2_tool, injected = LEGACY_TOOL_ALIASES[entry]
            canonical_tools.add(v2_tool)
            action_key, _ = ACTION_FIELD_MAP.get(v2_tool, (None, None))
            if action_key and action_key in injected:
                if v2_tool not in action_allowlist:
                    action_allowlist[v2_tool] = set()
                existing = action_allowlist[v2_tool]
                if existing is not None:
                    existing.add(injected[action_key])
                    if v2_tool == "mlog_kb" and injected[action_key] == "search":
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
    sig_submit_handler: Callable[[dict[str, Any]], Any],
    world_handlers: dict[str, Callable[[dict[str, Any]], Any]],
    ops_handlers: dict[str, Callable[[dict[str, Any]], Any]],
) -> dict[str, Callable[[dict[str, Any]], Any]]:
    """Wire canonical v2 tools directly onto existing domain implementations."""

    def handle_kb(args: dict[str, Any]) -> Any:
        kind = args.get("kind", "search")
        if kind == "artifact":
            return fetch_handler(args)
        if kind == "fidelity" and fidelity_handler is not None:
            return fidelity_handler(args)
        forwarded = dict(args)
        if kind == "read":
            forwarded["action"] = "read"
            forwarded.pop("kind", None)
        elif kind in ("search", "data", "source", "context"):
            forwarded["action"] = "search"
            forwarded["kind"] = "knowledge"
        return kb_handler(forwarded)

    def handle_analyze(args: dict[str, Any]) -> Any:
        mode = args.get("mode", "check")
        if mode == "doctor" and doctor_handler is not None:
            return doctor_handler(args)
        if mode == "check":
            return check_handler(args)
        if mode == "ir":
            return ir_handler(args)
        if mode == "values":
            return values_handler(args)
        if mode == "diff" and diff_handler is not None:
            return diff_handler(args)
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
        if mode == "trace" and trace_handler is not None:
            return trace_handler(args)
        if mode == "explore" and explore_handler is not None:
            return explore_handler(args)
        if mode == "scenario" and scenario_handler is not None:
            return scenario_handler(args)
        raise ValueError(f"Unsupported mlog_sim mode: {mode!r}")

    def handle_schem(args: dict[str, Any]) -> Any:
        action = args.get("action")
        if action in ("decode", "inspect"):
            return schem_decode_handler(args)
        if action == "encode":
            return schem_encode_handler(args)
        if action == "revision" and revision_handler is not None:
            return revision_handler(args)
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
