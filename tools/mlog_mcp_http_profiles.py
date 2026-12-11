#!/usr/bin/env python
"""mlog_mcp_http_profiles.py -- the MCP server over HTTP, for deployment on a server.

`mlog_mcp.py` speaks JSON-RPC over stdin/stdout, which is right when the client
and the tools live in the same place.  A server-hosted deployment needs the
opposite: one long-lived process, many clients, and a health check something
else can poll.  So this file adds a transport -- not a second tool surface.  It
imports `mlog_mcp.handle` and lets the same method table answer.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
import uuid
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import mlog_acl as ACL  # noqa: E402
import mlog_resource_policy as LIMITS  # noqa: E402
import mlog_oauth as OAUTH  # noqa: E402
import mlog_ops_gateway as OPS  # noqa: E402
import mlog_resource_scheduler as RES  # noqa: E402
from mlogent.mcp.router import (  # noqa: E402
    TOOLS_V2,
    dispatch_v2_tool,
    invoke_world_tool,
    is_v2_schema_enabled,
    normalize_tool_call,
    select_tools_catalog_with_world,
)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover
    pass

import mlog_mcp as M  # noqa: E402
from mlogent.mcp.apps import Apps  # noqa: E402

try:
    import world_mcp as W  # noqa: E402
except Exception:  # pragma: no cover
    W = None

MAX_BODY = 8 * 1024 * 1024
START = time.time()

SCHEDULER = RES.SCHEDULER


def _json_body(obj: bytes) -> dict:
    return {"jsonrpc": "2.0", "id": None,
            "error": {"code": -32700, "message": "parse error: %s"
                      % obj[:120].decode("utf-8", "replace")}}


def _rpc_error(payload, code, message):
    return {"jsonrpc": "2.0", "id": payload.get("id"),
            "error": {"code": code, "message": message}}


def _world_adapter(world_tool_name: str, profile: str):
    def _call(args: dict):
        # Authorization must be checked against the final handler selected by
        # the adapter. In particular `processors + include_code` dispatches to
        # world_logic_code, which is a stronger grant than world_logic.
        if not ACL.allows(profile, world_tool_name, args):
            raise PermissionError(ACL.deny_message(profile, world_tool_name))
        return invoke_world_tool(W, world_tool_name, args)
    return _call


def dispatch(payload, profile="runner", principal="static", apps=None, access_token=None):
    """Run one JSON-RPC object (or a batch) and return (status, reply_or_None)."""
    if isinstance(payload, list):
        if not payload:
            return 200, {"jsonrpc": "2.0", "id": None,
                         "error": {"code": -32600, "message": "empty batch"}}
        if len(payload) > 16 or any(isinstance(item, list) for item in payload):
            return 200, {"jsonrpc": "2.0", "id": None, "error": {
                "code": -32600, "message": "Use a flat batch of at most 16 requests."}}
        replies = []
        for item in payload:
            status, reply = dispatch(item, profile, principal, apps=apps,
                                     access_token=access_token)
            if status == 400:
                return status, reply
            if reply is not None:
                replies.append(reply)
        return 200, (replies if replies else None)
    if not isinstance(payload, dict) or "method" not in payload:
        return 200, {"jsonrpc": "2.0", "id": payload.get("id") if isinstance(payload, dict) else None,
                     "error": {"code": -32600, "message": "not a JSON-RPC request"}}
    collected = []
    _t0 = time.time()
    _method = payload.get("method")
    _params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    if _method == "notifications/cancelled":
        SCHEDULER.cancel_task(str(_params.get("requestId", "")), principal or "anon")
        return 202, None
    _name = _params.get("name")
    if not isinstance(_name, str):
        _name = ""
    def _ops_subject():
        entry = OAUTH.resolve(access_token) if access_token else None
        return OAUTH.ops_subject(entry)

    if _method == "tools/call" and _name == OPS.AUTHORIZATION_TOOL:
        if OAUTH.ops_scope_upgrade_required(access_token):
            return 200, {"jsonrpc": "2.0", "id": payload.get("id"), "result": {
                "content": [{
                    "type": "text",
                    "text": "此 GitHub 身份已有运维授权；重新授权后才能调用只读诊断工具。",
                }],
                "isError": True,
                "_meta": {"mcp/www_authenticate": [OAUTH.ops_scope_challenge()]},
            }}
        if _ops_subject():
            return 200, {"jsonrpc": "2.0", "id": payload.get("id"), "result": {
                "content": [{"type": "text", "text": "Ops 诊断范围已授权。"}],
                "isError": False,
            }}
        return 200, {"jsonrpc": "2.0", "id": payload.get("id"), "result": {
            "content": [{"type": "text", "text": "此 GitHub 身份尚未获授运维权限。"}],
            "isError": True,
        }}

    if _method == "tools/call" and _name in OPS.TOOLS:
        if OAUTH.ops_scope_upgrade_required(access_token):
            return 200, {"jsonrpc": "2.0", "id": payload.get("id"), "result": {
                "content": [{
                    "type": "text",
                    "text": "此 GitHub 身份已有运维授权；重新授权后才能调用只读诊断工具。",
                }],
                "isError": True,
                "_meta": {"mcp/www_authenticate": [OAUTH.ops_scope_challenge()]},
            }}
        subject = _ops_subject()
        authorized = lambda: _ops_subject() == subject if subject else False
        ok, value = OPS.call(_name, _params.get("arguments", {}), subject, authorized)
        _record_ops_decision(_name, subject, ok, value if not ok else None)
        return 200, {"jsonrpc": "2.0", "id": payload.get("id"), "result": {
            "content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}],
            "structuredContent": value, "isError": not ok,
        }}
    if _method == "tools/call":
        arguments = _params.get("arguments", {})
        if not isinstance(arguments, dict):
            return 200, _rpc_error(payload, -32602, "Tool arguments must be an object.")
        try:
            normalize_tool_call(_name, arguments)
        except ValueError as exc:
            return 200, _rpc_error(payload, -32602, str(exc))
        if not ACL.allows(profile, _name, arguments):
            return 200, {"jsonrpc": "2.0", "id": payload.get("id"),
                         "result": {"content": [{"type": "text",
                                                 "text": ACL.deny_message(profile, _name)}],
                                    "isError": True}}
        quota_tool = _name
        _ok, _wait = ACL.allow(principal, profile, quota_tool)
        if not _ok:
            label = "工作" if ACL.quota_bucket(profile, quota_tool) == "work" else ""
            return 200, {"jsonrpc": "2.0", "id": payload.get("id"),
                         "error": {"code": -32002,
                                   "message": "请求太快，%d 秒后再试（%s，%s每分钟 %d 次）"
                                              % (_wait, ACL.get(profile).get("label") or profile,
                                                 label, ACL.rpm(profile, quota_tool))}}
        arg_issue = ACL.argument_refusal(profile, _name, arguments)
        if arg_issue:
            return 200, _rpc_error(payload, -32602, arg_issue)
        refusal = LIMITS.refusal(_name, arguments)
        if refusal:
            return 200, _rpc_error(payload, -32602, refusal)
    try:
        arguments = _params.get("arguments") if isinstance(_params.get("arguments"), dict) else {}
        requests = (RES.requests_for_tool(
            _name, arguments, task_id=str(payload["id"] if payload.get("id") is not None else uuid.uuid4().hex),
            principal=principal or "anon", root=HERE.parent,
            world_tools=getattr(W, "HANDLERS", {}) if W is not None else (),
            world_reads=(getattr(W, "_READ_CACHEABLE", set()) | {"world_cache_stats"}) if W is not None else (),
        ) if _method == "tools/call" else [])
        with SCHEDULER.hold_many(requests):
            special = apps.handle(payload, principal, lambda name: ACL.allows(profile, name)) if apps else None
            if special is not None:
                if apps is not None:
                    special = apps.decorate_reply(
                        payload, special, lambda name: ACL.allows(profile, name))
                collected.append(special)
            elif (W is not None and _method == "tools/call"
                    and _name in getattr(W, "HANDLERS", {})):
                W.handle(payload, emit=collected.append)
            elif _method == "tools/call" and getattr(M.handle, "__module__", "") == "mlog_mcp":
                try:
                    images = []
                    handled, out = dispatch_v2_tool(
                        _name,
                        arguments,
                        mlog_module=M,
                        world_adapter=lambda handler: _world_adapter(handler, profile),
                        images=images,
                    )
                    if handled:
                        text = json.dumps(out, ensure_ascii=False)
                        if _name == "mlog_kb" and hasattr(M, "_log_kb_metrics"):
                            M._log_kb_metrics(out, text, (time.time() - _t0) * 1000)
                        collected.append({"jsonrpc": "2.0", "id": payload.get("id"),
                                          "result": {"content": [{"type": "text", "text": text}, *images],
                                                     "isError": False}})
                    else:
                        M.handle(payload, emit=collected.append)
                except Exception as exc:
                    if _name == "mlog_kb" and hasattr(M, "_log_kb_metrics"):
                        M._log_kb_metrics(None, "", (time.time() - _t0) * 1000, type(exc).__name__)
                    collected.append({"jsonrpc": "2.0", "id": payload.get("id"),
                                      "result": {"content": [{"type": "text",
                                                              "text": "%s: %s" % (type(exc).__name__, exc)}],
                                                 "isError": True}})
            else:
                M.handle(payload, emit=collected.append)
    except RES.ResourceError as exc:
        return 200, {"jsonrpc": "2.0", "id": payload.get("id"), "result": {
            "content": [{"type": "text", "text": "%s: %s" % (exc.code, exc)}],
            "isError": True,
        }}
    _reply = collected[0] if collected else None
    if isinstance(payload, dict) and payload.get("method") == "tools/call":
        _nm = (payload.get("params") or {}).get("name")
        _res = (_reply or {}).get("result") or {}
        _txt = (_res.get("content") or [{}])[0]
        if _nm == "mlog_kb":
            try:
                _data = json.loads(str(_txt.get("text", "")))
            except (TypeError, ValueError):
                _data = {}
            _metrics = {
                "tool": "mlog_kb", "status": _data.get("status", "error"),
                "mode": _data.get("mode", "unknown"),
                "latency_ms": round((time.time() - _t0) * 1000, 2),
                "hits": len(_data.get("hits") or []),
                "response_bytes": len(json.dumps(_reply, ensure_ascii=False).encode("utf-8")),
                "truncated": bool(_data.get("truncated", False)),
                "error_class": (("MCPError" if _res.get("isError") else
                                 (_data.get("error") or {}).get("code"))
                                if (_res.get("isError") or _data.get("status") in
                                    ("error", "stale_index", "index_error")) else None),
            }
            sys.stderr.write("mlog_mcp_http_metrics " + json.dumps(_metrics, separators=(",", ":")) + "\n")
        else:
            _head = str(_txt.get("text", ""))[:100].replace("\n", " ")
            sys.stderr.write("%s tools/call %s %s %.2fs %s\n" % (
                time.strftime("%H:%M:%S"), _nm,
                "ERROR" if _res.get("isError") else "ok",
                time.time() - _t0, _head))
    if _method == "tools/list" and isinstance(_reply, dict):
        _res = _reply.get("result")
        if isinstance(_res, dict) and isinstance(_res.get("tools"), list):
            unpatched_core = getattr(M.handle, "__module__", "") == "mlog_mcp"
            if unpatched_core:
                _res["tools"] = select_tools_catalog_with_world(
                    M.TOOLS, getattr(W, "TOOLS", []) if W is not None else [])
            elif W is not None:
                _res["tools"] = _res["tools"] + list(W.TOOLS)
            if apps is not None:
                _res["tools"] = list(_res["tools"]) + apps.catalog(lambda name: ACL.allows(profile, name))
            _res["tools"] = ACL.filter_tools(profile, _res["tools"])
            if apps is not None:
                _res["tools"] = apps.decorate(_res["tools"], lambda name: ACL.allows(profile, name))
            _res["tools"] = [ACL.public_tool(tool, profile=profile) for tool in _res["tools"]]
            if profile == "reader":
                for index, tool in enumerate(_res["tools"]):
                    if tool.get("name") == "mlog_extract":
                        schema = tool["inputSchema"]
                        fields = dict(schema["properties"])
                        fields["format"] = {**fields["format"], "enum": ["mlog"]}
                        _res["tools"][index] = {**tool, "inputSchema": {
                            **schema, "properties": fields}}
                        break
            ops_subject = _ops_subject()
            if ops_subject:
                ops_tools = OPS.catalog(
                    ops_subject, lambda: _ops_subject() == ops_subject)
                _res["tools"].extend(ops_tools)
                _record_ops_decision(
                    "tools/list", ops_subject, bool(ops_tools),
                    None if ops_tools else {"error": "unavailable"})
            elif OAUTH.ops_scope_upgrade_required(access_token):
                # Keep the reauthorization path independent of gateway health.
                _res["tools"].append(OPS.authorization_tool())
    if _method == "initialize" and isinstance(_reply, dict):
        if apps is not None:
            _reply["result"]["capabilities"]["resources"] = {}
        _si = ((_reply.get("result") or {}).get("serverInfo"))
        if isinstance(_si, dict):
            _si["name"] = "Mlogent世界服务器"
    return 200, _reply


def _record_ops_decision(tool, subject, allowed, error):
    """Audit the MCP boundary without recording outputs, arguments or tokens."""
    record = {"event": "ops_mcp_authorization", "tool": tool,
              "subject": subject, "allowed": bool(allowed)}
    if isinstance(error, dict):
        record["error"] = error.get("error")
        record["outcome_unknown"] = bool(error.get("outcome_unknown"))
    sys.stderr.write(json.dumps(record, separators=(",", ":")) + "\n")


class Handler(BaseHTTPRequestHandler):
    server_version = "mlog-mcp-http/" + M.VERSION
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if not self.server.quiet:
            sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _send(self, status: int, body: dict | None, extra: dict | None = None):
        raw = b"" if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if raw:
            self.wfile.write(raw)

    def _send_raw(self, status, ctype, body, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _auth_profile(self):
        """The profile this request may use, or None when unauthenticated."""
        self._user = "anon"
        self._access_token = None
        if not self.server.token:
            self._user = "static"
            return ACL.static_profile()
        got = self.headers.get("Authorization", "")
        if got.startswith("Bearer "):
            got = got[7:].strip()
        if not got:
            return None
        if got == self.server.token:
            self._user = "static"
            return ACL.static_profile()
        entry = OAUTH.resolve(got)
        if not entry:
            return None
        self._access_token = got
        self._user = entry.get("user") or entry.get("client_id") or "oauth"
        return entry.get("profile") or "runner"

    def _authorised(self) -> bool:
        profile = self._auth_profile()
        if profile is None:
            return False
        self._profile = profile
        return True

    def _guard(self) -> bool:
        if self._authorised():
            return True
        self._send(401, {"jsonrpc": "2.0", "id": None,
                         "error": {"code": -32001, "message": "unauthorized"}},
                   {"WWW-Authenticate": OAUTH.never_challenge()})
        return False

    def do_GET(self):
        path = self.path.split("?")[0]
        _qs = {}
        if "?" in self.path:
            from urllib.parse import parse_qs as _pq
            _qs = {k: v[0] for k, v in _pq(self.path.split("?", 1)[1]).items()}
        _oauth = OAUTH.route("GET", path, _qs, self.headers, b"")
        if _oauth is not None:
            self._send_raw(*_oauth)
            return
        if path == "/health":
            if not self._guard():
                return
            tool_count = len(TOOLS_V2) if is_v2_schema_enabled() else len(M.TOOLS)
            self._send(200, {
                "ok": True, "name": M.NAME, "version": M.VERSION,
                "protocol": M.PROTO, "tools": tool_count,
                "repo": str(HERE.parent), "python": sys.version.split()[0],
                "uptime_s": round(time.time() - START, 1),
                "pid": os.getpid(),
                "resources": SCHEDULER.snapshot(),
            })
            return
        if path == "/mcp":
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._send(404, {"error": "no such path: %s" % path})

    def do_POST(self):
        path = self.path.split("?")[0]
        if path != "/mcp":
            try:
                _len = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                _len = 0
            _body = self.rfile.read(_len) if 0 < _len <= MAX_BODY else b""
            _resp = OAUTH.route("POST", path, {}, self.headers, _body)
            if _resp is not None:
                self._send_raw(*_resp)
            else:
                self._send(404, {"error": "no such path: %s" % path})
            return
        if not self._guard():
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            self._send(400, {"jsonrpc": "2.0", "id": None,
                             "error": {"code": -32600, "message": "empty body"}})
            return
        if length > MAX_BODY:
            self.close_connection = True
            self._send(413, {"jsonrpc": "2.0", "id": None,
                             "error": {"code": -32600, "message": "body too large"}})
            return
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._send(400, _json_body(raw))
            return

        access_token = getattr(self, "_access_token", None)
        status, reply = dispatch(payload, getattr(self, "_profile", "runner"),
                                getattr(self, "_user", "anon"), apps=self.server.apps,
                                access_token=access_token)
        extra = {}
        head = payload[0] if isinstance(payload, list) and payload else payload
        if isinstance(head, dict) and head.get("method") == "initialize":
            extra["Mcp-Session-Id"] = uuid.uuid4().hex
        if reply is None:
            self._send(202, None, extra)
        else:
            self._send(status, reply, extra)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, token="", quiet=False, enable_ui=False):
        super().__init__(addr, handler)
        self.token = token
        self.quiet = quiet
        self.apps = Apps(M, W) if enable_ui else None


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="MCP server for the mlog toolchain, over HTTP.")
    ap.add_argument("--bind", default="127.0.0.1",
                    help="address to listen on (default 127.0.0.1; use 0.0.0.0 in a container)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--token", default=os.environ.get("MLOG_MCP_TOKEN", ""),
                    help="require `Authorization: Bearer <token>` (env: MLOG_MCP_TOKEN)")
    ap.add_argument("--insecure", action="store_true",
                    help="allow a non-loopback bind without a token (do not do this)")
    ap.add_argument("--quiet", action="store_true", help="no access log")
    ap.add_argument("--enable-ui", action="store_true", help="expose opt-in ChatGPT MCP Apps tools and resources")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    loopback = args.bind in ("127.0.0.1", "::1", "localhost")
    if not loopback and not args.token and not args.insecure:
        print("refusing to bind %s without --token: mlog_sim executes caller-supplied "
              "programs, so an open port is an open executor (pass --insecure to override)"
              % args.bind, file=sys.stderr)
        return 2
    try:
        httpd = Server((args.bind, args.port), Handler, token=args.token, quiet=args.quiet,
                       enable_ui=args.enable_ui)
    except OSError as exc:
        print("cannot listen on %s:%d: %s" % (args.bind, args.port, exc), file=sys.stderr)
        return 1
    host, port = httpd.server_address[:2]
    tool_count = len(TOOLS_V2) if is_v2_schema_enabled() else len(M.TOOLS)
    print(json.dumps({"listening": "http://%s:%d/mcp" % (host, port),
                      "health": "http://%s:%d/health" % (host, port),
                      "tools": tool_count, "auth": bool(args.token),
                      "protocol": M.PROTO}, ensure_ascii=False), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:  # pragma: no cover - a crash here should be loud
        traceback.print_exc()
        raise
