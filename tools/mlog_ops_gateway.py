"""OAuth-gated MCP adapter for the reviewed Mlogent-Ops V1 runtime."""

import json
import os
from pathlib import Path
import re
import stat
import threading

import mlog_ops_transport as transport


CONFIG_PATH_ENV = "MLOG_OPS_GATEWAY_CONFIG"
SERVICE_INSTANCE_ENV = "MLOG_OPS_SERVICE_INSTANCE"
MAX_CONFIG = 4096
INSTANCE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
EXPOSED_ACTIONS = frozenset({
    "uptime", "cpu", "memory", "disk", "processes", "network", "service_status",
})
AUTHORIZATION_TOOL = "mlog_ops_authorize"
TOOLS = (
    transport.EXEC, transport.START, transport.STATUS, transport.READ,
    transport.CANCEL, transport.LIST, transport.CAPABILITIES,
)
_TRANSPORT_LOCK = threading.Lock()
_TRANSPORTS = {}


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = item
    return value


def _trusted_metadata(metadata):
    """Accept only root/service-owned metadata that is not group/world writable."""
    if os.name != "posix" or not hasattr(os, "geteuid"):
        return False
    return (metadata.st_uid in {0, os.geteuid()}
            and not (metadata.st_mode & 0o022))


def _configuration():
    config_value = os.environ.get(CONFIG_PATH_ENV)
    instance = os.environ.get(SERVICE_INSTANCE_ENV)
    if (not config_value or not instance
            or instance == "disabled"
            or INSTANCE_ID.fullmatch(instance) is None):
        return None
    config_file = Path(config_value)
    if not config_file.is_absolute() or os.name != "posix":
        return None

    descriptor = None
    try:
        if config_file.resolve(strict=True) != config_file:
            return None
        parent_metadata = config_file.parent.stat()
        if (not stat.S_ISDIR(parent_metadata.st_mode)
                or not _trusted_metadata(parent_metadata)):
            return None
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(str(config_file), flags)
        metadata = os.fstat(descriptor)
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_CONFIG
                or not _trusted_metadata(metadata)):
            return None
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            raw = stream.read(MAX_CONFIG + 1)
        if len(raw) > MAX_CONFIG:
            return None
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (OSError, ValueError, UnicodeError, RecursionError, RuntimeError):
        return None
    finally:
        if descriptor is not None:
            os.close(descriptor)
    if (not isinstance(data, dict) or data.keys() != {"enabled", "socket_path", "service_instance"}
            or type(data.get("enabled")) is not bool
            or not isinstance(data.get("socket_path"), str)
            or data.get("service_instance") != instance):
        return None
    path = data["socket_path"]
    if (not path or len(path) > 1024 or "\x00" in path
            or not Path(path).is_absolute()):
        return None
    if not data["enabled"]:
        return None
    return path


def _client():
    path = _configuration()
    if path is None:
        raise transport.OpsTransportError("unavailable")
    with _TRANSPORT_LOCK:
        client = _TRANSPORTS.get(path)
        if client is None:
            client = transport.OpsTransport(path)
            _TRANSPORTS[path] = client
        return client


def _schema(properties, required):
    return {
        "type": "object", "properties": properties, "required": required,
        "additionalProperties": False,
    }


_ACTION = {"type": "string", "enum": sorted(EXPOSED_ACTIONS)}
_TASK_ID = {"type": "string", "pattern": "^[0-9a-f]{32}$"}
_EXEC_SCHEMA = _schema({
    "action": _ACTION,
    "args": {"type": "object", "properties": {
        "unit": {"type": "string", "maxLength": 128},
    }, "additionalProperties": False},
    "timeout": {"type": "integer", "minimum": 1, "maximum": 30},
    "request_id": {"type": "string", "pattern": "^[A-Za-z0-9_:@.-]{1,128}$"},
}, ["action", "args", "timeout", "request_id"])
_EXEC_SCHEMA["allOf"] = [
    {"if": {"properties": {"action": {"const": "service_status"}}, "required": ["action"]},
     "then": {"properties": {"args": {"required": ["unit"]}}}},
    {"if": {"properties": {"action": {"not": {"const": "service_status"}}},
            "required": ["action"]},
     "then": {"properties": {"args": {"maxProperties": 0}}}},
]
_TOOLS_BY_NAME = {
    transport.EXEC: {
        "description": "执行一个已授权的只读诊断动作并等待终态。需要管理员授予的 ops:diagnostics OAuth 权限。request_id 在 15 分钟去重窗口内重放同一请求，参数冲突会被拒绝，结果保留 5 分钟。结果不确定时不要重试。",
        "inputSchema": _EXEC_SCHEMA,
    },
    transport.START: {
        "description": "启动一个已授权的只读诊断动作并返回任务状态。需要管理员授予的 ops:diagnostics OAuth 权限。request_id 在 15 分钟去重窗口内重放同一请求，参数冲突会被拒绝，结果保留 5 分钟。结果不确定时不要重试。",
        "inputSchema": _EXEC_SCHEMA,
    },
    transport.STATUS: {
        "description": "查询当前授权主体自己的任务状态。需要管理员授予的 ops:diagnostics OAuth 权限。",
        "inputSchema": _schema({"task_id": _TASK_ID}, ["task_id"]),
    },
    transport.READ: {
        "description": "分页读取当前授权主体任务的 stdout 或 stderr。输出以结构化数据返回并标记为不可信。使用 next_cursor 继续读取，结果最多保留 5 分钟。",
        "inputSchema": _schema({"task_id": _TASK_ID,
                                "stream": {"type": "string", "enum": ["stdout", "stderr"]},
                                "cursor": {"type": "integer", "minimum": 0, "maximum": 32768},
                                "limit": {"type": "integer", "minimum": 1, "maximum": 4096}},
                               ["task_id", "stream", "cursor", "limit"]),
    },
    transport.CANCEL: {
        "description": "取消当前授权主体自己的任务并等待终态。需要管理员授予的 ops:diagnostics OAuth 权限。",
        "inputSchema": _schema({"task_id": _TASK_ID}, ["task_id"]),
    },
    transport.LIST: {
        "description": "列出当前授权主体自己的活动任务和仍保留的结果。结果最多保留 5 分钟。",
        "inputSchema": _schema({}, []),
    },
    transport.CAPABILITIES: {
        "description": "查看当前主体允许的只读诊断动作、运行时限制、降级状态、5 分钟结果保留期和 15 分钟请求去重窗口。需要管理员授予的 ops:diagnostics OAuth 权限。",
        "inputSchema": _schema({}, []),
    },
}
_OAUTH_SCHEME = [{"type": "oauth2", "scopes": ["mcp", "ops:diagnostics"]}]


def authorization_tool():
    """A harmless tool-level entry point for an approved identity's scope upgrade."""
    return {
        "name": AUTHORIZATION_TOOL,
        "description": (
            "为已获管理员授予运维权限的 GitHub 身份请求 ops:diagnostics OAuth 范围。"
            "此工具只触发重新授权，不会运行诊断命令。"
        ),
        "inputSchema": _schema({}, []),
        "_meta": {"securitySchemes": [dict(item) for item in _OAUTH_SCHEME]},
    }


def _validate(name, arguments):
    if name not in _TOOLS_BY_NAME or not isinstance(arguments, dict):
        return False
    if name in (transport.EXEC, transport.START):
        if arguments.keys() != {"action", "args", "timeout", "request_id"}:
            return False
        action, args = arguments["action"], arguments["args"]
        if (not isinstance(action, str) or action not in EXPOSED_ACTIONS
                or type(arguments["timeout"]) is not int
                or not 1 <= arguments["timeout"] <= 30
                or not isinstance(arguments["request_id"], str)
                or not re.fullmatch(r"[A-Za-z0-9_:@.-]{1,128}", arguments["request_id"])
                or not isinstance(args, dict)):
            return False
        if action == "service_status":
            return (args.keys() == {"unit"} and isinstance(args["unit"], str)
                    and len(args["unit"]) <= 128 and "\x00" not in args["unit"])
        return not args
    if name in (transport.STATUS, transport.CANCEL):
        return (arguments.keys() == {"task_id"} and isinstance(arguments["task_id"], str)
                and re.fullmatch(r"[0-9a-f]{32}", arguments["task_id"]) is not None)
    if name == transport.READ:
        return (arguments.keys() == {"task_id", "stream", "cursor", "limit"}
                and isinstance(arguments["task_id"], str)
                and re.fullmatch(r"[0-9a-f]{32}", arguments["task_id"]) is not None
                and isinstance(arguments["stream"], str)
                and arguments["stream"] in {"stdout", "stderr"}
                and type(arguments["cursor"]) is int and 0 <= arguments["cursor"] <= 32768
                and type(arguments["limit"]) is int and 1 <= arguments["limit"] <= 4096)
    return not arguments


def _mcp_error(code, outcome_unknown=False):
    labels = {
        "forbidden": "Ops 权限不足或已撤销。",
        "invalid_arguments": "Ops 参数无效。",
        "action_denied": "该诊断动作未获运行时授权。",
        "request_conflict": "request_id 已用于不同参数。",
        "result_expired": "去重窗口内的结果已过期，命令未重新执行。",
        "capacity": "Ops 运行时或网关已达到容量上限。",
        "task_not_found": "任务不存在、已过期或属于其他主体。",
        "invalid_cursor": "输出分页游标无效。",
        "degraded": "Ops 运行时处于降级状态，拒绝启动新命令。",
        "unavailable": "Ops 运行时未启用或当前不可用。",
        "timeout": "Ops 请求超时。",
        "protocol_error": "Ops 运行时返回无效协议响应。",
        "invalid_request": "Ops 运行时拒绝了请求。",
        "unsupported_version": "Ops 协议版本不受支持。",
    }
    message = labels.get(code, "Ops 请求失败。")
    if outcome_unknown:
        message += " 命令结果未知，请勿自动重试。"
    return {"error": code, "message": message,
            "outcome_unknown": bool(outcome_unknown)}


def _exchange(name, subject, arguments):
    op = name
    return _client().exchange(op, subject, arguments)


def _public_capabilities(result):
    safe = dict(result)
    safe["actions"] = {name: value for name, value in result["actions"].items()
                        if name in EXPOSED_ACTIONS}
    return safe


def catalog(subject, authorized):
    if not subject or not authorized():
        return []
    try:
        response = _exchange(transport.CAPABILITIES, subject, {})
    except transport.OpsTransportError:
        return []
    if not response["ok"]:
        return []
    capabilities = _public_capabilities(response["result"])
    tools = []
    for name in TOOLS:
        if not authorized():
            return []
        if not capabilities["accepting_tasks"] and name in (transport.EXEC, transport.START):
            continue
        tool = {"name": name, **_TOOLS_BY_NAME[name]}
        meta = dict(tool.get("_meta") or {})
        meta["securitySchemes"] = [dict(item) for item in _OAUTH_SCHEME]
        tool["_meta"] = meta
        tools.append(tool)
    return tools


def call(name, arguments, subject, authorized):
    if not authorized() or not subject:
        return False, _mcp_error("forbidden")
    if not _validate(name, arguments):
        return False, _mcp_error("invalid_arguments")
    try:
        response = _exchange(name, subject, arguments)
    except transport.OpsTransportError as exc:
        return False, _mcp_error(exc.code, exc.outcome_unknown)
    if not authorized():
        if name == transport.START and response["ok"]:
            task_id = response["result"].get("task_id")
            if isinstance(task_id, str) and re.fullmatch(r"[0-9a-f]{32}", task_id):
                try:
                    _exchange(transport.CANCEL, subject, {"task_id": task_id})
                except transport.OpsTransportError:
                    pass
        return False, _mcp_error("forbidden", name in {transport.EXEC, transport.START})
    if not response["ok"]:
        return False, _mcp_error(response["error"])
    result = response["result"]
    if name == transport.CAPABILITIES:
        result = _public_capabilities(result)
    return True, result
