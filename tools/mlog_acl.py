"""Per-principal permissions, rate limits and the shared password table.

One password per person; each maps to a profile that decides which tools the
token may call.  Kept out of mlog_oauth.py so the password table can grow
without touching the OAuth state machine.
"""
import hashlib
import hmac
import json
import os
import secrets
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from mlogent.mcp.router import (  # noqa: E402
    ACTION_FIELD_MAP,
    LEGACY_TOOL_ALIASES,
    normalize_profile_acl,
    normalize_tool_call,
)

USERS_FILE = os.environ.get("MLOG_USERS_FILE", "/etc/mlogent/users.json")

DEFAULT_PROFILES = {
    "reader": {
        "label": "只读",
        "rpm": 30,
        "repo_code": False,
        # Reader's knowledge surface is intentionally limited to the curated
        # corpus. Structured data/source/artifact routes require explicit ACL.
        "tool_actions": {"mlog_kb": ["knowledge", "all"]},
        "tools": ["mlog_doctor", "mlog_check", "mlog_ir", "mlog_values",
                  "mlog_kb", "mlog_fidelity", "mlog_fetch"],
    },
    "runner": {"label": "全权", "rpm": 120, "repo_code": True, "tools": ["*"]},
}

_LOCK = threading.Lock()
_PASSWORD_LOCK = threading.RLock()
_BUCKETS = {}
PASSWORD_SCHEME = "pbkdf2_sha256"
PASSWORD_ITERATIONS = 600_000

WORK_TOOLS = frozenset({
    "mlog_gen", "mlog_inject", "mlog_sim",
    "mlog_code", "mlog_schem",
})

# Canonical (canonical_tool, sub_action) -> allowed business argument keys for the 'reader' profile.
# Both V1 aliases and V2 consolidated calls normalize to these pairs before enforcement.
V2_READER_FIELDS: dict[tuple[str, str | None], tuple[str, ...]] = {
    ("mlog_analyze", "doctor"): (),
    ("mlog_analyze", "check"): ("path", "level", "limit", "cost"),
    ("mlog_analyze", "ir"): ("path",),
    ("mlog_analyze", "values"): ("path",),
    ("mlog_schem", "decode"): ("blueprint_code", "mlog", "index", "all", "format"),
    ("mlog_schem", "inspect"): ("blueprint_code", "mlog", "index", "all", "format"),
    ("mlog_schem", "encode"): ("blueprint_code", "index", "mlog", "author", "allow_unsigned",
                               "preview", "expected_sha256"),
    ("mlog_schem", "revision"): ("revision", "action", "blueprint_code"),
    ("mlog_code", "generate"): ("logic", "name", "author", "allow_unsigned", "links", "blocks"),
    ("mlog_sim", "validate"): ("logic", "mind", "ticks", "expect", "level"),
    ("mlog_sim", "simulate"): ("logic", "ticks", "steps", "processor", "power", "power_profile",
                               "power_target", "scene_json", "units", "unit_pos", "core_items",
                               "update", "links", "trace_vars", "marker_preview", "world_probe", "rt"),
}

# Legacy V1 view kept in sync for backward-compatible callers/tests inspecting READER_FIELDS.
READER_FIELDS = {
    "mlog_check": V2_READER_FIELDS[("mlog_analyze", "check")],
    "mlog_ir": V2_READER_FIELDS[("mlog_analyze", "ir")],
    "mlog_values": V2_READER_FIELDS[("mlog_analyze", "values")],
    "mlog_extract": V2_READER_FIELDS[("mlog_schem", "decode")],
    "mlog_gen": V2_READER_FIELDS[("mlog_code", "generate")],
    "mlog_inject": V2_READER_FIELDS[("mlog_schem", "encode")],
    "mlog_revision": V2_READER_FIELDS[("mlog_schem", "revision")],
    "mlog_signature_request": ("operation", "arguments"),
    "mlog_signature_submit": ("request_id", "author"),
    "mlog_validate": V2_READER_FIELDS[("mlog_sim", "validate")],
    "mlog_sim": V2_READER_FIELDS[("mlog_sim", "simulate")],
}


def _table():
    try:
        with open(USERS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    profiles = dict(DEFAULT_PROFILES)
    configured = data.get("profiles")
    if isinstance(configured, dict):
        profiles.update(configured)
    for name, spec in profiles.items():
        if (not isinstance(spec, dict)
                or not isinstance(spec.get("tools", []), list)
                or any(not isinstance(tool, str) for tool in spec.get("tools", []))):
            profiles[name] = {"label": name, "rpm": 30, "repo_code": False, "tools": []}
        else:
            try:
                limit = int(spec.get("rpm") or 30)
            except (TypeError, ValueError):
                limit = 30
            profiles[name] = {
                **spec,
                "label": str(spec.get("label") or name),
                "rpm": max(1, min(10_000, limit)),
                "repo_code": spec.get("repo_code", name == "runner") is True,
                "tools": list(spec.get("tools") or []),
            }
    users = [u for u in (data.get("users") or []) if isinstance(u, dict)]
    static_profile = data.get("static_profile", "runner")
    if not isinstance(static_profile, str) or static_profile not in profiles:
        static_profile = "reader"
    return profiles, users, static_profile


def get(name):
    profiles, _, _ = _table()
    return profiles.get(name) or profiles["reader"]


def profile_exists(name):
    """Return whether NAME is an explicitly configured authorization profile."""
    if not isinstance(name, str) or not name:
        return False
    profiles, _, _ = _table()
    return name in profiles


def quota_bucket(profile, tool=None):
    try:
        call = normalize_tool_call(tool or "", {})
        effective = call.legacy_name or call.canonical_tool or tool
    except ValueError:
        effective = tool
    return "work" if profile == "reader" and (tool in WORK_TOOLS or effective in WORK_TOOLS) else "default"


def repo_code_access(profile):
    """Whether this profile is explicitly authorized to inspect workspace Python."""
    return get(profile).get("repo_code", profile == "runner") is True


def rpm(name, tool=None):
    try:
        work = quota_bucket(name, tool) == "work"
        raw = get(name).get("work_rpm" if work else "rpm")
        if raw is None and work:
            raw = 6
        return max(1, min(10_000, int(raw or 30)))
    except (TypeError, ValueError):
        return 6 if quota_bucket(name, tool) == "work" else 30


def reader_sim_limits():
    prof = get("reader")
    configured = prof.get("simulation_limits")
    if not isinstance(configured, dict):
        configured = {}
    try:
        ticks = int(prof.get("max_sim_ticks", configured.get("ticks", 240)))
    except (TypeError, ValueError):
        ticks = 240
    try:
        steps = int(prof.get("max_sim_steps", configured.get("steps", 1200)))
    except (TypeError, ValueError):
        steps = 1200
    return max(1, min(1800, ticks)), max(1, min(50_000, steps))


def _compiled_profile(profile):
    prof = get(profile)
    raw_tools = prof.get("tools") or []
    if "*" in raw_tools:
        return {
            "tools": ["*"],
            "passthrough_tools": ["*"],
            "tool_actions": {},
            "repo_code": repo_code_access(profile),
        }
    return normalize_profile_acl(prof)


def can_discover_tool(profile, tool):
    """Tool-level visibility check for `tools/list`.

    Separated from operation-level execution checks (`allows`), so a user with
    permission for at least one sub-action (e.g. `mlog_code` -> `generate`)
    still discovers `mlog_code` in `tools/list`, with disallowed actions pruned.
    """
    raw_allowed = get(profile).get("tools") or []
    if "*" in raw_allowed:
        return True
    try:
        call = normalize_tool_call(tool, {})
    except ValueError:
        return False
    # A canonical grant must not silently publish every V1 alias that maps to
    # it. Legacy aliases are visible only when that exact name was granted.
    if tool in LEGACY_TOOL_ALIASES and tool not in raw_allowed:
        return False
    compiled = _compiled_profile(profile)
    if call.is_passthrough_legacy:
        return call.canonical_tool in compiled.get("passthrough_tools", [])
    if call.canonical_tool not in compiled["tools"]:
        return False
    allowed_actions = compiled["tool_actions"].get(call.canonical_tool)
    if allowed_actions is not None and len(allowed_actions) == 0:
        return False
    if tool in LEGACY_TOOL_ALIASES and call.sub_action is not None:
        if (allowed_actions is not None and tool == "mlog_kb" and call.sub_action == "search"
                and "knowledge" in allowed_actions and "search" not in allowed_actions):
            return True
        if allowed_actions is not None and call.sub_action not in allowed_actions:
            return False
    return True


def argument_refusal(profile, tool, arguments):
    """Enforce profile-specific inputs and repository-code permissions on normalized calls."""
    try:
        call = normalize_tool_call(tool, arguments if isinstance(arguments, dict) else {})
    except ValueError as exc:
        return str(exc)
    norm_args = call.arguments
    if call.canonical_tool == "mlog_kb" and not repo_code_access(profile):
        if call.sub_action == "code":
            return "This profile is not authorized to search repository Python source."
        if call.sub_action == "read" or norm_args.get("action") == "read":
            try:
                from mlogent.mcp.queries import evidence_scope
            except ImportError:
                return "This profile cannot verify the evidence scope for repository source access."
            if evidence_scope(norm_args.get("evidence_ref")) == "repo_python_ast":
                return "This profile is not authorized to read repository Python source."
    if profile != "reader":
        return None
    if tool == "mlog_signature_request" and "request_id" not in arguments:
        op = arguments.get("operation")
        if op not in ("mlog_gen", "mlog_inject"):
            return "The reader profile can sign mlog_gen or mlog_inject requests only."
        sub = arguments.get("arguments")
        if not isinstance(sub, dict):
            return "Signature request arguments must be an object."
        extra = set(sub) - set(READER_FIELDS[op])
        if extra:
            return "The reader profile cannot pass %s to %s." % (", ".join(sorted(extra)), op)
    if tool in ("mlog_signature_request", "mlog_signature_submit"):
        extra = set(arguments) - set(READER_FIELDS[tool])
        if extra:
            return "The reader profile cannot pass %s to %s." % (", ".join(sorted(extra)), tool)
    key = (call.canonical_tool, call.sub_action)
    if key in V2_READER_FIELDS:
        extra = set(norm_args) - set(V2_READER_FIELDS[key])
        if extra:
            label = f"{call.canonical_tool}({call.sub_action})" if call.sub_action else call.canonical_tool
            return "The reader profile cannot pass %s to %s." % (", ".join(sorted(extra)), label)
    if call.canonical_tool == "mlog_schem" and call.sub_action in ("decode", "inspect"):
        if norm_args.get("format", "mlog") != "mlog":
            return "The reader profile supports mlog extraction only."
    if call.canonical_tool == "mlog_sim":
        max_ticks, max_steps = reader_sim_limits()
        if "ticks" in norm_args and (type(norm_args["ticks"]) is not int or norm_args["ticks"] > max_ticks):
            return "The reader profile is limited to %d simulation ticks." % max_ticks
        if "steps" in norm_args and (type(norm_args["steps"]) is not int or norm_args["steps"] > max_steps):
            return "The reader profile is limited to %d simulation steps." % max_steps
    return None


def public_tool(tool, profile="reader"):
    """Advertise the argument and source-access restrictions for a profile."""
    name = tool.get("name")
    compiled = _compiled_profile(profile)
    if isinstance(tool, dict) and name in compiled.get("tool_actions", {}):
        allowed_actions = compiled["tool_actions"][name]
        action_key, _ = ACTION_FIELD_MAP.get(name, (None, None))
        if action_key and allowed_actions is not None:
            schema = dict(tool["inputSchema"])
            properties = dict(schema.get("properties") or {})
            prop = properties.get(action_key)
            if isinstance(prop, dict) and isinstance(prop.get("enum"), list):
                allowed_values = [value for value in prop["enum"] if value in allowed_actions]
                properties[action_key] = {
                    **prop,
                    "enum": allowed_values,
                    **({"default": allowed_values[0]} if allowed_values and
                       prop.get("default") not in allowed_values else {}),
                }
                schema["properties"] = properties
                tool = {**tool, "inputSchema": schema}
    if name == "mlog_kb" and not repo_code_access(profile):
        schema = dict(tool["inputSchema"])
        properties = dict(schema.get("properties") or {})
        kind = properties.get("kind")
        if isinstance(kind, dict) and isinstance(kind.get("enum"), list):
            properties["kind"] = {**kind, "enum": [value for value in kind["enum"]
                                                       if value != "code"]}
            schema["properties"] = properties
        return {**tool, "inputSchema": schema,
                "description": tool["description"] +
                               " This profile cannot search or read repository Python source."}
    if profile != "reader":
        return tool
    if name in READER_FIELDS:
        schema = dict(tool["inputSchema"])
        allowed = set(READER_FIELDS[name])
        properties = {k: v for k, v in (schema.get("properties") or {}).items() if k in allowed}
        if name == "mlog_sim":
            max_ticks, max_steps = reader_sim_limits()
            if isinstance(properties.get("ticks"), dict):
                properties["ticks"] = {**properties["ticks"], "maximum": max_ticks}
            if isinstance(properties.get("steps"), dict):
                properties["steps"] = {**properties["steps"], "maximum": max_steps}
        schema["properties"] = properties
        if "required" in schema:
            schema["required"] = [k for k in schema["required"] if k in allowed]
        if name == "mlog_extract":
            schema.pop("oneOf", None)
            schema["anyOf"] = [{"required": [field]}
                                for field in ("blueprint_code", "mlog")]
        elif name == "mlog_inject":
            schema.pop("oneOf", None)
            schema["required"] = ["blueprint_code", "index", "mlog"]
        return {**tool, "inputSchema": schema}

    matching_keys = [k for k in V2_READER_FIELDS if k[0] == name]
    if matching_keys:
        allowed_sub = compiled.get("tool_actions", {}).get(name)
        allowed_props: set[str] = set()
        routing_key, _ = ACTION_FIELD_MAP.get(name, (None, None))
        if routing_key:
            allowed_props.add(routing_key)
        for (_, sub), fields in V2_READER_FIELDS.items():
            if _ == name and (allowed_sub is None or sub in allowed_sub):
                allowed_props.update(fields)
        schema = dict(tool["inputSchema"])
        properties = {k: v for k, v in (schema.get("properties") or {}).items() if k in allowed_props}
        if name == "mlog_sim":
            max_ticks, max_steps = reader_sim_limits()
            if isinstance(properties.get("ticks"), dict):
                properties["ticks"] = {**properties["ticks"], "maximum": max_ticks}
            if isinstance(properties.get("steps"), dict):
                properties["steps"] = {**properties["steps"], "maximum": max_steps}
        if name == "mlog_schem" and isinstance(properties.get("format"), dict):
            properties["format"] = {**properties["format"], "enum": ["mlog"]}
        schema["properties"] = properties
        if "required" in schema:
            schema["required"] = [k for k in schema["required"] if k in allowed_props]
        return {**tool, "inputSchema": schema}
    return tool


def static_profile():
    return _table()[2]


def _password_digest(password: str, *, salt: bytes | None = None,
                     iterations: int = PASSWORD_ITERATIONS) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "$".join((PASSWORD_SCHEME, "v=1", str(iterations),
                     salt.hex(), digest.hex()))


def _verify_password(password: str, stored: str) -> bool:
    try:
        scheme, version, rounds, salt_hex, digest_hex = stored.split("$", 4)
        if scheme != PASSWORD_SCHEME or version != "v=1":
            return False
        iterations = int(rounds)
        if not 100_000 <= iterations <= 2_000_000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                     bytes.fromhex(salt_hex), iterations)
        return hmac.compare_digest(actual.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def _save_migrated_password(name: str, password: str) -> None:
    """Upgrade a legacy digest atomically after successful authentication."""
    path = USERS_FILE
    with _PASSWORD_LOCK:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            users = data.get("users") if isinstance(data, dict) else None
            if not isinstance(users, list):
                return
            updated = False
            for user in users:
                if (isinstance(user, dict) and (user.get("name") or "user") == name
                        and hmac.compare_digest(str(user.get("password_sha256") or ""),
                                                hashlib.sha256(password.encode("utf-8")).hexdigest())):
                    user["password_hash"] = _password_digest(password)
                    user.pop("password_sha256", None)
                    updated = True
                    break
            if not updated:
                return
            directory = os.path.dirname(os.path.abspath(path))
            fd, temporary = tempfile.mkstemp(prefix=".users-", suffix=".tmp", dir=directory)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                    json.dump(data, fh, ensure_ascii=False, indent=2)
                    fh.write("\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(temporary, path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        except (OSError, ValueError):
            return


def match_password(password):
    """Return {name, profile} for a known password, else None."""
    if not password:
        return None
    _, users, _ = _table()
    for user in users:
        name = user.get("name") or "user"
        stored = str(user.get("password_hash") or "")
        if stored and _verify_password(password, stored):
            return {"name": name, "profile": user.get("profile") or "reader"}
        legacy = str(user.get("password_sha256") or "")
        digest = hashlib.sha256(password.encode("utf-8")).hexdigest()
        if legacy and hmac.compare_digest(legacy, digest):
            _save_migrated_password(name, password)
            return {"name": name, "profile": user.get("profile") or "reader"}
    fallback = os.environ.get("MLOG_OAUTH_PASSWORD") or ""
    if fallback and hmac.compare_digest(fallback, password):
        return {"name": "owner", "profile": "runner"}
    return None


def allows(profile, tool, arguments=None):
    """Operation-level execution permission check on `(canonical_tool, sub_action)`."""
    raw_allowed = get(profile).get("tools") or []
    try:
        call = normalize_tool_call(tool, arguments if isinstance(arguments, dict) else {})
    except ValueError:
        return False
    if "*" in raw_allowed:
        return True
    compiled = _compiled_profile(profile)
    if call.is_passthrough_legacy:
        return call.canonical_tool in compiled.get("passthrough_tools", [])
    if call.canonical_tool not in compiled["tools"]:
        return False
    allowed_actions = compiled["tool_actions"].get(call.canonical_tool)
    sub_action = call.sub_action
    # The V1/V2 legacy mlog_kb default search request is the knowledge corpus
    # search. Preserve that omitted-selector call under the Reader's narrower
    # `knowledge` grant without reopening data/source/code scopes.
    raw_args = arguments if isinstance(arguments, dict) else {}
    if (profile == "reader" and tool == "mlog_kb" and "kind" not in raw_args
            and "action" not in raw_args and "knowledge" in (allowed_actions or ())):
        sub_action = "knowledge"
    # Let the explicit repository-code guard return the established JSON-RPC
    # invalid-params refusal for direct code/read attempts; this does not grant
    # the operation because argument_refusal runs before dispatch.
    if profile == "reader" and tool == "mlog_kb" and sub_action in ("code", "read"):
        return True
    if allowed_actions is not None and sub_action not in allowed_actions:
        return False
    return True


def filter_tools(profile, tools):
    raw_allowed = get(profile).get("tools") or []
    if "*" in raw_allowed:
        return list(tools)
    return [t for t in tools
            if can_discover_tool(profile, t.get("name") if isinstance(t, dict) else t)]


def deny_message(profile, tool):
    prof = get(profile)
    allowed = [x for x in (prof.get("tools") or []) if x != "*"]
    return ("该令牌是「%s」档，没有 %s 的权限。可用：%s。"
            % (prof.get("label") or profile, tool, "、".join(allowed)))


def allow(principal, profile, tool=None):
    """Sliding-window rate limit; returns (ok, retry_after_seconds)."""
    bucket = quota_bucket(profile, tool)
    limit = rpm(profile, tool)
    now = time.time()
    with _LOCK:
        queue = _BUCKETS.setdefault((str(principal), bucket), [])
        while queue and now - queue[0] > 60.0:
            queue.pop(0)
        if len(queue) >= limit:
            return False, max(1, int(60.0 - (now - queue[0])) + 1)
        queue.append(now)
    return True, 0
