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
import tempfile
import threading
import time

USERS_FILE = os.environ.get("MLOG_USERS_FILE", "/etc/mlogent/users.json")

DEFAULT_PROFILES = {
    "reader": {
        "label": "只读",
        "rpm": 30,
        "repo_code": False,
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

WORK_TOOLS = frozenset({"mlog_gen", "mlog_inject", "mlog_sim", "mlog_signature_submit"})
READER_FIELDS = {
    "mlog_gen": frozenset({"logic", "name", "links", "blocks", "author", "allow_unsigned"}),
    "mlog_inject": frozenset({"blueprint_code", "index", "mlog", "author", "allow_unsigned",
                              "preview", "expected_sha256"}),
    "mlog_sim": frozenset({"logic", "ticks", "steps", "processor", "world_probe", "power",
                           "power_profile", "marker_preview", "trace_vars", "units", "unit_pos",
                           "core_items", "rt", "update", "links"}),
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
    return "work" if profile == "reader" and tool in WORK_TOOLS else "default"


def repo_code_access(profile):
    """Whether this profile is explicitly authorized to inspect workspace Python."""
    return get(profile).get("repo_code", profile == "runner") is True


def rpm(name, tool=None):
    try:
        work = quota_bucket(name, tool) == "work"
        field, default = ("work_rpm", 10) if work else ("rpm", 30)
        return max(1, min(10_000, int(get(name).get(field) or default)))
    except (TypeError, ValueError):
        return 10 if quota_bucket(name, tool) == "work" else 30


def reader_sim_limits():
    configured = get("reader").get("simulation_limits") or {}
    if not isinstance(configured, dict):
        configured = {}
    result = {}
    for field, default, maximum in (("ticks", 600, 1200), ("steps", 1200, 2400)):
        value = configured.get(field, default)
        result[field] = min(maximum, value) if type(value) is int and value > 0 else default
    return result


def argument_refusal(profile, tool, arguments):
    """Enforce profile-specific inputs and repository-code permissions."""
    if tool == "mlog_kb" and not repo_code_access(profile):
        if arguments.get("kind") == "code":
            return "This profile is not authorized to search repository Python source."
        if arguments.get("action", "search") == "read":
            try:
                from mlogent.mcp.queries import evidence_scope
            except ImportError:
                return "This profile cannot verify the evidence scope for repository source access."
            if evidence_scope(arguments.get("evidence_ref")) == "repo_python_ast":
                return "This profile is not authorized to read repository Python source."
    if profile != "reader":
        return None
    if tool == "mlog_signature_request" and "request_id" not in arguments:
        operation, nested = arguments.get("operation"), arguments.get("arguments")
        if operation in ("mlog_gen", "mlog_inject") and isinstance(nested, dict):
            return argument_refusal(profile, operation, nested)
    allowed = READER_FIELDS.get(tool)
    if allowed is None:
        return None
    extra = sorted(set(arguments) - allowed)
    if extra:
        return "Public offline tools do not accept server paths, projection outputs or these parameters: " + ", ".join(extra)
    required = "blueprint_code" if tool == "mlog_inject" else "logic"
    if not isinstance(arguments.get(required), str) or not arguments[required].strip():
        return "The public profile requires inline " + required + "."
    if tool == "mlog_sim":
        for field, maximum in reader_sim_limits().items():
            if field in arguments and (type(arguments[field]) is not int or not 1 <= arguments[field] <= maximum):
                return "Public simulation {} must be an integer between 1 and {}.".format(field, maximum)
    return None


def public_tool(tool, profile="reader"):
    """Advertise the argument and source-access restrictions for a profile."""
    name = tool.get("name")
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
    if name not in READER_FIELDS:
        return tool
    schema = dict(tool["inputSchema"])
    fields = {k: dict(v) for k, v in schema["properties"].items() if k in READER_FIELDS[name]}
    if name == "mlog_sim":
        for field, limit in reader_sim_limits().items():
            fields[field] = {**fields[field], "maximum": limit}
    schema.pop("oneOf", None)
    schema.update(properties=fields, additionalProperties=False,
                  required=["blueprint_code", "index", "mlog"] if name == "mlog_inject" else ["logic"])
    return {**tool, "inputSchema": schema,
            "description": tool["description"] + " Public profile: inline input only; "
                           "generation, injection and simulation share {} calls/minute.".format(rpm("reader", name))}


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


def allows(profile, tool):
    allowed = get(profile).get("tools") or []
    return "*" in allowed or tool in allowed


def filter_tools(profile, tools):
    allowed = get(profile).get("tools") or []
    if "*" in allowed:
        return list(tools)
    return [t for t in tools
            if (t.get("name") if isinstance(t, dict) else t) in allowed]


def deny_message(profile, tool):
    prof = get(profile)
    allowed = [x for x in (prof.get("tools") or []) if x != "*"]
    return ("该令牌是「%s」档，没有 %s 的权限。可用：%s。"
            % (prof.get("label") or profile, tool, "、".join(allowed)))


def allow(principal, profile, tool=None):
    """Sliding-window rate limit; returns (ok, retry_after_seconds)."""
    limit = rpm(profile, tool)
    now = time.time()
    with _LOCK:
        queue = _BUCKETS.setdefault((principal, profile, quota_bucket(profile, tool)), [])
        while queue and now - queue[0] > 60.0:
            queue.pop(0)
        if len(queue) >= limit:
            return False, max(1, int(60.0 - (now - queue[0])) + 1)
        queue.append(now)
    return True, 0
