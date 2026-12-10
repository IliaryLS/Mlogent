"""Persistent schema, discovery and fail-closed gateway regressions."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import mlog_ops_gateway as gateway
import mlog_ops_transport as transport


def capabilities(*, degraded=False):
    return {
        "actions": {"uptime": {}}, "max_timeout": 30,
        "result_retention_seconds": 300,
        "request_deduplication_seconds": 900,
        "degraded": degraded, "accepting_tasks": not degraded,
    }


class OpsGatewayTests(unittest.TestCase):
    def test_seven_tool_schemas_are_closed_and_inputs_are_strict(self):
        self.assertEqual(set(gateway.TOOLS), {
            transport.EXEC, transport.START, transport.STATUS, transport.READ,
            transport.CANCEL, transport.LIST, transport.CAPABILITIES,
        })
        for name, definition in gateway._TOOLS_BY_NAME.items():
            self.assertFalse(definition["inputSchema"]["additionalProperties"], name)

        valid_exec = {"action": "uptime", "args": {}, "timeout": 10,
                      "request_id": "stable-id"}
        self.assertTrue(gateway._validate(transport.EXEC, valid_exec))
        self.assertTrue(gateway._validate(transport.START, valid_exec))
        self.assertFalse(gateway._validate(transport.EXEC, {**valid_exec, "subject": "forged"}))
        self.assertFalse(gateway._validate(transport.EXEC, {**valid_exec, "timeout": True}))
        self.assertFalse(gateway._validate(transport.EXEC, {
            **valid_exec, "action": "service_logs", "args": {"unit": "x.service"},
        }))
        self.assertTrue(gateway._validate(transport.EXEC, {
            **valid_exec, "action": "service_status", "args": {"unit": "ssh.service"},
        }))
        self.assertFalse(gateway._validate(transport.READ, {
            "task_id": "a" * 32, "stream": "stdout", "cursor": 0,
            "limit": 32, "scope": "ops:diagnostics",
        }))

    def test_discovery_is_authorized_and_degraded_runtime_hides_new_execution(self):
        allowed = lambda: True
        with patch.object(gateway, "_exchange", return_value={
                "ok": True, "result": capabilities(degraded=True)}):
            tools = gateway.catalog("trusted-subject", allowed)
        names = {tool["name"] for tool in tools}
        self.assertNotIn(transport.EXEC, names)
        self.assertNotIn(transport.START, names)
        self.assertTrue({transport.STATUS, transport.READ, transport.CANCEL,
                         transport.LIST, transport.CAPABILITIES} <= names)

        with patch.object(gateway, "_exchange") as exchange:
            self.assertEqual(gateway.catalog("trusted-subject", lambda: False), [])
            exchange.assert_not_called()

    def test_direct_call_rechecks_authorization_and_maps_unknown_outcome(self):
        with patch.object(gateway, "_exchange") as exchange:
            ok, denied = gateway.call(transport.CAPABILITIES, {}, "trusted-subject", lambda: False)
            self.assertFalse(ok)
            self.assertEqual(denied["error"], "forbidden")
            exchange.assert_not_called()

        with patch.object(gateway, "_exchange") as exchange:
            ok, invalid = gateway.call(transport.EXEC, {
                "action": "uptime", "args": {}, "timeout": 5,
                "request_id": "request", "subject": "attacker",
            }, "trusted-subject", lambda: True)
            self.assertFalse(ok)
            self.assertEqual(invalid["error"], "invalid_arguments")
            exchange.assert_not_called()

        with patch.object(gateway, "_exchange", side_effect=transport.OpsTransportError(
                "timeout", outcome_unknown=True)) as exchange:
            ok, unknown = gateway.call(transport.EXEC, {
                "action": "uptime", "args": {}, "timeout": 5,
                "request_id": "request",
            }, "trusted-subject", lambda: True)
        self.assertFalse(ok)
        self.assertEqual(unknown["error"], "timeout")
        self.assertTrue(unknown["outcome_unknown"])
        exchange.assert_called_once_with(transport.EXEC, "trusted-subject", {
            "action": "uptime", "args": {}, "timeout": 5,
            "request_id": "request",
        })


if __name__ == "__main__":
    unittest.main(verbosity=2)
