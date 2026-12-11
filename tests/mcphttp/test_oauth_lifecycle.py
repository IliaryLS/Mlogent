"""OAuth lifecycle and profile-mapping regressions; all state is temporary."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import mlog_acl
import mlog_github_login
import mlog_google_login
import mlog_oauth


class OAuthLifecycle(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mlog-oauth-lifecycle-")
        self.addCleanup(self.temp.cleanup)
        self.store = Path(self.temp.name) / "oauth.json"
        self.patches = [
            patch.object(mlog_oauth, "STORE", str(self.store)),
            patch.object(mlog_oauth, "ENABLED", True),
            patch.object(mlog_oauth, "BASE", "https://mcp.example.test"),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def register(self, name="client"):
        raw = json.dumps({
            "client_name": name,
            "redirect_uris": ["http://127.0.0.1:43123/callback"],
        }).encode()
        result = mlog_oauth.route("POST", "/register", {}, {}, raw)
        self.assertEqual(result[0], 201)
        return json.loads(result[2])

    def issue(self, client_id, *, user="alice", profile="reader"):
        with mlog_oauth._store_lock():
            data = mlog_oauth._load_unlocked()
            result = mlog_oauth._issue(data, client_id, "mcp", profile, user)
            mlog_oauth._write_unlocked(data)
        return result

    @staticmethod
    def revoke_body(token, client_id, hint="access_token"):
        return urlencode({
            "token": token, "token_type_hint": hint, "client_id": client_id,
        }).encode()

    def test_metadata_advertises_rfc7009_endpoint(self):
        metadata = mlog_oauth.as_metadata()
        self.assertEqual(metadata["revocation_endpoint"], "https://mcp.example.test/revoke")
        self.assertEqual(metadata["revocation_endpoint_auth_methods_supported"], ["none"])
        self.assertEqual(metadata["token_endpoint_auth_methods_supported"], ["none"])
        self.assertEqual(mlog_oauth.route("GET", "/revoke", {}, {}, b"")[0], 405)

    def test_social_oauth_access_tokens_resolve_without_password_flow_enabled(self):
        client = self.register()
        pair = self.issue(client["client_id"])
        with patch.object(mlog_oauth, "ENABLED", False):
            self.assertIsNotNone(mlog_oauth.resolve(pair["access_token"]))

    def test_ops_scope_requires_admin_grant_and_revoke_invalidates_token_epoch(self):
        client = self.register()
        who = {"name": "github:123456789", "profile": "reader",
               "issuer": "https://github.com", "subject": "123456789"}
        self.assertTrue(mlog_oauth.grant_ops(who["issuer"], who["subject"]))
        verifier = "ops-entitlement-pkce-verifier"
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).decode("ascii").rstrip("=")
        fields = {
            "client_id": client["client_id"],
            "redirect_uri": client["redirect_uris"][0],
            "response_type": "code", "code_challenge_method": "S256",
            "code_challenge": challenge, "scope": "mcp ops:diagnostics",
            "login_ticket": "one-time-ticket",
        }
        with patch.object(mlog_oauth.GITHUB, "consume_ticket", return_value=who):
            consent = mlog_oauth.route("POST", "/authorize", {}, {},
                                       urlencode(fields).encode())
        self.assertEqual(consent[0], 302)
        code = parse_qs(urlsplit(consent[3]["Location"]).query)["code"][0]
        token_response = mlog_oauth.route("POST", "/token", {}, {}, urlencode({
            "grant_type": "authorization_code", "client_id": client["client_id"],
            "redirect_uri": client["redirect_uris"][0], "code": code,
            "code_verifier": verifier,
        }).encode())
        pair = json.loads(token_response[2])
        self.assertIn("ops:diagnostics", pair["scope"].split())
        entry = mlog_oauth.resolve(pair["access_token"])
        expected_subject = mlog_oauth.ops_principal_id(who["issuer"], who["subject"])
        self.assertEqual(mlog_oauth.ops_subject(entry), expected_subject)

        self.assertTrue(mlog_oauth.revoke_ops(who["issuer"], who["subject"]))
        self.assertIsNone(mlog_oauth.ops_subject(mlog_oauth.resolve(pair["access_token"])))
        refresh = mlog_oauth.route("POST", "/token", {}, {}, urlencode({
            "grant_type": "refresh_token", "client_id": client["client_id"],
            "refresh_token": pair["refresh_token"],
        }).encode())
        refreshed = json.loads(refresh[2])
        self.assertNotIn("ops:diagnostics", refreshed["scope"].split())
        self.assertTrue(mlog_oauth.grant_ops(who["issuer"], who["subject"]))
        self.assertIsNone(mlog_oauth.ops_subject(mlog_oauth.resolve(pair["access_token"])))
        self.assertIsNone(mlog_oauth.ops_subject(mlog_oauth.resolve(refreshed["access_token"])))

    def test_granted_github_identity_requires_scope_upgrade_and_revocation_stops_challenge(self):
        client = self.register()
        issuer, subject = "https://github.com", "987654321"
        self.assertTrue(mlog_oauth.grant_ops(issuer, subject))

        with mlog_oauth._store_lock():
            data = mlog_oauth._load_unlocked()
            grant_version = data["ops_grants"][mlog_oauth._identity_key(issuer, subject)]["version"]
            base_only = mlog_oauth._issue(
                data, client["client_id"], "mcp", "reader", "github:987654321",
                issuer=issuer, subject=subject)
            full_scope = mlog_oauth._issue(
                data, client["client_id"], "mcp ops:diagnostics", "reader", "github:987654321",
                issuer=issuer, subject=subject, ops_grant_version=grant_version)
            mlog_oauth._write_unlocked(data)

        self.assertTrue(mlog_oauth.ops_scope_upgrade_required(base_only["access_token"]))
        self.assertFalse(mlog_oauth.ops_scope_upgrade_required(full_scope["access_token"]))
        self.assertFalse(mlog_oauth.ops_scope_upgrade_required("unknown-token"))
        self.assertIn('scope="mcp ops:diagnostics"', mlog_oauth.ops_scope_challenge())
        self.assertIn('error="insufficient_scope"', mlog_oauth.ops_scope_challenge())

        self.assertTrue(mlog_oauth.revoke_ops(issuer, subject))
        self.assertFalse(mlog_oauth.ops_scope_upgrade_required(base_only["access_token"]))

    def test_requested_ops_scope_and_legacy_or_static_identity_never_grant_ops(self):
        client = self.register()
        who = {"name": "ordinary", "profile": "runner"}
        fields = {"client_id": client["client_id"],
                  "redirect_uri": client["redirect_uris"][0],
                  "code_challenge_method": "S256", "code_challenge": "x",
                  "scope": "mcp ops:diagnostics", "login_ticket": "ticket"}
        with patch.object(mlog_oauth.GITHUB, "consume_ticket", return_value=who):
            response = mlog_oauth.route("POST", "/authorize", {}, {}, urlencode(fields).encode())
        self.assertEqual(response[0], 302)
        code = parse_qs(urlsplit(response[3]["Location"]).query)["code"][0]
        self.assertNotIn("ops:diagnostics",
                         mlog_oauth._load()["codes"][code]["scope"].split())
        legacy = self.issue(client["client_id"])
        self.assertIsNone(mlog_oauth.ops_subject(mlog_oauth.resolve(legacy["access_token"])))

    def test_wrong_audience_is_rejected(self):
        client = self.register()
        pair = self.issue(client["client_id"])
        data = mlog_oauth._load()
        data["tokens"][pair["access_token"]]["audience"] = "https://other.example.test"
        mlog_oauth._save(data)
        self.assertIsNone(mlog_oauth.resolve(pair["access_token"]))

    def test_access_or_refresh_revocation_revokes_the_whole_grant_family(self):
        client = self.register()
        pair = self.issue(client["client_id"])
        self.assertIsNotNone(mlog_oauth.resolve(pair["access_token"]))
        response = mlog_oauth.route(
            "POST", "/revoke", {}, {}, self.revoke_body(pair["access_token"], client["client_id"]))
        self.assertEqual((response[0], json.loads(response[2])), (200, {}))
        self.assertIsNone(mlog_oauth.resolve(pair["access_token"]))
        self.assertNotIn(pair["refresh_token"], mlog_oauth._load()["refresh"])
        repeated = mlog_oauth.route(
            "POST", "/revoke", {}, {}, self.revoke_body(pair["refresh_token"],
                                                        client["client_id"], "refresh_token"))
        self.assertEqual((repeated[0], json.loads(repeated[2])), (200, {}))

    def test_refresh_token_only_revocation_revokes_access_and_refresh_family(self):
        client = self.register()
        pair = self.issue(client["client_id"])
        data = mlog_oauth._load()
        family_id = data["refresh"][pair["refresh_token"]]["family_id"]

        response = mlog_oauth.route(
            "POST", "/revoke", {}, {},
            self.revoke_body(pair["refresh_token"], client["client_id"], "refresh_token"))

        self.assertEqual((response[0], json.loads(response[2])), (200, {}))
        self.assertIsNone(mlog_oauth.resolve(pair["access_token"]))
        data = mlog_oauth._load()
        self.assertTrue(data["families"][family_id]["revoked"])
        self.assertFalse(any(entry.get("family_id") == family_id
                             for entry in data["tokens"].values()))
        self.assertFalse(any(entry.get("family_id") == family_id
                             for entry in data["refresh"].values()))

    def test_unknown_expired_wrong_client_and_missing_client_are_non_disclosing(self):
        first, second = self.register("first"), self.register("second")
        pair = self.issue(first["client_id"])
        unknown = mlog_oauth.route(
            "POST", "/revoke", {}, {}, self.revoke_body("unknown", first["client_id"]))
        wrong_client = mlog_oauth.route(
            "POST", "/revoke", {}, {}, self.revoke_body(pair["access_token"],
                                                        second["client_id"]))
        self.assertEqual((wrong_client[0], json.loads(wrong_client[2])), (200, {}))
        self.assertIsNotNone(mlog_oauth.resolve(pair["access_token"]))
        self.assertIn(pair["refresh_token"], mlog_oauth._load()["refresh"])
        missing_client = mlog_oauth.route(
            "POST", "/revoke", {}, {},
            urlencode({"token": pair["access_token"]}).encode())
        data = mlog_oauth._load()
        data["tokens"][pair["access_token"]]["exp"] = 0
        mlog_oauth._save(data)
        expired = mlog_oauth.route(
            "POST", "/revoke", {}, {}, self.revoke_body(pair["access_token"],
                                                        first["client_id"]))
        for response in (unknown, wrong_client, missing_client, expired):
            self.assertEqual((response[0], json.loads(response[2])), (200, {}))
        self.assertIsNone(mlog_oauth.resolve(pair["access_token"]))

    def test_refresh_replay_revokes_descendant_and_ancestor_access_tokens(self):
        client = self.register()
        first = self.issue(client["client_id"])
        body = urlencode({
            "grant_type": "refresh_token",
            "client_id": client["client_id"],
            "refresh_token": first["refresh_token"],
        }).encode()
        rotated = mlog_oauth.route("POST", "/token", {}, {}, body)
        self.assertEqual(rotated[0], 200)
        second = json.loads(rotated[2])
        self.assertIsNotNone(mlog_oauth.resolve(first["access_token"]))
        self.assertIsNotNone(mlog_oauth.resolve(second["access_token"]))
        replay = mlog_oauth.route("POST", "/token", {}, {}, body)
        self.assertEqual((replay[0], json.loads(replay[2])["error"]), (400, "invalid_grant"))
        self.assertIsNone(mlog_oauth.resolve(first["access_token"]))
        self.assertIsNone(mlog_oauth.resolve(second["access_token"]))
        self.assertNotIn(second["refresh_token"], mlog_oauth._load()["refresh"])

    def test_refresh_requires_the_registered_public_client_id(self):
        client = self.register()
        pair = self.issue(client["client_id"])
        body = urlencode({
            "grant_type": "refresh_token",
            "refresh_token": pair["refresh_token"],
        }).encode()
        result = mlog_oauth.route("POST", "/token", {}, {}, body)
        self.assertEqual((result[0], json.loads(result[2])["error"]), (400, "invalid_grant"))
        self.assertIsNotNone(mlog_oauth.resolve(pair["access_token"]))

    def test_legacy_store_refresh_migrates_tokens_into_a_revocable_family(self):
        client = self.register()
        with mlog_oauth._store_lock():
            data = mlog_oauth._load_unlocked()
            data["tokens"]["legacy-access"] = {
                "client_id": client["client_id"], "scope": "mcp",
                "profile": "reader", "user": "alice",
                "exp": mlog_oauth.time.time() + 3600,
            }
            data["refresh"]["legacy-refresh"] = {
                "client_id": client["client_id"], "scope": "mcp",
                "profile": "reader", "user": "alice",
                "exp": mlog_oauth.time.time() + 3600,
            }
            mlog_oauth._write_unlocked(data)
        self.assertIsNotNone(mlog_oauth.resolve("legacy-access"))
        body = urlencode({
            "grant_type": "refresh_token", "client_id": client["client_id"],
            "refresh_token": "legacy-refresh",
        }).encode()
        rotated = json.loads(mlog_oauth.route("POST", "/token", {}, {}, body)[2])
        self.assertIsNotNone(mlog_oauth.resolve("legacy-access"))
        replay = mlog_oauth.route("POST", "/token", {}, {}, body)
        self.assertEqual(replay[0], 400)
        self.assertIsNone(mlog_oauth.resolve("legacy-access"))
        self.assertIsNone(mlog_oauth.resolve(rotated["access_token"]))

    def test_disable_client_revokes_codes_and_tokens_without_cross_client_effects(self):
        first, second = self.register("first"), self.register("second")
        pair1 = self.issue(first["client_id"])
        pair2 = self.issue(second["client_id"])
        with mlog_oauth._store_lock():
            data = mlog_oauth._load_unlocked()
            data["codes"]["pending-code"] = {
                "client_id": first["client_id"],
                "redirect_uri": first["redirect_uris"][0],
                "code_challenge": "pkce-challenge",
                "scope": "mcp", "profile": "reader", "user": "alice",
                "exp": mlog_oauth.time.time() + 60,
            }
            mlog_oauth._write_unlocked(data)
        self.assertTrue(mlog_oauth.disable_client(first["client_id"]))
        self.assertTrue(mlog_oauth.disable_client(first["client_id"]))
        self.assertFalse(mlog_oauth.disable_client("missing"))
        self.assertIsNone(mlog_oauth.resolve(pair1["access_token"]))
        self.assertIsNotNone(mlog_oauth.resolve(pair2["access_token"]))
        data = mlog_oauth._load()
        self.assertNotIn("pending-code", data["codes"])
        self.assertTrue(data["clients"][first["client_id"]]["disabled"])
        query = {
            "client_id": first["client_id"], "redirect_uri": first["redirect_uris"][0],
            "response_type": "code", "code_challenge_method": "S256",
            "code_challenge": "challenge",
        }
        self.assertEqual(mlog_oauth.route("GET", "/authorize", query, {}, b"")[0], 400)
        code_exchange = mlog_oauth.route("POST", "/token", {}, {}, urlencode({
            "grant_type": "authorization_code", "code": "pending-code",
            "client_id": first["client_id"], "redirect_uri": first["redirect_uris"][0],
            "code_verifier": "does-not-matter-after-disable",
        }).encode())
        self.assertEqual((code_exchange[0], json.loads(code_exchange[2])["error"]),
                         (400, "invalid_grant"))
        refresh_exchange = mlog_oauth.route("POST", "/token", {}, {}, urlencode({
            "grant_type": "refresh_token", "client_id": first["client_id"],
            "refresh_token": pair1["refresh_token"],
        }).encode())
        self.assertEqual((refresh_exchange[0], json.loads(refresh_exchange[2])["error"]),
                         (400, "invalid_grant"))

    def test_two_process_refresh_race_revokes_the_entire_family(self):
        client = self.register()
        pair = self.issue(client["client_id"])
        family_id = mlog_oauth._load()["refresh"][pair["refresh_token"]]["family_id"]
        child = (
            "from urllib.parse import urlencode; import mlog_oauth as o; "
            "b=urlencode({'grant_type':'refresh_token','client_id':"
            "__import__('os').environ['MLOG_TEST_CLIENT_ID'],'refresh_token':"
            "__import__('os').environ['MLOG_TEST_REFRESH_TOKEN']}).encode(); "
            "print(o.route('POST','/token',{}, {}, b)[0])"
        )
        env = os.environ.copy()
        env.update({
            "MLOG_OAUTH_STORE": str(self.store),
            "MLOG_OAUTH_PASSWORD": "test-only-enabler",
            "MLOG_TEST_CLIENT_ID": client["client_id"],
            "MLOG_TEST_REFRESH_TOKEN": pair["refresh_token"],
            "PYTHONPATH": str(ROOT / "tools") + os.pathsep + env.get("PYTHONPATH", ""),
        })
        processes = [
            subprocess.Popen([sys.executable, "-c", child], cwd=ROOT, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for _ in range(2)
        ]
        results = [process.communicate(timeout=20) for process in processes]
        self.assertEqual(sorted(int(stdout.strip()) for stdout, _ in results), [200, 400])
        self.assertTrue(all(process.returncode == 0 for process in processes),
                        msg="\n".join(stderr for _, stderr in results))
        self.assertIsNone(mlog_oauth.resolve(pair["access_token"]))
        data = mlog_oauth._load()
        self.assertTrue(data["families"][family_id]["revoked"])
        self.assertFalse(any(entry.get("family_id") == family_id
                             for entry in data["tokens"].values()))
        self.assertFalse(any(entry.get("family_id") == family_id
                             for entry in data["refresh"].values()))

    def test_concurrent_refresh_and_refresh_token_revocation_revoke_entire_family(self):
        client = self.register()
        pair = self.issue(client["client_id"])
        family_id = mlog_oauth._load()["refresh"][pair["refresh_token"]]["family_id"]
        start_file = Path(self.temp.name) / "race-start"
        child = textwrap.dedent("""\
            import os
            import pathlib
            import time
            from urllib.parse import urlencode
            import mlog_oauth as oauth

            start = pathlib.Path(os.environ['MLOG_TEST_START_FILE'])
            while not start.exists():
                time.sleep(0.002)
            client = os.environ['MLOG_TEST_CLIENT_ID']
            token = os.environ['MLOG_TEST_REFRESH_TOKEN']
            action = os.environ['MLOG_TEST_ACTION']
            if action == 'refresh':
                body = urlencode({'grant_type': 'refresh_token', 'client_id': client,
                                  'refresh_token': token}).encode()
                path = '/token'
            else:
                body = urlencode({'token': token, 'token_type_hint': 'refresh_token',
                                  'client_id': client}).encode()
                path = '/revoke'
            print(oauth.route('POST', path, {}, {}, body)[0])
        """)
        env = os.environ.copy()
        env.update({
            "MLOG_OAUTH_STORE": str(self.store),
            "MLOG_OAUTH_PASSWORD": "test-only-enabler",
            "MLOG_TEST_CLIENT_ID": client["client_id"],
            "MLOG_TEST_REFRESH_TOKEN": pair["refresh_token"],
            "MLOG_TEST_START_FILE": str(start_file),
            "PYTHONPATH": str(ROOT / "tools") + os.pathsep + env.get("PYTHONPATH", ""),
        })
        processes = []
        for action in ("refresh", "revoke"):
            action_env = {**env, "MLOG_TEST_ACTION": action}
            processes.append(subprocess.Popen(
                [sys.executable, "-c", child], cwd=ROOT, env=action_env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        start_file.touch()
        results = [process.communicate(timeout=20) for process in processes]
        self.assertEqual(int(results[1][0].strip()), 200)
        self.assertIn(int(results[0][0].strip()), (200, 400))
        self.assertTrue(all(process.returncode == 0 for process in processes),
                        msg="\n".join(stderr for _, stderr in results))
        data = mlog_oauth._load()
        self.assertTrue(data["families"][family_id]["revoked"])
        self.assertFalse(any(entry.get("family_id") == family_id
                             for entry in data["tokens"].values()))
        self.assertFalse(any(entry.get("family_id") == family_id
                             for entry in data["refresh"].values()))

    def test_github_profile_is_configurable_and_invalid_configuration_fails_closed(self):
        user = {"id": 123, "login": "test-user"}
        with patch.dict(os.environ, {"MLOG_GITHUB_PROFILE": "c2_mlog_kb_only"}), \
                patch.object(mlog_acl, "profile_exists", return_value=True):
            self.assertEqual(mlog_github_login._identity(user)["profile"], "c2_mlog_kb_only")
        with patch.dict(os.environ, {"MLOG_GITHUB_PROFILE": "missing"}), \
                patch.object(mlog_acl, "profile_exists", return_value=False):
            with self.assertRaises(ValueError):
                mlog_github_login._identity(user)
        with patch.dict(os.environ, {"MLOG_GITHUB_PROFILE": ""}):
            with self.assertRaises(ValueError):
                mlog_github_login._identity(user)

    def test_google_profile_is_configurable_and_invalid_configuration_fails_closed(self):
        user = {"sub": "123", "email_verified": True, "email": "test@example.test"}
        with patch.dict(os.environ, {"MLOG_GOOGLE_PROFILE": "c2_mlog_kb_only"}), \
                patch.object(mlog_acl, "profile_exists", return_value=True):
            self.assertEqual(mlog_google_login._identity(user)["profile"], "c2_mlog_kb_only")
        with patch.dict(os.environ, {"MLOG_GOOGLE_PROFILE": "missing"}), \
                patch.object(mlog_acl, "profile_exists", return_value=False):
            with self.assertRaises(ValueError):
                mlog_google_login._identity(user)
        with patch.dict(os.environ, {"MLOG_GOOGLE_PROFILE": ""}):
            with self.assertRaises(ValueError):
                mlog_google_login._identity(user)

    def test_missing_profile_fails_closed_at_authorize_resolve_and_refresh(self):
        client = self.register()
        fields = {
            "client_id": client["client_id"],
            "redirect_uri": client["redirect_uris"][0],
            "code_challenge_method": "S256",
            "code_challenge": "test-challenge",
            "password": "correct-password",
        }
        with patch.object(mlog_oauth.ACL, "match_password",
                          return_value={"name": "alice", "profile": "removed"}), \
                patch.object(mlog_oauth.ACL, "profile_exists", return_value=False):
            rejected = mlog_oauth.route(
                "POST", "/authorize", {}, {}, urlencode(fields).encode())
        self.assertEqual(rejected[0], 503)
        self.assertEqual(mlog_oauth._load()["codes"], {})

        pair = self.issue(client["client_id"], profile="removed")
        with patch.object(mlog_oauth.ACL, "profile_exists", return_value=False):
            self.assertIsNone(mlog_oauth.resolve(pair["access_token"]))
            refresh = mlog_oauth.route(
                "POST", "/token", {}, {}, urlencode({
                    "grant_type": "refresh_token",
                    "client_id": client["client_id"],
                    "refresh_token": pair["refresh_token"],
                }).encode())
        self.assertEqual((refresh[0], json.loads(refresh[2])["error"]),
                         (400, "invalid_grant"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

