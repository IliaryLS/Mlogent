"""Tests for consolidated 8-tool MCP v2 surface, authoritative handler registry coverage, and ACL boundaries."""
from __future__ import annotations

import base64
import contextlib
import json
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
_TMP = tempfile.TemporaryDirectory(prefix="mlog-v2-surface-")
os.environ.setdefault("MLOG_RESOURCE_DB", str(Path(_TMP.name) / "scheduler.sqlite3"))
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import mlog_acl  # noqa: E402
import mlog_mcp  # noqa: E402
import mlog_mcp_http_profiles  # noqa: E402
import mlog_resource_policy  # noqa: E402
import mlog_resource_scheduler  # noqa: E402
import world_mcp  # noqa: E402
from mlogent.mcp.apps import Apps, NAMES as APPS_TOOL_NAMES  # noqa: E402
from mlogent.mcp.router import (  # noqa: E402
    LEGACY_TOOL_ALIASES,
    MCP_APPS_TOOLS,
    TOOLS_V2,
    V2_SUBACTION_TO_HANDLER,
    dispatch_v2_tool,
    normalize_profile_acl,
    normalize_tool_call,
    registry_coverage_report,
    select_tools_catalog,
    select_tools_catalog_with_world,
)


class V2ToolConsolidationTests(unittest.TestCase):
    def test_v2_catalog_exposes_exact_eight_public_tools_and_preserves_v1_fallback(self):
        names = [tool["name"] for tool in TOOLS_V2]
        self.assertEqual(
            names,
            [
                "mlog_kb",
                "mlog_analyze",
                "mlog_code",
                "mlog_sim",
                "mlog_schem",
                "mlog_world_read",
                "mlog_world_write",
                "mlog_ops",
            ],
        )
        self.assertEqual(len(names), 8)
        with patch.dict(os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v1"}):
            v1_cat = select_tools_catalog(mlog_mcp.TOOLS)
            self.assertEqual(len(v1_cat), len(mlog_mcp.TOOLS))
            self.assertIn("mlog_gen", [t["name"] for t in v1_cat])
        with patch.dict(os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}):
            v2_names = [tool["name"] for tool in
                        select_tools_catalog_with_world(mlog_mcp.TOOLS, world_mcp.TOOLS)]
            self.assertIn("mlog_world_read", v2_names)
            self.assertIn("world_logic_vars", v2_names)
            self.assertNotIn("world_status", v2_names)

    def test_numeric_jump_check_guides_existing_decode_without_changing_severity(self):
        path = str(ROOT / "tests" / "cases" / "numeric-jump.mlog")
        for mode in ("check", "full"):
            handled, result = dispatch_v2_tool(
                "mlog_analyze", {"mode": mode, "path": path}, mlog_module=mlog_mcp)
            self.assertTrue(handled)
            rec = (result["check"] if mode == "full" else result)[0]
            self.assertGreater(rec["counts"]["INFO"], 0)
            self.assertNotIn("findings", rec)
            self.assertIn("mlog_schem(mode='decode'", rec["next_steps"][0])
            self.assertIn("safe_to_recompile", rec["next_steps"][0])
        _, result = dispatch_v2_tool(
            "mlog_analyze", {"mode": "check", "path": path, "level": "diagnostics"},
            mlog_module=mlog_mcp)
        finding = next(f for f in result[0]["findings"] if f["code"] == "numeric-jump")
        self.assertEqual(finding["sev"], "INFO")
        self.assertIn("mlog_schem(mode='decode')", finding["msg"])
        _, labeled = dispatch_v2_tool(
            "mlog_analyze", {"mode": "check", "path": str(ROOT / "tests" / "cases" / "numeric-jump-ok.mlog")},
            mlog_module=mlog_mcp)
        self.assertNotIn("next_steps", labeled[0])

    def test_stdio_v1_v2_catalogs_and_real_world_dispatch(self):
        def stdio_reply(request, version):
            output = io.StringIO()
            with patch.dict(os.environ, {"MLOG_MCP_SCHEMA_VERSION": version}), \
                    contextlib.redirect_stdout(output):
                mlog_mcp.handle(request)
            return json.loads(output.getvalue())

        v2_list = stdio_reply({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, "v2")
        v2_names = [tool["name"] for tool in v2_list["result"]["tools"]]
        self.assertEqual([name for name in v2_names if name in {tool["name"] for tool in TOOLS_V2}],
                         [tool["name"] for tool in TOOLS_V2])
        self.assertIn("world_logic_vars", v2_names)
        self.assertNotIn("mlog_signature_request", v2_names)

        v1_list = stdio_reply({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, "v1")
        v1_names = [tool["name"] for tool in v1_list["result"]["tools"]]
        self.assertEqual(v1_names[:len(mlog_mcp.TOOLS)], [t["name"] for t in mlog_mcp.TOOLS])
        self.assertIn("mlog_gen", v1_names)
        self.assertNotIn("mlog_world_read", v1_names)
        self.assertIn("world_logic", v1_names)

        world_call = stdio_reply({
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "mlog_world_read", "arguments": {"target": "status"}},
        }, "v2")
        self.assertTrue(world_call["result"]["isError"])
        world_error = world_call["result"]["content"][0]["text"]
        self.assertIn("WorldError", world_error)
        self.assertTrue("没有运行中的世界" in world_error or "连不上世界控制口" in world_error)

    def test_http_and_stdio_catalog_fallbacks_match_for_v1_and_v2(self):
        for version in ("v1", "v2"):
            with self.subTest(version=version), patch.dict(
                os.environ, {"MLOG_MCP_SCHEMA_VERSION": version}
            ):
                stdio_output = io.StringIO()
                with contextlib.redirect_stdout(stdio_output):
                    mlog_mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
                stdio_catalog = json.loads(stdio_output.getvalue())["result"]["tools"]
                status, http_reply = mlog_mcp_http_profiles.dispatch(
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                    profile="runner",
                )
                self.assertEqual(status, 200)
                http_catalog = http_reply["result"]["tools"]
                self.assertEqual(
                    [tool["name"] for tool in http_catalog],
                    [tool["name"] for tool in stdio_catalog],
                )

    def test_processors_include_code_requires_final_world_handler_grant(self):
        with tempfile.TemporaryDirectory(prefix="mlog-v2-world-code-acl-") as temp:
            users_file = Path(temp) / "users.json"
            users_file.write_text(json.dumps({
                "static_profile": "logic_only",
                "profiles": {
                    "logic_only": {"label": "logic only", "rpm": 30,
                                   "tools": ["world_logic"]},
                },
            }), encoding="utf-8")
            payload = {
                "jsonrpc": "2.0", "id": 21, "method": "tools/call",
                "params": {"name": "mlog_world_read", "arguments": {
                    "target": "processors", "x": 3, "y": 4, "include_code": True,
                }},
            }
            with patch.object(mlog_acl, "USERS_FILE", str(users_file)), patch.dict(
                os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}
            ), patch.object(world_mcp, "handle") as world_handle:
                status, reply = mlog_mcp_http_profiles.dispatch(
                    payload, profile="logic_only", principal="logic-only-principal")
            self.assertEqual(status, 200)
            self.assertTrue(reply["result"]["isError"])
            self.assertIn("world_logic_code", reply["result"]["content"][0]["text"])
            world_handle.assert_not_called()

    def test_processors_include_code_requires_complete_coordinates_and_defaults_off(self):
        read_tool = next(tool for tool in TOOLS_V2 if tool["name"] == "mlog_world_read")
        self.assertFalse(read_tool["inputSchema"]["properties"]["include_code"]["default"])

        routed = []
        adapter = lambda handler: lambda arguments: routed.append((handler, arguments)) or {"ok": True}
        handled, result = dispatch_v2_tool(
            "mlog_world_read", {"target": "processors"},
            mlog_module=mlog_mcp, world_adapter=adapter,
        )
        self.assertTrue(handled)
        self.assertEqual(result, {"ok": True})
        self.assertEqual(routed, [("world_logic", {})])

        for arguments in (
            {"target": "processors", "include_code": True},
            {"target": "processors", "include_code": True, "x": 3},
            {"target": "processors", "include_code": True, "y": 4},
            {"target": "processors", "include_code": "false", "x": 3, "y": 4},
        ):
            message = "must be a boolean" if type(arguments["include_code"]) is not bool else \
                "requires both processor coordinates x and y"
            with self.subTest(arguments=arguments), self.assertRaisesRegex(ValueError, message):
                dispatch_v2_tool(
                    "mlog_world_read", arguments,
                    mlog_module=mlog_mcp, world_adapter=adapter,
                )

    def test_non_string_routing_selectors_fail_before_http_or_stdio_dispatch(self):
        invalid_arguments = [
            {"mode": []},
            {"mode": {}},
            {"mode": True},
            {"mode": 1},
        ]
        for idx, arguments in enumerate(invalid_arguments, start=1):
            request = {
                "jsonrpc": "2.0", "id": idx, "method": "tools/call",
                "params": {"name": "mlog_sim", "arguments": arguments},
            }
            with self.subTest(transport="http", arguments=arguments), patch.dict(
                os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}
            ):
                status, http_reply = mlog_mcp_http_profiles.dispatch(
                    request, profile="runner", principal="invalid-selector-test")
                self.assertEqual(status, 200)
                self.assertEqual(http_reply["error"]["code"], -32602)

            with self.subTest(transport="stdio", arguments=arguments), patch.dict(
                os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}
            ):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    mlog_mcp.handle(request)
                stdio_reply = json.loads(output.getvalue())
                self.assertEqual(stdio_reply["error"]["code"], -32602)

    def test_mlog_kb_read_uses_effective_action_for_acl_and_rejects_conflicts(self):
        with tempfile.TemporaryDirectory(prefix="mlog-v2-kb-search-only-") as temp:
            users_file = Path(temp) / "users.json"
            users_file.write_text(json.dumps({
                "static_profile": "kb_search_only",
                "profiles": {
                    "kb_search_only": {
                        "label": "KB search only", "rpm": 30,
                        "tools": ["mlog_kb"],
                        "tool_actions": {"mlog_kb": ["knowledge", "all"]},
                    },
                },
            }), encoding="utf-8")
            read_args = {
                "action": "read", "kind": "knowledge",
                "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            }
            self.assertEqual(normalize_tool_call("mlog_kb", read_args).sub_action, "read")

            with patch.object(mlog_acl, "USERS_FILE", str(users_file)), patch.dict(
                os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}
            ), patch.dict(mlog_mcp.HANDLERS) as handlers:
                # The built-in Reader still supports evidence reads after Search.
                self.assertTrue(mlog_acl.allows("reader", "mlog_kb", read_args))
                read_handler = MagicMock(return_value={"status": "should-not-run"})
                handlers["mlog_kb"] = read_handler
                reader_status, reader_reply = mlog_mcp_http_profiles.dispatch({
                    "jsonrpc": "2.0", "id": 13, "method": "tools/call",
                    "params": {"name": "mlog_kb", "arguments": read_args},
                }, profile="reader", principal="reader-search-read-test")
                self.assertEqual(reader_status, 200)
                self.assertFalse(reader_reply["result"]["isError"])
                read_handler.assert_called_once_with({
                    "action": "read", "evidence_ref": read_args["evidence_ref"],
                })
                read_handler.reset_mock()
                status, denied = mlog_mcp_http_profiles.dispatch({
                    "jsonrpc": "2.0", "id": 14, "method": "tools/call",
                    "params": {"name": "mlog_kb", "arguments": read_args},
                }, profile="kb_search_only", principal="kb-search-only-test")
                self.assertEqual(status, 200)
                self.assertTrue(denied["result"]["isError"])
                read_handler.assert_not_called()

        contradictory_calls = (
            {"action": "search", "kind": "read", "query": "Mindustry"},
            {"action": "read", "kind": "search", "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx"},
        )
        with patch.object(mlog_acl, "USERS_FILE", str(users_file)), patch.dict(
            os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}
        ):
            for idx, contradictory in enumerate(contradictory_calls, start=15):
                with self.subTest(arguments=contradictory):
                    with self.assertRaisesRegex(ValueError, "conflicts with action"):
                        normalize_tool_call("mlog_kb", contradictory)
                    request = {
                        "jsonrpc": "2.0", "id": idx, "method": "tools/call",
                        "params": {"name": "mlog_kb", "arguments": contradictory},
                    }
                    status, http_reply = mlog_mcp_http_profiles.dispatch(
                        request, profile="runner", principal="kb-conflict-test")
                    self.assertEqual(status, 200)
                    self.assertEqual(http_reply["error"]["code"], -32602)
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        mlog_mcp.handle(request)
                    self.assertEqual(json.loads(output.getvalue())["error"]["code"], -32602)

    def test_authoritative_handler_registry_completeness_and_zero_uncovered(self):
        world_handlers = getattr(mlog_mcp_http_profiles.W, "HANDLERS", None)
        report = registry_coverage_report(mlog_mcp.HANDLERS, world_handlers)

        # Every current core MCP handler is represented by the V2 registry.
        self.assertEqual(report["mlog_handlers_total"], len(mlog_mcp.HANDLERS))
        self.assertEqual(report["mapped_mlog_count"], len(mlog_mcp.HANDLERS))
        self.assertEqual(report["passthrough_mlog_handlers"], [])

        # Zero broken V2 sub-operation targets (every V2 target resolves to a real handler)
        self.assertEqual(report["uncovered_count"], 0, report["broken_v2_targets"])

        # Every mapped V1 handler in mlog_mcp.HANDLERS actually exists and is callable
        for (v2_tool, sub), (domain, handler_key) in V2_SUBACTION_TO_HANDLER.items():
            if domain == "mlog":
                self.assertIn(handler_key, mlog_mcp.HANDLERS, f"{v2_tool}:{sub} -> {handler_key}")
                self.assertTrue(callable(mlog_mcp.HANDLERS[handler_key]))
            elif world_handlers is not None:
                self.assertIn(handler_key, world_handlers, f"{v2_tool}:{sub} -> {handler_key}")
                self.assertTrue(callable(world_handlers[handler_key]))

        # MCP Apps tools match Apps.NAMES and are isolated from mlog_mcp.HANDLERS
        self.assertEqual(MCP_APPS_TOOLS, APPS_TOOL_NAMES)
        for app_tool in MCP_APPS_TOOLS:
            self.assertNotIn(app_tool, mlog_mcp.HANDLERS)

    def test_passthrough_legacy_world_tools_are_preserved_without_silent_drop(self):
        # Unconsolidated world tools (e.g. world_logic_vars) remain discoverable & callable
        # when explicitly granted in a profile, and map to 'world' resource leases.
        folded = normalize_profile_acl({"tools": ["world_status", "world_logic_vars"]})
        self.assertEqual(folded["tools"], ["mlog_world_read"])
        self.assertEqual(folded["passthrough_tools"], ["world_logic_vars"])

        with tempfile.TemporaryDirectory(prefix="mlog-v2-pass-") as temp:
            users_file = Path(temp) / "users.json"
            users_file.write_text(
                json.dumps({
                    "static_profile": "world_custom",
                    "profiles": {
                        "world_custom": {
                            "label": "World Custom",
                            "rpm": 30,
                            "tools": ["world_status", "world_logic_vars"],
                        },
                    },
                }),
                encoding="utf-8",
            )
            with patch.object(mlog_acl, "USERS_FILE", str(users_file)):
                self.assertTrue(mlog_acl.allows("world_custom", "world_logic_vars"))
                self.assertTrue(mlog_acl.can_discover_tool("world_custom", "world_logic_vars"))
                self.assertFalse(mlog_acl.allows("world_custom", "world_js"))

                with patch.dict(os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}):
                    status_list, listed = mlog_mcp_http_profiles.dispatch(
                        {"jsonrpc": "2.0", "id": 54, "method": "tools/list"},
                        profile="world_custom",
                    )
                    self.assertEqual(status_list, 200)
                    listed_names = [tool["name"] for tool in listed["result"]["tools"]]
                    self.assertIn("mlog_world_read", listed_names)
                    self.assertIn("world_logic_vars", listed_names)

                    status, reply = mlog_mcp_http_profiles.dispatch(
                        {
                            "jsonrpc": "2.0",
                            "id": 55,
                            "method": "tools/call",
                            "params": {"name": "world_logic_vars", "arguments": {"x": 1, "y": 2}},
                        },
                        profile="world_custom",
                        principal="passthrough-test",
                    )
                    self.assertEqual(status, 200)
                    self.assertTrue(reply["result"]["isError"])
                    world_error = reply["result"]["content"][0]["text"]
                    self.assertIn("WorldError", world_error)
                    self.assertTrue("没有运行中的世界" in world_error or "连不上世界控制口" in world_error)

    def test_discovery_vs_execution_acl_separation_for_partial_subaction_profiles(self):
        # A user with only `mlog_gen` permission MUST discover `mlog_code` in `tools/list`
        # (with `action` enum pruned to ["generate"]), and can ONLY execute `generate`.
        with tempfile.TemporaryDirectory(prefix="mlog-v2-acl-") as temp:
            users_file = Path(temp) / "users.json"
            users_file.write_text(
                json.dumps({
                    "static_profile": "gen_only",
                    "profiles": {
                        "gen_only": {"label": "Gen Only", "rpm": 30, "tools": ["mlog_gen"]},
                    },
                }),
                encoding="utf-8",
            )
            with patch.object(mlog_acl, "USERS_FILE", str(users_file)), patch.dict(
                os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}
            ):
                self.assertTrue(mlog_acl.can_discover_tool("gen_only", "mlog_code"))
                self.assertTrue(mlog_acl.allows("gen_only", "mlog_gen"))
                self.assertTrue(mlog_acl.allows("gen_only", "mlog_code", {"action": "generate"}))
                self.assertFalse(mlog_acl.allows("gen_only", "mlog_code", {"action": "compile"}))
                self.assertFalse(mlog_acl.allows("gen_only", "mindcode_compile", {"source": "end;"}))

                status, listed = mlog_mcp_http_profiles.dispatch(
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    profile="gen_only",
                )
                self.assertEqual(status, 200)
                tools = listed["result"]["tools"]
                self.assertEqual([t["name"] for t in tools], ["mlog_code"])
                self.assertEqual(tools[0]["inputSchema"]["properties"]["action"]["enum"], ["generate"])

                # Execution of `compile` fails closed before reaching compiler
                _, denied = mlog_mcp_http_profiles.dispatch(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "mlog_code", "arguments": {"action": "compile", "source": "end;"}},
                    },
                    profile="gen_only",
                    principal="gen-only-test",
                )
                self.assertTrue(denied["result"]["isError"])

    def test_legacy_v1_aliases_normalize_and_preserve_domain_action_fields(self):
        cases = [
            ("mlog_fetch", {"ref": "a123"}, "mlog_kb", "artifact", {"ref": "a123"}),
            ("mlog_fidelity", {"action": "show", "capability": "radars"}, "mlog_kb", "fidelity", {"action": "show", "capability": "radars"}),
            ("mlog_check", {"path": "demo.mlog"}, "mlog_analyze", "check", {"path": "demo.mlog"}),
            ("mlog_ir", {"path": "demo.mlog"}, "mlog_analyze", "ir", {"path": "demo.mlog"}),
            ("mlog_values", {"path": "demo.mlog"}, "mlog_analyze", "values", {"path": "demo.mlog"}),
            ("mlog_gen", {"logic": "end"}, "mlog_code", "generate", {"logic": "end"}),
            ("mindcode_compile", {"source": "end;", "map": True}, "mlog_code", "compile", {"source": "end;", "map": True}),
            ("mlog_validate", {"logic": "end"}, "mlog_sim", "validate", {"logic": "end"}),
            ("mlog_explore", {"action": "list"}, "mlog_sim", "explore", {"action": "list"}),
            ("mlog_extract", {"blueprint_code": "bXNjaA=="}, "mlog_schem", "decode", {"blueprint_code": "bXNjaA=="}),
            ("mlog_inject", {"mlog": "end"}, "mlog_schem", "encode", {"mlog": "end"}),
            ("mlog_revision", {"action": "rollback", "revision": "r1"}, "mlog_schem", "revision", {"action": "rollback", "revision": "r1"}),
            ("marker_from_svg", {"svg": "<svg/>"}, "mlog_schem", "marker_svg", {"svg": "<svg/>"}),
            ("world_status", {}, "mlog_world_read", "status", {}),
            ("world_logic", {"x": 1, "y": 2}, "mlog_world_read", "processors", {"x": 1, "y": 2}),
            ("world_buildings", {"block": "duo", "team": "sharded"}, "mlog_world_read", "blocks", {"block": "duo", "team": "sharded"}),
            ("world_players", {}, "mlog_world_read", "players", {}),
            ("world_inspect", {"x": 1, "y": 2}, "mlog_world_read", "processors", {"x": 1, "y": 2}),
            ("world_edit", {"code": "end"}, "mlog_world_write", "patch_logic", {"code": "end"}),
            ("world_logic_set", {"x": 1, "y": 2, "expected_revision": "a" * 64}, "mlog_world_write", "patch_logic", {"x": 1, "y": 2, "expected_revision": "a" * 64}),
            ("world_load", {"save": "demo.msav"}, "mlog_world_write", "load", {"save": "demo.msav"}),
            ("world_console", {"cmd": "status", "purpose": "read current server status"}, "mlog_world_write", "exec_cmd", {"cmd": "status", "purpose": "read current server status"}),
            ("world_switch_map", {"map": "ancient"}, "mlog_world_write", "switch_map", {"map": "ancient"}),
            ("mlog_task", {"action": "list"}, "mlog_ops", "task", {"action": "list"}),
        ]
        for raw_name, raw_args, expected_tool, expected_sub, expected_clean_args in cases:
            with self.subTest(alias=raw_name):
                self.assertIn(raw_name, LEGACY_TOOL_ALIASES)
                call = normalize_tool_call(raw_name, raw_args)
                self.assertEqual(call.canonical_tool, expected_tool)
                self.assertEqual(call.sub_action, expected_sub)
                self.assertEqual(call.legacy_name, raw_name)
                self.assertEqual(call.arguments, expected_clean_args)

    def test_world_v2_actions_adapt_to_real_handler_schemas(self):
        routed = []

        def adapter(name):
            def invoke(args):
                routed.append((name, dict(args)))
                return {"ok": True}
            return invoke

        cases = [
            ("mlog_world_read", {"target": "processors", "x": 17, "y": 24,
                                  "include_code": True},
             "world_logic_code", {"x": 17, "y": 24}),
            ("mlog_world_read", {"target": "processors", "radius": 12,
                                  "limit": 20, "include_code": False},
             "world_logic", {"radius": 12, "limit": 20}),
            ("mlog_world_read", {"target": "blocks", "x": 2, "y": 3,
                                  "block": "duo", "team": "sharded", "include_code": False},
             "world_buildings", {"x": 2, "y": 3, "block": "duo", "team": "sharded"}),
            ("mlog_world_write", {"action": "exec_cmd", "command": "status",
                                   "purpose": "read current server status"},
             "world_console", {"cmd": "status", "purpose": "read current server status"}),
            ("mlog_world_write", {"action": "patch_logic", "x": 4, "y": 5,
                                   "expected_revision": "a" * 64, "code": "end",
                                   "purpose": "update processor logic"},
             "world_logic_set", {"x": 4, "y": 5, "expected_revision": "a" * 64,
                                  "code": "end", "purpose": "update processor logic"}),
            ("mlog_world_write", {"action": "load", "save": "test-save",
                                   "purpose": "load isolated test save"},
             "world_load", {"name": "test-save", "purpose": "load isolated test save"}),
        ]
        for name, args, expected_handler, expected_args in cases:
            handled, out = dispatch_v2_tool(name, args, mlog_module=mlog_mcp,
                                            world_adapter=adapter)
            self.assertTrue(handled)
            self.assertEqual(out, {"ok": True})
            actual_handler, actual_args = routed.pop(0)
            self.assertEqual(actual_handler, expected_handler)
            self.assertEqual(actual_args, expected_args)
            self.assertIn(actual_handler, world_mcp.HANDLERS)
            spec = next(tool for tool in world_mcp.TOOLS if tool["name"] == actual_handler)
            schema = spec["inputSchema"]
            self.assertTrue(set(actual_args) <= set(schema.get("properties", {})))
            self.assertTrue(set(schema.get("required", [])) <= set(actual_args))

        with self.assertRaisesRegex(ValueError, "expected_revision"):
            dispatch_v2_tool(
                "mlog_world_write",
                {"action": "patch_logic", "x": 4, "y": 5, "code": "end",
                 "purpose": "update processor logic"},
                mlog_module=mlog_mcp,
                world_adapter=adapter,
            )
        with self.assertRaisesRegex(ValueError, "purpose"):
            dispatch_v2_tool(
                "mlog_world_write",
                {"action": "exec_cmd", "command": "status"},
                mlog_module=mlog_mcp,
                world_adapter=adapter,
            )

    def test_v1_domain_action_parameters_reach_actual_handlers_intact(self):
        mock_task = MagicMock(return_value={"count": 0, "tasks": []})
        mock_rev = MagicMock(return_value={"ok": True, "revision": "0" * 32})
        mock_svg = MagicMock(return_value={"mlog": "draw clear 0 0 0 0 0 0\n"})
        world_calls: list[tuple[str, dict]] = []

        def fake_world(tool_name):
            def _fn(args):
                world_calls.append((tool_name, dict(args)))
                return {"ok": True, "tool": tool_name}
            return _fn

        with patch.dict(
            mlog_mcp.HANDLERS,
            {
                "mlog_task": mock_task,
                "mlog_revision": mock_rev,
                "marker_from_svg": mock_svg,
            },
        ):
            ok_task, _ = dispatch_v2_tool("mlog_task", {"action": "list"}, mlog_module=mlog_mcp)
            self.assertTrue(ok_task)
            mock_task.assert_called_once_with({"action": "list"})

            ok_rev, _ = dispatch_v2_tool(
                "mlog_revision",
                {"action": "rollback", "revision": "0" * 32, "blueprint_code": "bXNjaA=="},
                mlog_module=mlog_mcp,
            )
            self.assertTrue(ok_rev)
            mock_rev.assert_called_once_with(
                {"action": "rollback", "revision": "0" * 32, "blueprint_code": "bXNjaA=="}
            )

            ok_svg, _ = dispatch_v2_tool("marker_from_svg", {"svg": "<svg/>"}, mlog_module=mlog_mcp)
            self.assertTrue(ok_svg)
            mock_svg.assert_called_once_with({"svg": "<svg/>"})

            world_cases = (
                ("world_start", "start", {"map": "arena"}, "world_start", {"map": "arena"}),
                ("world_scene", "scene", {"path": "scenes/test.json", "purpose": "load test scene"},
                 "world_scene", {"path": "scenes/test.json", "purpose": "load test scene"}),
                ("world_reset", "reset", {"map": "arena", "purpose": "reset isolated test world"},
                 "world_reset", {"map": "arena", "purpose": "reset isolated test world"}),
                ("world_load", "load", {"name": "arena", "purpose": "load isolated test save"},
                 "world_load", {"name": "arena", "purpose": "load isolated test save"}),
                ("world_switch_map", "switch_map", {"map": "arena", "purpose": "switch isolated test map"},
                 "world_switch_map", {"map": "arena", "purpose": "switch isolated test map"}),
            )
            for v1_world, v2_action, args, handler, expected_args in world_cases:
                ok_w, _ = dispatch_v2_tool(
                    v1_world, args, mlog_module=mlog_mcp, world_adapter=fake_world
                )
                self.assertTrue(ok_w)
                ok_w2, _ = dispatch_v2_tool(
                    "mlog_world_write",
                    {"action": v2_action, **args},
                    mlog_module=mlog_mcp,
                    world_adapter=fake_world,
                )
                self.assertTrue(ok_w2)

            self.assertEqual(
                world_calls,
                [(handler, expected_args)
                 for _, _, _, handler, expected_args in world_cases
                 for _ in range(2)],
            )

    def test_conflicting_routing_arguments_on_legacy_aliases_are_rejected(self):
        conflicts = [
            ("mlog_gen", {"action": "compile", "source": "end;"}),
            ("mlog_fetch", {"kind": "code", "query": "def"}),
            ("mlog_check", {"mode": "doctor"}),
            ("mlog_extract", {"mode": "encode", "mlog": "end"}),
            ("world_status", {"target": "processors"}),
            ("world_edit", {"action": "exec_cmd", "command": "stop"}),
        ]
        for alias, bad_args in conflicts:
            with self.subTest(alias=alias):
                with self.assertRaisesRegex(ValueError, "Conflicting routing argument"):
                    normalize_tool_call(alias, bad_args)
                self.assertFalse(mlog_acl.allows("runner", alias, bad_args))
                status, reply = mlog_mcp_http_profiles.dispatch(
                    {
                        "jsonrpc": "2.0",
                        "id": 77,
                        "method": "tools/call",
                        "params": {"name": alias, "arguments": bad_args},
                    },
                    profile="runner",
                    principal="conflict-test",
                )
                self.assertEqual(status, 200)
                self.assertEqual(reply["error"]["code"], -32602)

    def test_reader_field_allowlist_enforced_equally_across_v1_and_v2(self):
        for tool_name, args in (
            ("mlog_gen", {"source": "secret.mlog", "author": "alice"}),
            ("mlog_code", {"action": "generate", "source": "secret.mlog", "author": "alice"}),
            ("mlog_extract", {"path": "secret.msch"}),
            ("mlog_schem", {"mode": "decode", "path": "secret.msch"}),
            ("mlog_schem", {"mode": "decode", "blueprint_code": "bXNjaA==", "format": "mindcode"}),
            ("mlog_sim", {"mode": "simulate", "logic": "end", "ticks": 500}),
        ):
            with self.subTest(tool=tool_name, args=args):
                refusal = mlog_acl.argument_refusal("reader", tool_name, args)
                self.assertIsNotNone(refusal)

        self.assertIsNone(mlog_acl.argument_refusal("reader", "mlog_gen", {"logic": "end", "author": "alice"}))
        self.assertIsNone(
            mlog_acl.argument_refusal("reader", "mlog_code", {"action": "generate", "logic": "end", "author": "alice"})
        )

    def test_reader_cannot_run_diff_through_v1_alias_or_v2_mode(self):
        requests = (
            ("v1", "mlog_diff", {"path": "scenes/a.json"}),
            ("v2", "mlog_analyze", {"mode": "diff", "path": "scenes/a.json"}),
        )
        for schema, name, arguments in requests:
            with self.subTest(schema=schema, tool=name), patch.dict(
                os.environ, {"MLOG_MCP_SCHEMA_VERSION": schema}
            ):
                status, reply = mlog_mcp_http_profiles.dispatch(
                    {
                        "jsonrpc": "2.0",
                        "id": 101,
                        "method": "tools/call",
                        "params": {"name": name, "arguments": arguments},
                    },
                    profile="reader",
                    principal="reader-diff-acl-test",
                )
                self.assertEqual(status, 200)
                self.assertTrue(reply["result"]["isError"])
                self.assertIn("没有", reply["result"]["content"][0]["text"])

    def test_c2_mlog_kb_only_and_reader_boundaries_hold_on_v2_surface(self):
        with tempfile.TemporaryDirectory(prefix="mlog-v2-kb-only-") as temp:
            users_file = Path(temp) / "users.json"
            users_file.write_text(
                json.dumps({
                    "static_profile": "reader",
                    "profiles": {
                        "c2_mlog_kb_only": {
                            "label": "C2 mlog_kb only",
                            "rpm": 30,
                            "repo_code": False,
                            "tools": ["mlog_kb"],
                        },
                    },
                }),
                encoding="utf-8",
            )
            with patch.object(mlog_acl, "USERS_FILE", str(users_file)), patch.dict(
                os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}
            ):
                status, listed = mlog_mcp_http_profiles.dispatch(
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    profile="c2_mlog_kb_only",
                )
                self.assertEqual(status, 200)
                tools = listed["result"]["tools"]
                self.assertEqual([t["name"] for t in tools], ["mlog_kb"])
                self.assertNotIn("code", tools[0]["inputSchema"]["properties"]["kind"]["enum"])

                for idx, (tool_name, args) in enumerate(
                    [
                        ("mlog_code", {"action": "generate", "logic": "end"}),
                        ("mlog_sim", {"mode": "simulate", "logic": "end"}),
                        ("mlog_world_read", {"target": "status"}),
                        ("mlog_world_write", {"action": "exec_cmd", "command": "status"}),
                        ("mlog_gen", {"logic": "end"}),
                    ],
                    start=2,
                ):
                    _, denied = mlog_mcp_http_profiles.dispatch(
                        {
                            "jsonrpc": "2.0",
                            "id": idx,
                            "method": "tools/call",
                            "params": {"name": tool_name, "arguments": args},
                        },
                        profile="c2_mlog_kb_only",
                        principal="v2-acl-test",
                    )
                    self.assertTrue(denied["result"]["isError"])

                _, denied_code = mlog_mcp_http_profiles.dispatch(
                    {
                        "jsonrpc": "2.0",
                        "id": 99,
                        "method": "tools/call",
                        "params": {"name": "mlog_kb", "arguments": {"query": "def", "kind": "code"}},
                    },
                    profile="c2_mlog_kb_only",
                    principal="v2-acl-test",
                )
                self.assertTrue(denied_code["result"]["isError"])
                self.assertIn("没有", denied_code["result"]["content"][0]["text"])

    def test_mlog_ops_stays_internal_to_explicitly_authorized_profiles(self):
        with tempfile.TemporaryDirectory(prefix="mlog-v2-ops-acl-") as temp:
            users_file = Path(temp) / "users.json"
            users_file.write_text(json.dumps({
                "static_profile": "kb_only",
                "profiles": {"kb_only": {"label": "KB only", "rpm": 30,
                                           "tools": ["mlog_kb"]}},
            }), encoding="utf-8")
            with patch.object(mlog_acl, "USERS_FILE", str(users_file)), patch.dict(
                os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}
            ):
                _, listed = mlog_mcp_http_profiles.dispatch(
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, profile="kb_only")
                self.assertNotIn("mlog_ops", [tool["name"] for tool in listed["result"]["tools"]])
                _, denied = mlog_mcp_http_profiles.dispatch({
                    "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": "mlog_ops", "arguments": {"mode": "task", "action": "list"}},
                }, profile="kb_only", principal="ops-acl-test")
                self.assertTrue(denied["result"]["isError"])

    def test_same_name_v2_suboperations_are_not_intercepted_by_legacy_handlers(self):
        mock_fetch = MagicMock(return_value={"fetched": "a999"})
        mock_validate = MagicMock(return_value={"validated": True, "logic": "end"})
        with patch.dict(os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}), patch.dict(
            mlog_mcp.HANDLERS,
            {
                "mlog_fetch": mock_fetch,
                "mlog_validate": mock_validate,
            },
        ):
            status_kb, reply_kb = mlog_mcp_http_profiles.dispatch(
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {"name": "mlog_kb", "arguments": {"kind": "artifact", "ref": "a999"}},
                },
                profile="runner",
                principal="v2-same-name-test",
            )
            self.assertEqual(status_kb, 200)
            self.assertFalse(reply_kb["result"]["isError"])
            mock_fetch.assert_called_once_with({"ref": "a999"})
            self.assertEqual(json.loads(reply_kb["result"]["content"][0]["text"]), {"fetched": "a999"})

            status_sim, reply_sim = mlog_mcp_http_profiles.dispatch(
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {"name": "mlog_sim", "arguments": {"mode": "validate", "logic": "end"}},
                },
                profile="runner",
                principal="v2-same-name-test",
            )
            self.assertEqual(status_sim, 200)
            self.assertFalse(reply_sim["result"]["isError"])
            mock_validate.assert_called_once_with({"logic": "end"})
            self.assertEqual(
                json.loads(reply_sim["result"]["content"][0]["text"]),
                {"validated": True, "logic": "end"},
            )

    def test_simulation_runs_exactly_once_without_typeerror_retry(self):
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
        )
        calls: list[tuple[dict, bool]] = []

        def sim_with_images(args, *, images=None):
            calls.append((dict(args), images is not None))
            if images is not None:
                images.append({
                    "type": "image",
                    "mimeType": "image/png",
                    "data": base64.b64encode(png).decode("ascii"),
                })
            return {"vars": {"n": 7}, "mode": "ticks", "executed": True}

        def sim_without_images_raising_typeerror(args):
            calls.append((dict(args), False))
            raise TypeError("internal type error inside simulator")

        with patch.dict(os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}), patch.dict(
            mlog_mcp.HANDLERS, {"mlog_sim": sim_with_images}
        ):
            status, http_reply = mlog_mcp_http_profiles.dispatch(
                {
                    "jsonrpc": "2.0",
                    "id": 21,
                    "method": "tools/call",
                    "params": {
                        "name": "mlog_sim",
                        "arguments": {"mode": "simulate", "logic": "set n 7\nend\n", "marker_preview": True},
                    },
                },
                profile="runner",
                principal="v2-image-test",
            )
            self.assertEqual(status, 200)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0], ({"logic": "set n 7\nend\n", "marker_preview": True}, True))
            res = http_reply["result"]
            self.assertFalse(res["isError"])
            image_block = next(item for item in res["content"] if item["type"] == "image")
            self.assertEqual(base64.b64decode(image_block["data"]), png)

        calls.clear()
        with patch.dict(mlog_mcp.HANDLERS, {"mlog_sim": sim_without_images_raising_typeerror}):
            status_err, err_reply = mlog_mcp_http_profiles.dispatch(
                {
                    "jsonrpc": "2.0",
                    "id": 22,
                    "method": "tools/call",
                    "params": {"name": "mlog_sim", "arguments": {"mode": "simulate", "logic": "end"}},
                },
                profile="runner",
                principal="v2-no-retry-test",
            )
            self.assertEqual(status_err, 200)
            self.assertEqual(len(calls), 1)
            self.assertTrue(err_reply["result"]["isError"])
            self.assertIn("TypeError", err_reply["result"]["content"][0]["text"])

    def test_mcp_apps_signature_flow_works_with_v2_profile_acls(self):
        apps = Apps(mlog_mcp, mlog_mcp_http_profiles.W)
        with tempfile.TemporaryDirectory(prefix="mlog-v2-apps-") as temp:
            users_file = Path(temp) / "users.json"
            users_file.write_text(
                json.dumps({
                    "static_profile": "dev_v2",
                    "profiles": {
                        "dev_v2": {
                            "label": "V2 Developer",
                            "rpm": 60,
                            "tools": ["mlog_kb", "mlog_code", "mlog_schem", "mlog_signature_request", "mlog_signature_submit"],
                        },
                    },
                }),
                encoding="utf-8",
            )
            with patch.object(mlog_acl, "USERS_FILE", str(users_file)), patch.object(
                mlog_mcp, "_MCP_AUTHOR_CACHE", None
            ):
                status, req_reply = mlog_mcp_http_profiles.dispatch(
                    {
                        "jsonrpc": "2.0",
                        "id": 31,
                        "method": "tools/call",
                        "params": {
                            "name": "mlog_signature_request",
                            "arguments": {
                                "operation": "mlog_gen",
                                "arguments": {"logic": "print 1\njump 0 always 0\n", "name": "V2AppTest"},
                            },
                        },
                    },
                    profile="dev_v2",
                    principal="alice",
                    apps=apps,
                )
                self.assertEqual(status, 200)
                pending = json.loads(req_reply["result"]["content"][0]["text"])
                self.assertEqual(pending["status"], "pending")

                status2, sub_reply = mlog_mcp_http_profiles.dispatch(
                    {
                        "jsonrpc": "2.0",
                        "id": 32,
                        "method": "tools/call",
                        "params": {
                            "name": "mlog_signature_submit",
                            "arguments": {"request_id": pending["request_id"], "author": "V2Tester"},
                        },
                    },
                    profile="dev_v2",
                    principal="alice",
                    apps=apps,
                )
                self.assertEqual(status2, 200)
                completed = json.loads(sub_reply["result"]["content"][0]["text"])
                self.assertEqual(completed["status"], "complete")
                self.assertTrue(completed["result"]["signed"])

    def test_resource_policy_and_scheduler_recognize_v2_tools(self):
        self.assertEqual(mlog_resource_policy.category("mlog_code", {"action": "compile"}), "heavy")
        self.assertEqual(mlog_resource_policy.category("mlog_code", {"action": "generate"}), "bounded")
        self.assertEqual(mlog_resource_policy.category("mlog_sim", {"mode": "simulate"}), "heavy")
        self.assertEqual(mlog_resource_policy.category("mlog_world_write", {"action": "switch_map"}), "heavy")
        self.assertIn("ticks", mlog_resource_policy.refusal("mlog_sim", {"mode": "simulate", "ticks": 1801}))
        self.assertEqual(mlog_resource_policy.category("mlog_diff", {"path": "scenes/a.json"}), "heavy")
        self.assertEqual(mlog_resource_policy.category(
            "mlog_analyze", {"mode": "diff", "path": "scenes/a.json"}), "heavy")

        sim_reqs = mlog_resource_scheduler.requests_for_tool(
            "mlog_sim",
            {"mode": "simulate", "ticks": 60},
            task_id="t-sim",
            principal="alice",
            root=ROOT,
        )
        self.assertEqual(sim_reqs[0].resource_type, "simulation_pool")

        world_ro = mlog_resource_scheduler.requests_for_tool(
            "mlog_world_read",
            {"target": "status"},
            task_id="t-world-ro",
            principal="alice",
            root=ROOT,
        )
        self.assertEqual((world_ro[0].resource_type, world_ro[0].operation), ("world", "read"))

        v1_diff = mlog_resource_scheduler.requests_for_tool(
            "mlog_diff", {"path": "scenes/a.json"}, task_id="t-diff",
            principal="alice", root=ROOT)
        v2_diff = mlog_resource_scheduler.requests_for_tool(
            "mlog_analyze", {"mode": "diff", "path": "scenes/a.json"},
            task_id="t-diff", principal="alice", root=ROOT)
        lease_shape = lambda reqs: [
            (r.resource_type, r.resource_id, r.operation, r.capacity) for r in reqs]
        self.assertEqual(lease_shape(v1_diff), lease_shape(v2_diff))
        self.assertEqual({r.resource_type for r in v2_diff},
                         {"simulation_pool", "world", "artifact"})
        self.assertEqual(mlog_resource_policy.refusal(
            "mlog_diff", {"path": "a", "spec": {"blob": "x" * 530_000}}),
            mlog_resource_policy.refusal(
                "mlog_analyze", {"mode": "diff", "path": "a", "spec": {"blob": "x" * 530_000}}))
        self.assertIn("512 KiB", mlog_resource_policy.refusal(
            "mlog_diff", {"path": "a", "spec": {"blob": "x" * 530_000}}))
        self.assertIn("512 KiB", mlog_resource_policy.refusal(
            "mlog_analyze", {"mode": "diff", "path": "a", "spec": {"blob": "x" * 530_000}}))
        self.assertIn("512 KiB", mlog_resource_policy.refusal(
            "mlog_code", {"action": "compile", "source": "x" * 530_000}))
        with mlog_resource_scheduler.SCHEDULER.hold_many(v2_diff):
            self.assertTrue(mlog_resource_scheduler.SCHEDULER.owns_current_resource(
                "simulation_pool", "host"))
            self.assertTrue(mlog_resource_scheduler.SCHEDULER.owns_current_resource(
                "world", str(ROOT.resolve())))


if __name__ == "__main__":
    unittest.main(verbosity=2)
