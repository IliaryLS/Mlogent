"""GitHub bridge contract tests; provider requests are mocked, no real credentials."""
import hashlib
import base64
from html.parser import HTMLParser
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import mlog_oauth as oauth
import mlog_github_login as github
import mlog_acl as acl
import mlog_mcp_http_profiles as http_profiles


class Inputs(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.fields = {}
        self.password = False
        self.feed(body.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("name"):
            if attrs.get("type") == "hidden":
                self.fields[attrs["name"]] = attrs.get("value", "")
            if attrs.get("type") == "password":
                self.password = True


class GithubLogin(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(patch.object(oauth, "STORE", self.temp.name + "/oauth.json"))
        self.enterContext(patch.dict(os.environ, {"MLOG_GITHUB_CLIENT_ID": "fake-client", "MLOG_GITHUB_CLIENT_SECRET": "NEVER-LEAK"}))
        github._FLOWS.clear()
        github._TICKETS.clear()
        r = oauth._register(json.dumps({"client_name": "Client <example>", "redirect_uris": ["https://client.example/callback"]}).encode())
        client = json.loads(r[2])
        self.fields = {"client_id": client["client_id"], "redirect_uri": client["redirect_uris"][0],
                       "state": "downstream-state", "code_challenge": "downstream-challenge",
                       "code_challenge_method": "S256", "scope": "mcp", "client_name": "forged-name"}

    def start(self):
        r = github._start(self.fields, oauth)
        self.assertEqual(r[0], 302)
        self.assertIn("Secure; HttpOnly; SameSite=Lax", r[3]["Set-Cookie"])
        self.assertIn("__Host-", r[3]["Set-Cookie"])
        self.cookie = r[3]["Set-Cookie"].split(";", 1)[0]
        self.state = parse_qs(urlsplit(r[3]["Location"]).query)["state"][0]
        return r

    def finish(self):
        self.start()
        with patch.object(github, "_json_request", side_effect=[{"access_token": "transient-token"}, {"id": 123, "login": "person<script>"}]) as request:
            r = github._callback({"state": self.state, "code": "provider-code"}, {"Cookie": self.cookie}, oauth)
        self.assertEqual(r[0], 200)
        self.assertIn("code_verifier", request.call_args_list[0].args[1])
        self.assertNotIn(b"transient-token", r[2])
        self.assertNotIn(b"NEVER-LEAK", r[2])
        self.assertNotIn(b"person<script>", r[2])
        self.assertIn(b"person&lt;script&gt;", r[2])
        self.assertIn("已验证：".encode("utf-8"), r[2])
        self.assertIn("请确认上方客户端和回调地址，再继续授权。".encode("utf-8"), r[2])
        self.assertNotIn(b"????", r[2])
        form = Inputs(r[2])
        self.assertFalse(form.password)
        self.assertIn("login_ticket", form.fields)
        return form.fields

    def test_start_validates_client_and_requests_no_repository_scope(self):
        bad = {**self.fields, "redirect_uri": "https://attacker.example/"}
        self.assertEqual(github._start(bad, oauth)[0], 400)
        r = self.start()
        query = parse_qs(urlsplit(r[3]["Location"]).query, keep_blank_values=True)
        self.assertEqual(query["scope"], [""])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertNotIn("NEVER-LEAK", r[3]["Location"])

    def test_callback_rejects_wrong_browser_and_replay(self):
        self.start()
        with patch.object(github, "_json_request") as request:
            r = github._callback({"state": self.state, "code": "code"}, {}, oauth)
            self.assertEqual(r[0], 400)
            request.assert_not_called()
        fields = self.finish()
        r = github._callback({"state": self.state, "code": "code"}, {"Cookie": self.cookie}, oauth)
        self.assertEqual(r[0], 400)
        self.assertTrue(fields["login_ticket"])

    def test_identity_requires_integer_subject(self):
        for value in (None, "123", True, -1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                github._identity({"id": value, "login": "person"})

    def test_ticket_is_browser_request_bound_and_single_use(self):
        fields = self.finish()
        self.assertIsNone(github.consume_ticket(fields, {}))
        self.assertIsNone(github.consume_ticket({**fields, "redirect_uri": "https://attacker.example/"}, {"Cookie": self.cookie}))
        who = github.consume_ticket(fields, {"Cookie": self.cookie})
        self.assertEqual(who, {"name": "github:123", "profile": "reader"})
        self.assertIsNone(github.consume_ticket(fields, {"Cookie": self.cookie}))

    def test_confirm_consent_issues_reader_code_with_original_pkce(self):
        fields = self.finish()
        r = oauth._authorize_post(urlencode(fields).encode(), {"Cookie": self.cookie})
        self.assertEqual(r[0], 302)
        qs = parse_qs(urlsplit(r[3]["Location"]).query)
        self.assertEqual(qs["state"], ["downstream-state"])
        entry = oauth._load()["codes"][qs["code"][0]]
        self.assertEqual(entry["profile"], "reader")
        self.assertEqual(entry["user"], "github:123")
        self.assertEqual(entry["code_challenge"], self.fields["code_challenge"])
        self.assertEqual(oauth._authorize_post(urlencode(fields).encode(), {"Cookie": self.cookie})[0], 401)

    def test_github_identity_flows_through_token_bearer_and_tools_list(self):
        users_file = Path(self.temp.name) / "users.json"
        users_file.write_text(json.dumps({
            "static_profile": "reader",
            "profiles": {"c2_mlog_kb_only": {
                "label": "C2 mlog_kb only", "rpm": 30,
                "repo_code": False, "tools": ["mlog_kb"],
            }},
        }), encoding="utf-8")
        self.enterContext(patch.object(acl, "USERS_FILE", str(users_file)))
        self.enterContext(patch.dict(os.environ, {"MLOG_GITHUB_PROFILE": "c2_mlog_kb_only"}))
        verifier = "local-integration-pkce-verifier-1234567890"
        self.fields["code_challenge"] = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")

        # Mock only GitHub's two provider HTTP responses. The authorization
        # code, PKCE exchange, OAuth resolver, HTTP Bearer auth, and ACL filter
        # all run through their real local implementations.
        fields = self.finish()
        consent = oauth._authorize_post(urlencode(fields).encode(), {"Cookie": self.cookie})
        self.assertEqual(consent[0], 302)
        code = parse_qs(urlsplit(consent[3]["Location"]).query)["code"][0]
        token_response = oauth._token(urlencode({
            "grant_type": "authorization_code", "code": code,
            "client_id": self.fields["client_id"],
            "redirect_uri": self.fields["redirect_uri"],
            "code_verifier": verifier,
        }).encode())
        self.assertEqual(token_response[0], 200)
        access_token = json.loads(token_response[2])["access_token"]
        self.assertEqual(oauth.resolve(access_token)["profile"], "c2_mlog_kb_only")
        self.assertEqual(oauth.resolve(access_token)["user"], "github:123")

        server = http_profiles.Server(("127.0.0.1", 0), http_profiles.Handler,
                                      token="required-static-token", quiet=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

        def fake_core(payload, emit):
            emit({"jsonrpc": "2.0", "id": payload.get("id"), "result": {
                "tools": [{"name": "mlog_kb", "description": "Knowledge search",
                           "inputSchema": {"properties": {"kind": {
                               "enum": ["knowledge", "all", "code"],
                           }}}},
                          {"name": "mlog_sim", "description": "Simulation",
                           "inputSchema": {"properties": {}}}],
            }})

        with patch.object(http_profiles.M, "handle", side_effect=fake_core):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            connection.request("POST", "/mcp", body=body, headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + access_token,
            })
            response = connection.getresponse()
            payload = json.loads(response.read())
            connection.close()
        self.assertEqual(response.status, 200)
        self.assertEqual([tool["name"] for tool in payload["result"]["tools"]], ["mlog_kb"])

    def test_expiry_and_provider_errors_fail_closed(self):
        self.start()
        with patch.object(github.time, "time", return_value=10**12):
            self.assertEqual(github._callback({"state": self.state, "code": "code"}, {"Cookie": self.cookie}, oauth)[0], 400)
        self.start()
        with patch.object(github, "_json_request", side_effect=RuntimeError("NEVER-LEAK")):
            r = github._callback({"state": self.state, "code": "code"}, {"Cookie": self.cookie}, oauth)
        self.assertEqual(r[0], 502)
        self.assertNotIn(b"NEVER-LEAK", r[2])

    def test_unconfigured_route_is_unavailable(self):
        with patch.dict(os.environ, {"MLOG_GITHUB_CLIENT_ID": "", "MLOG_GITHUB_CLIENT_SECRET": ""}):
            self.assertEqual(github.route("POST", "/login/github", {}, {}, b"", oauth)[0], 503)
            self.assertEqual(github.login_markup(self.fields), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
