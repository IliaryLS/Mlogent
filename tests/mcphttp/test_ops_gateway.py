"""Persistent schema, discovery and fail-closed gateway regressions."""
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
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
        for tool in tools:
            self.assertEqual(tool["_meta"]["securitySchemes"], [{
                "type": "oauth2", "scopes": ["mcp", "ops:diagnostics"],
            }])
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


class OpsGatewayConfigurationTests(unittest.TestCase):
    def write_config(self, root, *, service_instance="primary"):
        path = root / "ops-gateway.json"
        path.write_text(json.dumps({
            "enabled": True,
            "socket_path": "/run/mlogent-server-runtime/ops.sock",
            "service_instance": service_instance,
        }), encoding="utf-8")
        os.chmod(path, 0o600)
        return path

    def test_shared_workspace_default_is_not_loaded(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(gateway._configuration())

    @unittest.skipUnless(os.name == "posix", "trusted file mode checks require POSIX")
    def test_only_matching_instance_with_trusted_config_and_parent_enables_ops(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            os.chmod(root, 0o700)
            config = self.write_config(root)
            with patch.dict(os.environ, {
                gateway.CONFIG_PATH_ENV: str(config),
                gateway.SERVICE_INSTANCE_ENV: "primary",
            }, clear=True):
                self.assertEqual(gateway._configuration(),
                                 "/run/mlogent-server-runtime/ops.sock")

            with patch.dict(os.environ, {
                gateway.CONFIG_PATH_ENV: str(config),
                gateway.SERVICE_INSTANCE_ENV: "public",
            }, clear=True):
                self.assertIsNone(gateway._configuration())

            config.write_text(json.dumps({
                "enabled": True,
                "socket_path": "/run/mlogent-server-runtime/ops.sock",
                "service_instance": "disabled",
            }), encoding="utf-8")
            with patch.dict(os.environ, {
                gateway.CONFIG_PATH_ENV: str(config),
                gateway.SERVICE_INSTANCE_ENV: "disabled",
            }, clear=True):
                self.assertIsNone(gateway._configuration())

            with patch.dict(os.environ, {
                gateway.CONFIG_PATH_ENV: config.name,
                gateway.SERVICE_INSTANCE_ENV: "primary",
            }, clear=True):
                self.assertIsNone(gateway._configuration())

    @unittest.skipUnless(os.name == "posix", "trusted file mode checks require POSIX")
    def test_writable_parent_file_and_symlink_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = self.write_config(root)
            env = {
                gateway.CONFIG_PATH_ENV: str(config),
                gateway.SERVICE_INSTANCE_ENV: "primary",
            }
            os.chmod(root, 0o770)
            with patch.dict(os.environ, env, clear=True):
                self.assertIsNone(gateway._configuration())

            os.chmod(root, 0o700)
            os.chmod(config, 0o660)
            with patch.dict(os.environ, env, clear=True):
                self.assertIsNone(gateway._configuration())

            os.chmod(config, 0o600)
            alias = root / "ops-gateway-alias.json"
            alias.symlink_to(config)
            env[gateway.CONFIG_PATH_ENV] = str(alias)
            with patch.dict(os.environ, env, clear=True):
                self.assertIsNone(gateway._configuration())

    @unittest.skipUnless(os.name == "posix", "POSIX ownership metadata required")
    def test_trusted_metadata_rejects_foreign_owner_or_group_world_write(self):
        class Metadata:
            st_uid = os.geteuid() + 1
            st_mode = stat.S_IFREG | 0o600

        self.assertFalse(gateway._trusted_metadata(Metadata()))
        Metadata.st_uid = os.geteuid()
        Metadata.st_mode = stat.S_IFREG | 0o660
        self.assertFalse(gateway._trusted_metadata(Metadata()))

    def test_systemd_defaults_off_and_has_separate_opt_in_dropin(self):
        service = (ROOT / "deploy" / "mlogent-mcp.service").read_text(encoding="utf-8")
        opt_in = (ROOT / "deploy" / "ops-enabled-instance.conf").read_text(encoding="utf-8")
        example_env = (ROOT / "deploy" / "ops-gateway.env.example").read_text(encoding="utf-8")
        example_config = json.loads(
            (ROOT / "deploy" / "ops-gateway.example.json").read_text(encoding="utf-8"))
        self.assertIn("/tools/mlog_mcp_http_profiles.py", service)
        self.assertIn("User=mlog", service)
        self.assertIn("Group=mlog", service)
        self.assertIn("EnvironmentFile=/etc/mlogent/mcp.env", service)
        self.assertIn("ReadWritePaths=/opt/mlogent/out", service)
        self.assertIn("Environment=MLOG_OPS_SERVICE_INSTANCE=disabled", service)
        self.assertNotIn("MLOG_OPS_GATEWAY_CONFIG", service)
        self.assertIn("Environment=MLOG_OPS_SERVICE_INSTANCE=main", opt_in)
        self.assertIn("EnvironmentFile=/etc/mlogent/ops-gateway.env", opt_in)
        self.assertIn("SupplementaryGroups=mlogent-ops-gateway", opt_in)
        self.assertIn("MLOG_OPS_GATEWAY_CONFIG=/etc/mlogent/ops-gateway.json", example_env)
        self.assertEqual(example_config["service_instance"], "main")
        self.assertEqual(set(example_config), {"enabled", "socket_path", "service_instance"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
