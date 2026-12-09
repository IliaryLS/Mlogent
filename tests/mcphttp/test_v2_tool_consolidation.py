"""Tests for consolidated 8-tool MCP v2 surface, v1 backward compatibility, and ACL boundaries."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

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
from mlogent.mcp.apps import Apps  # noqa: E402
from mlogent.mcp.router import (  # noqa: E402
    LEGACY_TOOL_ALIASES,
    TOOLS_V2,
    dispatch_v2_tool,
    normalize_profile_acl,
    normalize_tool_call,
    select_tools_catalog,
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
                "mlog_sig_submit",
                "mlog_world_read",
                "mlog_world_write",
            ],
        )
        self.assertNotIn("mlog_ops", names)
        with patch.dict(os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v1"}):
            v1_cat = select_tools_catalog(mlog_mcp.TOOLS)
            self.assertEqual(len(v1_cat), len(mlog_mcp.TOOLS))
            self.assertIn("mlog_gen", [t["name"] for t in v1_cat])

    def test_legacy_v1_aliases_normalize_to_canonical_v2_calls(self):
        cases = [
            ("mlog_fetch", {"ref": "a123"}, "mlog_kb", "artifact"),
            ("mlog_check", {"path": "demo.mlog"}, "mlog_analyze", "check"),
            ("mlog_ir", {"path": "demo.mlog"}, "mlog_analyze", "ir"),
            ("mlog_values", {"path": "demo.mlog"}, "mlog_analyze", "values"),
            ("mlog_gen", {"logic": "end"}, "mlog_code", "generate"),
            ("mindcode_compile", {"source": "end;", "map": True}, "mlog_code", "compile"),
            ("mlog_validate", {"logic": "end"}, "mlog_sim", "validate"),
            ("mlog_schem_decode", {"schematic": "bXNjaA=="}, "mlog_schem", "decode"),
            ("mlog_schem_encode", {"mlog": "end"}, "mlog_schem", "encode"),
            ("world_status", {}, "mlog_world_read", "status"),
            ("world_inspect", {"x": 1, "y": 2}, "mlog_world_read", "processors"),
            ("world_edit", {"code": "end"}, "mlog_world_write", "patch_logic"),
            ("mlog_task", {"action": "list"}, "mlog_ops", "task"),
        ]
        for raw_name, raw_args, expected_tool, expected_action in cases:
            with self.subTest(alias=raw_name):
                self.assertIn(raw_name, LEGACY_TOOL_ALIASES)
                call = normalize_tool_call(raw_name, raw_args)
                self.assertEqual(call.canonical_tool, expected_tool)
                self.assertEqual(call.sub_action, expected_action)
                self.assertEqual(call.legacy_name, raw_name)
                if raw_name == "mindcode_compile":
                    self.assertTrue(call.arguments["source_map"])
                if raw_name == "mlog_schem_decode":
                    self.assertEqual(call.arguments["blueprint_code"], "bXNjaA==")

    def test_conflicting_routing_arguments_on_legacy_aliases_are_rejected(self):
        conflicts = [
            ("mlog_gen", {"action": "compile", "source": "end;"}),
            ("mlog_fetch", {"kind": "code", "query": "def"}),
            ("mlog_check", {"mode": "doctor"}),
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

    def test_legacy_profile_acl_folds_into_sub_action_allowlist(self):
        folded = normalize_profile_acl({
            "tools": ["mlog_gen"],
            "repo_code": False,
        })
        self.assertEqual(folded["tools"], ["mlog_code"])
        self.assertEqual(folded["tool_actions"]["mlog_code"], {"generate"})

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
            with patch.object(mlog_acl, "USERS_FILE", str(users_file)):
                self.assertTrue(mlog_acl.allows("gen_only", "mlog_gen"))
                self.assertTrue(mlog_acl.allows("gen_only", "mlog_code", {"action": "generate"}))
                self.assertFalse(mlog_acl.allows("gen_only", "mlog_code", {"action": "compile"}))
                self.assertFalse(mlog_acl.allows("gen_only", "mindcode_compile", {"source": "end;"}))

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
                self.assertEqual(denied_code["error"]["code"], -32602)

    def test_same_name_v2_suboperations_are_not_intercepted_by_legacy_handlers(self):
        with patch.dict(os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}):
            with patch.dict(
                mlog_mcp.HANDLERS,
                {
                    "mlog_fetch": lambda a: {"fetched": a["ref"]},
                    "mlog_validate": lambda a: {"validated": True, "logic": a.get("logic")},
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
                self.assertEqual(
                    json.loads(reply_sim["result"]["content"][0]["text"]),
                    {"validated": True, "logic": "end"},
                )

    def test_http_and_shared_v2_dispatcher_parity_and_simulation_image_response(self):
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
        )

        def fake_sim(args, *, images=None):
            self.assertNotIn("mode", args)
            if images is not None:
                images.append({
                    "type": "image",
                    "mimeType": "image/png",
                    "data": base64.b64encode(png).decode("ascii"),
                })
            return {"vars": {"n": 7}, "mode": "ticks", "executed": True}

        with patch.dict(os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}), patch.dict(
            mlog_mcp.HANDLERS, {"mlog_sim": fake_sim}
        ):
            handled, direct_out = dispatch_v2_tool(
                "mlog_sim",
                {"mode": "simulate", "logic": "set n 7\nend\n", "marker_preview": True},
                mlog_module=mlog_mcp,
            )
            self.assertTrue(handled)
            self.assertEqual(direct_out["vars"]["n"], 7)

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
            res = http_reply["result"]
            self.assertFalse(res["isError"])
            self.assertEqual(json.loads(res["content"][0]["text"]), direct_out)
            image_block = next(item for item in res["content"] if item["type"] == "image")
            self.assertEqual(base64.b64decode(image_block["data"]), png)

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
        self.assertIn("ticks", mlog_resource_policy.refusal("mlog_sim", {"mode": "simulate", "ticks": 1801}))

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
