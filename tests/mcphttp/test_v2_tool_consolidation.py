"""Tests for consolidated 8-tool MCP v2 surface, v1 backward compatibility, and ACL boundaries."""
from __future__ import annotations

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
from mlogent.mcp.router import (  # noqa: E402
    LEGACY_TOOL_ALIASES,
    TOOLS_V2,
    normalize_profile_acl,
    normalize_tool_call,
)


class V2ToolConsolidationTests(unittest.TestCase):
    def test_v2_catalog_exposes_exact_eight_public_tools(self):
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

    def test_http_dispatch_routes_v2_calls_to_underlying_handlers(self):
        with patch.dict(os.environ, {"MLOG_MCP_SCHEMA_VERSION": "v2"}), patch.object(
            mlog_mcp, "tool_check", return_value=[{"program": "inline", "counts": {"ERR": 0}}]
        ) as mock_check:
            status, reply = mlog_mcp_http_profiles.dispatch(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {"name": "mlog_analyze", "arguments": {"mode": "check", "path": "demo.mlog"}},
                },
                profile="runner",
                principal="v2-dispatch-test",
            )
            self.assertEqual(status, 200)
            self.assertFalse(reply["result"]["isError"])
            mock_check.assert_called_once()
            parsed = json.loads(reply["result"]["content"][0]["text"])
            self.assertEqual(parsed[0]["counts"]["ERR"], 0)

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
