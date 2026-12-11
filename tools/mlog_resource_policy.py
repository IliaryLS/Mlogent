"""Resource admission for the public Mlogent HTTP service."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from mlogent.mcp.router import normalize_tool_call  # noqa: E402

LIGHT = frozenset({
    "mlog_doctor", "mlog_kb", "mlog_fetch", "mlog_fidelity",
    "world_status", "world_players", "world_maps", "world_schematics",
    "world_dashboard", "mlog_world_read",
})
HEAVY = frozenset({
    "mindcode_compile", "mlog_sim", "mlog_trace", "mlog_diff", "mlog_explore",
    "mlog_validate", "scenario_run", "world_start", "world_scene",
    "world_reset", "world_load", "world_switch_map", "world_schematic",
})
MAX_BYTES = {"light": 128 * 1024, "bounded": 2 * 1024 * 1024,
             "heavy": 512 * 1024}
HEAVY_LIMITS = {"ticks": 1800, "steps": 50_000}


def category(name, arguments=None):
    try:
        call = normalize_tool_call(name, arguments if isinstance(arguments, dict) else {})
    except ValueError:
        return "bounded"
    if call.canonical_tool == "mlog_sim":
        if call.sub_action == "validate" and not (call.arguments.get("ticks") or call.arguments.get("steps")):
            return "bounded"
        return "heavy"
    if call.canonical_tool == "mlog_code" and call.sub_action == "compile":
        return "heavy"
    if call.canonical_tool == "mlog_analyze" and call.sub_action == "diff":
        return "heavy"
    if call.canonical_tool == "mlog_world_write" and call.sub_action in (
        "deploy_schem",
        "start",
        "scene",
        "reset",
        "load",
        "switch_map",
    ):
        return "heavy"
    if call.canonical_tool in ("mlog_kb", "mlog_world_read"):
        return "light"
    if name in HEAVY:
        return "heavy"
    if name in LIGHT:
        return "light"
    return "bounded"


def refusal(name, arguments):
    try:
        call = normalize_tool_call(name, arguments if isinstance(arguments, dict) else {})
    except ValueError as exc:
        return str(exc)
    norm_args = call.arguments
    # Resource classification needs the original routing selector (mode/action).
    # Passing normalized business args here turns e.g. V2 mlog_analyze(mode=diff)
    # into the default lightweight check operation and weakens its input ceiling.
    tier = category(name, arguments)
    size = len(json.dumps(arguments, ensure_ascii=True, separators=(",", ":")))
    if size > MAX_BYTES[tier]:
        return "Tool arguments exceed the {} KiB limit.".format(MAX_BYTES[tier] // 1024)
    if tier == "heavy":
        for field, limit in HEAVY_LIMITS.items():
            if field in norm_args and (type(norm_args[field]) is not int
                                       or not 1 <= norm_args[field] <= limit):
                return "{} must be an integer between 1 and {}.".format(field, limit)
    if (name == "mlog_explore" or (call.canonical_tool == "mlog_sim" and call.sub_action == "explore")) and "limit" in norm_args:
        limit = norm_args["limit"]
        if type(limit) is not int or not 1 <= limit <= 8:
            return "Exploration limit must be an integer between 1 and 8."
    if call.canonical_tool == "mlog_sim" and call.sub_action == "simulate":
        scene_json = norm_args.get("scene_json")
        if isinstance(scene_json, str):
            try:
                json.loads(scene_json)
            except (TypeError, ValueError):
                return "scene_json must contain inline JSON data, not a file path."
    if call.canonical_tool == "mlog_sim" and "rt" in norm_args:
        pace = norm_args["rt"]
        ticks = norm_args.get("ticks", norm_args.get("steps", 60))
        if type(pace) not in (int, float) or not 0.01 <= pace <= 100 or ticks > 1200 * pace:
            return "Realtime simulation must fit within 20 seconds of pacing."
    return None
