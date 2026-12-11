from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import mlog_mcp_http_profiles as mcp_http  # noqa: E402
import mlog_oauth as oauth  # noqa: E402


class ModelScopeDistributionMaterialsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bundle = ROOT / "deploy" / "modelscope"
        cls.service = json.loads((bundle / "service-metadata.json").read_text(encoding="utf-8"))
        cls.connection = json.loads((bundle / "remote-connection.json").read_text(encoding="utf-8"))
        cls.verification = json.loads((bundle / "verification.json").read_text(encoding="utf-8"))

    def test_bilingual_metadata_has_existing_project_assets_and_endpoint(self):
        service = self.service
        self.assertEqual(service["schema_status"],
                         "candidate_pending_platform_form_verification")
        repository = service["repository"]
        self.assertEqual(repository["full_name"], "IliaryLS/Mlogent")
        self.assertEqual(repository["url"], "https://github.com/IliaryLS/Mlogent")
        self.assertEqual(repository["license"], "MIT")
        listing = service["listing"]
        self.assertEqual(listing["name_en"], "Mlogent")
        self.assertTrue(listing["name_zh"])
        self.assertTrue(listing["summary_en"])
        self.assertTrue(listing["summary_zh"])
        self.assertTrue({"mindustry", "mlog", "mindcode", "knowledge-base"}
                        .issubset(set(listing["tags"])))
        self.assertEqual(listing["visibility"], "public_after_maintainer_approval")
        self.assertEqual(listing["hosting_type"], "remote_streamable_http")
        transport = service["transport"]
        self.assertEqual(transport["protocol"], "mcp")
        self.assertEqual(transport["mode"], "streamable-http")
        self.assertEqual(transport["endpoint"], "https://mcp.iliary.life/mcp")
        tools_surface = service["tools_surface"]
        self.assertEqual(tools_surface["surface_version"], "v2_consolidated")
        self.assertEqual(tools_surface["total_public_tools"], 8)
        self.assertEqual(len(tools_surface["tools"]), 8)
        self.assertEqual(tools_surface["default_reader_visible_tools"],
                         ["mlog_kb", "mlog_analyze"])
        self.assertTrue((ROOT / "LICENSE").is_file())

    def test_remote_material_uses_oauth_without_embedded_credentials(self):
        service = self.service
        auth = service["auth"]
        self.assertEqual(auth["type"], "oauth2.1")
        self.assertEqual(auth["grant_types"], ["authorization_code", "refresh_token"])
        self.assertTrue(auth["pkce_required"])
        self.assertEqual(auth["pkce_methods"], ["S256"])
        self.assertTrue(auth["dynamic_client_registration"])
        self.assertTrue(auth["token_revocation_rfc7009"])
        self.assertTrue(auth["refresh_token_rotation"])
        self.assertEqual(auth["default_public_profile"], "reader")
        self.assertFalse(auth["default_repo_code_enabled"])
        self.assertEqual(self.connection, {"mcpServers": {"mlogent": {
            "type": "http", "url": service["transport"]["endpoint"],
        }}})

        def object_keys(value):
            if isinstance(value, dict):
                return set(value).union(*(object_keys(item) for item in value.values()))
            if isinstance(value, list):
                return set().union(*(object_keys(item) for item in value))
            return set()

        credential_fields = {"static_bearer_token", "access_token", "refresh_token"}
        self.assertTrue(credential_fields.isdisjoint(object_keys(service)))
        self.assertTrue(credential_fields.isdisjoint(object_keys(self.connection)))

    def test_remote_oauth_metadata_matches_the_existing_issuer(self):
        server = oauth.as_metadata()
        resource = oauth.resource_metadata()
        discovery = self.service["transport"]["discovery"]
        self.assertEqual(discovery["oauth_authorization_server"],
                         server["issuer"] + "/.well-known/oauth-authorization-server")
        self.assertEqual(discovery["oauth_protected_resource"],
                         resource["resource"] + "/.well-known/oauth-protected-resource")
        self.assertIn("S256", server["code_challenge_methods_supported"])
        self.assertIn("none", server["token_endpoint_auth_methods_supported"])

    def test_reader_tool_catalog_is_snapshot_of_the_real_acl_filtered_list(self):
        _, reply = mcp_http.dispatch(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            profile="reader", principal="distribution-materials-test",
        )
        actual = [tool["name"] for tool in reply["result"]["tools"]]
        self.assertEqual(actual, self.service["tools_surface"]["default_reader_visible_tools"])
        analyze = next(tool for tool in reply["result"]["tools"]
                       if tool["name"] == "mlog_analyze")
        analyze_modes = analyze["inputSchema"]["properties"]["mode"]["enum"]
        analyze_metadata = next(tool for tool in self.service["tools_surface"]["tools"]
                                if tool["name"] == "mlog_analyze")
        self.assertEqual(analyze_modes, ["check", "ir", "values", "doctor"])
        self.assertEqual(analyze_metadata["min_profile"], "reader")
        self.assertEqual(analyze_metadata["sub_actions"], analyze_modes)

        _, denied = mcp_http.dispatch(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "mlog_revision", "arguments": {}}},
            profile="reader", principal="distribution-materials-test",
        )
        self.assertTrue(denied["result"]["isError"])

    def test_unverified_platform_and_missing_website_source_remain_explicit(self):
        self.assertEqual(self.verification["third_party_remote_streamable_http"], "UNVERIFIED")
        self.assertEqual(self.verification["third_party_stdio_listing"], "UNVERIFIED")
        self.assertEqual(self.verification["hosted_user_oauth_delegation"],
                         "UNVERIFIED_AND_BLOCKED_FOR_IMPLEMENTATION")
        self.assertFalse(self.verification["website"]["landing_site_source_in_this_repository"])
        self.assertTrue(self.verification["website"]["mcp_apps_source_in_this_repository"])
        self.assertEqual(self.verification["playground_status"],
                         "BLOCKED_UNTIL_GENERAL_LANDING_SITE_SOURCE_PATH_IS_AVAILABLE")


if __name__ == "__main__":
    unittest.main()
