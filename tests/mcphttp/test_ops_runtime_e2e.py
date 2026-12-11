"""Linux HTTP/OAuth/MCP to the real Mlogent-Ops V1 runtime and Linux commands."""

import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit


if not sys.platform.startswith("linux"):
    raise SystemExit("This acceptance test requires Linux and the real Ops runtime.")


ROOT = Path(__file__).resolve().parents[2]
TEST_HOME = tempfile.TemporaryDirectory(prefix="mlogent-ops-e2e-")
os.environ["MLOG_OAUTH_BASE"] = "https://mcp.ops-e2e.invalid"
os.environ["MLOG_OAUTH_PASSWORD"] = "integration-fixture-only"
os.environ["MLOG_OAUTH_STORE"] = str(Path(TEST_HOME.name) / "oauth-state.json")
os.environ["MLOG_USERS_FILE"] = str(Path(TEST_HOME.name) / "users.json")
os.environ["MLOG_OPS_SERVICE_INSTANCE"] = "e2e-ops"
Path(os.environ["MLOG_USERS_FILE"]).write_text(json.dumps({
    "static_profile": "runner",
    "profiles": {
        "player": {"label": "player", "rpm": 120, "repo_code": False, "tools": ["*"]},
    },
}), encoding="utf-8")
sys.path.insert(0, str(ROOT / "tools"))

import mlog_mcp_http_profiles as http_mcp
import mlog_oauth as oauth
import mlog_ops_gateway as ops_gateway
import mlog_ops_transport as ops_transport

EXPECTED_HTTP_MODULE = (ROOT / "tools" / "mlog_mcp_http_profiles.py").resolve()
EXPECTED_OAUTH_MODULE = (ROOT / "tools" / "mlog_oauth.py").resolve()
if Path(http_mcp.__file__).resolve() != EXPECTED_HTTP_MODULE:
    raise RuntimeError("E2E imported the wrong HTTP MCP module: " + str(http_mcp.__file__))
if Path(oauth.__file__).resolve() != EXPECTED_OAUTH_MODULE or http_mcp.OAUTH is not oauth:
    raise RuntimeError("E2E HTTP and OAuth modules are not the checked-out source modules")
print("E2E test source:", Path(__file__).resolve(), flush=True)
print("HTTP MCP module:", Path(http_mcp.__file__).resolve(), flush=True)
print("OAuth module:", Path(oauth.__file__).resolve(), flush=True)


GATEWAY_CONFIG = Path(os.environ["MLOG_OPS_GATEWAY_CONFIG"])
SOCKET_PATH = os.environ.get("MLOG_OPS_TEST_SOCKET", "")
RUNTIME_PID = os.environ.get("MLOG_OPS_RUNTIME_PID", "")
RUNTIME_PID_FILE = os.environ.get("MLOG_OPS_RUNTIME_PID_FILE", "")
ISSUER = "https://github.com"
SUBJECT_A = "424242"
SUBJECT_B = "434343"
SUBJECT_C = "444444"


def _rpc(method, params=None, request_id=1):
    request = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        request["params"] = params
    return request


class RealOpsRuntimeHTTPAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SOCKET_PATH or not Path(SOCKET_PATH).exists():
            raise RuntimeError("The real Ops runtime UDS is unavailable")
        GATEWAY_CONFIG.write_text(json.dumps({
            "enabled": True, "socket_path": SOCKET_PATH,
            "service_instance": os.environ["MLOG_OPS_SERVICE_INSTANCE"],
        }), encoding="utf-8")
        GATEWAY_CONFIG.chmod(0o600)
        cls.server = http_mcp.Server(
            ("127.0.0.1", 0), http_mcp.Handler, token="static-fixture-token", quiet=True)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.host = "127.0.0.1"
        cls.port = cls.server.server_port
        cls.clients = {}
        cls.tokens = {}
        cls._register_and_issue()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        TEST_HOME.cleanup()

    @classmethod
    def _post(cls, path, body, token=None):
        connection = http.client.HTTPConnection(cls.host, cls.port, timeout=20)
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if token:
            headers["Authorization"] = "Bearer " + token
        connection.request("POST", path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        result = (response.status, response.getheader("Location"),
                  json.loads(raw) if raw and response.getheader("Content-Type", "").startswith("application/json")
                  else raw)
        connection.close()
        return result

    @classmethod
    def _rpc_http(cls, token, request):
        connection = http.client.HTTPConnection(cls.host, cls.port, timeout=20)
        connection.request("POST", "/mcp", body=json.dumps(request), headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + token,
        })
        response = connection.getresponse()
        raw = response.read()
        result = (response.status, json.loads(raw) if raw else None)
        connection.close()
        return result

    @classmethod
    def _register_and_issue(cls):
        for label, subject, profile, scope, granted in (
            ("ops-a", SUBJECT_A, "reader", "mcp ops:diagnostics", True),
            ("ops-b", SUBJECT_B, "reader", "mcp ops:diagnostics", True),
            ("ops-c", SUBJECT_C, "reader", "mcp ops:diagnostics", True),
            ("reader", "510001", "reader", "mcp", False),
            ("runner-wildcard", "510002", "runner", "mcp ops:diagnostics", False),
            ("player", "510003", "player", "mcp ops:diagnostics", False),
        ):
            response = cls._post("/register", json.dumps({
                "client_name": label,
                "redirect_uris": ["http://127.0.0.1:43210/callback"],
            }))
            client = response[2]
            cls.clients[label] = client
            identity = {"issuer": ISSUER, "subject": subject}
            if granted:
                if not oauth.grant_ops(ISSUER, subject):
                    raise AssertionError("test Ops entitlement could not be granted")
            verifier = "e2e-verifier-" + label
            challenge = base64.urlsafe_b64encode(
                hashlib.sha256(verifier.encode("ascii")).digest()
            ).decode("ascii").rstrip("=")
            fields = {
                "client_id": client["client_id"],
                "redirect_uri": client["redirect_uris"][0],
                "response_type": "code",
                "code_challenge_method": "S256",
                "code_challenge": challenge,
                "scope": scope,
                "login_ticket": "fixture-" + label,
            }
            who = {"name": label, "profile": profile, **identity}
            from unittest.mock import patch
            with patch.object(oauth.GITHUB, "consume_ticket", return_value=who):
                consent = cls._post("/authorize", urlencode(fields))
            if consent[0] != 302:
                raise AssertionError("OAuth authorization-code request failed")
            code = parse_qs(urlsplit(consent[1]).query)["code"][0]
            token_status, _, pair = cls._post("/token", urlencode({
                "grant_type": "authorization_code",
                "client_id": client["client_id"],
                "redirect_uri": client["redirect_uris"][0],
                "code": code,
                "code_verifier": verifier,
            }))
            if token_status != 200:
                raise AssertionError("OAuth access token exchange failed")
            cls.tokens[label] = pair

        legacy_access = "legacy-no-audience-token"
        data = oauth._load()
        data["tokens"][legacy_access] = {
            "client_id": cls.clients["ops-a"]["client_id"], "scope": "mcp ops:diagnostics",
            "profile": "runner", "user": "legacy", "issuer": ISSUER,
            "subject": SUBJECT_A,
            "ops_grant_version": data["ops_grants"][oauth._identity_key(ISSUER, SUBJECT_A)]["version"],
            "exp": time.time() + oauth.ACCESS_TTL,
        }
        oauth._save(data)
        cls.tokens["legacy"] = {"access_token": legacy_access}

    def _call(self, token, tool, arguments=None, request_id=1):
        return self._rpc_http(token, _rpc("tools/call", {
            "name": tool, "arguments": arguments or {},
        }, request_id))

    def test_real_diagnostics_task_lifecycle_and_subject_isolation(self):
        token_a = self.tokens["ops-a"]["access_token"]
        token_b = self.tokens["ops-b"]["access_token"]
        _, capability_reply = self._call(token_a, ops_transport.CAPABILITIES, {}, 1)
        capabilities = capability_reply["result"]["structuredContent"]
        self.assertFalse(capabilities["degraded"])
        self.assertTrue(capabilities["accepting_tasks"])
        status, listed = self._rpc_http(token_a, _rpc("tools/list"))
        self.assertEqual(status, 200)
        names = {tool["name"] for tool in listed["result"]["tools"]}
        self.assertTrue(set(ops_gateway.TOOLS).issubset(names))
        self.assertIn("mlog_kb", names)

        for index, action, expected in (
            (2, "uptime", "load average"),
            (3, "memory", "Mem:"),
            (4, "disk", "/"),
        ):
            status, reply = self._call(token_a, ops_transport.EXEC, {
                "action": action, "args": {}, "timeout": 10,
                "request_id": "actual-" + action,
            }, index)
            self.assertEqual(status, 200)
            task = reply["result"]["structuredContent"]
            self.assertEqual((task["state"], task["exit_code"]), ("exited", 0))
            _, output = self._call(token_a, ops_transport.READ, {
                "task_id": task["task_id"], "stream": "stdout", "cursor": 0,
                "limit": 8 if action == "uptime" else 4096,
            }, index + 20)
            page = output["result"]["structuredContent"]
            self.assertTrue(page["untrusted"])
            self.assertIsInstance(page["truncated"], bool)
            output_text = page["data"]
            if action == "uptime":
                self.assertFalse(page["eof"])
                _, next_page = self._call(token_a, ops_transport.READ, {
                    "task_id": task["task_id"], "stream": "stdout",
                    "cursor": page["next_cursor"], "limit": 4096,
                }, index + 30)
                next_page = next_page["result"]["structuredContent"]
                self.assertTrue(next_page["untrusted"])
                self.assertTrue(next_page["eof"])
                output_text += next_page["data"]
            self.assertIn(expected, output_text)
            _, stderr = self._call(token_a, ops_transport.READ, {
                "task_id": task["task_id"], "stream": "stderr", "cursor": 0, "limit": 4096,
            }, index + 40)
            stderr_page = stderr["result"]["structuredContent"]
            self.assertTrue(stderr_page["untrusted"])

        _, started = self._call(token_b, ops_transport.START, {
            "action": "cpu", "args": {}, "timeout": 10, "request_id": "async-cpu",
        }, 30)
        task_id = started["result"]["structuredContent"]["task_id"]
        _, replay = self._call(token_b, ops_transport.START, {
            "action": "cpu", "args": {}, "timeout": 10, "request_id": "async-cpu",
        }, 32)
        self.assertEqual(replay["result"]["structuredContent"]["task_id"], task_id)
        _, conflict = self._call(token_b, ops_transport.START, {
            "action": "memory", "args": {}, "timeout": 10, "request_id": "async-cpu",
        }, 33)
        self.assertTrue(conflict["result"]["isError"])
        self.assertEqual(conflict["result"]["structuredContent"]["error"], "request_conflict")
        _, foreign = self._call(token_a, ops_transport.STATUS, {"task_id": task_id}, 31)
        self.assertTrue(foreign["result"]["isError"])
        self.assertEqual(foreign["result"]["structuredContent"]["error"], "task_not_found")

        state = "running"
        for index in range(40):
            _, poll = self._call(token_b, ops_transport.STATUS, {"task_id": task_id}, 40 + index)
            state = poll["result"]["structuredContent"]["state"]
            if state != "running":
                break
            time.sleep(0.025)
        self.assertNotEqual(state, "running")
        _, cpu_output = self._call(token_b, ops_transport.READ, {
            "task_id": task_id, "stream": "stdout", "cursor": 0, "limit": 4096,
        }, 90)
        self.assertTrue(cpu_output["result"]["structuredContent"]["untrusted"])

        cancel_state = "exited"
        for attempt in range(12):
            _, cancel_start = self._call(token_a, ops_transport.START, {
                "action": "processes", "args": {}, "timeout": 10,
                "request_id": "cancel-ps-%02d" % attempt,
            }, 91 + attempt * 2)
            cancel_id = cancel_start["result"]["structuredContent"]["task_id"]
            _, cancelled = self._call(token_a, ops_transport.CANCEL,
                                      {"task_id": cancel_id}, 92 + attempt * 2)
            cancel_state = cancelled["result"]["structuredContent"]["state"]
            if cancel_state == "cancelled":
                break
        self.assertEqual(cancel_state, "cancelled")

    def test_real_runtime_result_eviction_returns_expired_without_reexecution(self):
        token = self.tokens["ops-c"]["access_token"]
        action = {"action": "uptime", "args": {}, "timeout": 10,
                  "request_id": "evicted-result-origin"}
        _, original = self._call(token, ops_transport.START, action, 500)
        task_id = original["result"]["structuredContent"]["task_id"]
        state = "running"
        for request_id in range(510, 550):
            _, status = self._call(token, ops_transport.STATUS, {"task_id": task_id}, request_id)
            state = status["result"]["structuredContent"]["state"]
            if state != "running":
                break
            time.sleep(0.025)
        self.assertNotEqual(state, "running")

        for index in range(33):
            _, result = self._call(token, ops_transport.EXEC, {
                "action": "uptime", "args": {}, "timeout": 10,
                "request_id": "evict-%02d" % index,
            }, 550 + index)
            self.assertFalse(result["result"]["isError"])

        _, replay = self._call(token, ops_transport.START, action, 590)
        self.assertTrue(replay["result"]["isError"])
        self.assertEqual(replay["result"]["structuredContent"]["error"], "result_expired")

    def test_inflight_exec_revocation_suppresses_result_and_start_revocation_cancels(self):
        from unittest.mock import patch

        real_exchange = ops_gateway._exchange

        def revoke_during_call(label, subject, op, request_id):
            arrived = threading.Event()
            release = threading.Event()
            observed = []

            def hold_after_real_exchange(name, trusted_subject, arguments):
                response = real_exchange(name, trusted_subject, arguments)
                observed.append(name)
                if name == op:
                    arrived.set()
                    if not release.wait(10):
                        raise TimeoutError("test did not release in-flight MCP call")
                return response

            output = {}

            def invoke():
                output["reply"] = self._call(
                    self.tokens[label]["access_token"], tool=op, arguments={
                        "action": "processes", "args": {}, "timeout": 10,
                        "request_id": request_id,
                    } if op in {ops_transport.EXEC, ops_transport.START} else {},
                    request_id=300 if op == ops_transport.EXEC else 301,
                )[1]

            with patch.object(ops_gateway, "_exchange", side_effect=hold_after_real_exchange):
                worker = threading.Thread(target=invoke, daemon=True)
                worker.start()
                self.assertTrue(arrived.wait(10), "the real Runtime did not answer the MCP request")
                self.assertTrue(oauth.revoke_ops(ISSUER, subject))
                release.set()
                worker.join(20)
                self.assertFalse(worker.is_alive(), "the in-flight MCP request did not finish")

            result = output["reply"]["result"]
            self.assertTrue(result["isError"])
            self.assertEqual(result["structuredContent"]["error"], "forbidden")
            self.assertTrue(result["structuredContent"]["outcome_unknown"])
            return observed

        calls = revoke_during_call("ops-a", SUBJECT_A, ops_transport.EXEC, "revoke-exec")
        self.assertEqual(calls, [ops_transport.EXEC])
        self.assertTrue(oauth.grant_ops(ISSUER, SUBJECT_A))
        self.tokens["ops-a"]["access_token"] = self._issue_extra(
            "inflight-exec-reauthorized", SUBJECT_A, "mcp ops:diagnostics", "reader")

        calls = revoke_during_call("ops-b", SUBJECT_B, ops_transport.START, "revoke-start")
        self.assertEqual(calls, [ops_transport.START, ops_transport.CANCEL])
        self.assertTrue(oauth.grant_ops(ISSUER, SUBJECT_B))
        self.tokens["ops-b"]["access_token"] = self._issue_extra(
            "inflight-start-reauthorized", SUBJECT_B, "mcp ops:diagnostics", "reader")

    def test_concurrent_real_runtime_capacity_is_bounded(self):
        from concurrent.futures import ThreadPoolExecutor

        token = self.tokens["ops-a"]["access_token"]
        def request(index):
            _, reply = self._call(token, ops_transport.EXEC, {
                "action": "processes", "args": {}, "timeout": 10,
                "request_id": "capacity-" + str(index),
            }, 200 + index)
            return reply["result"].get("structuredContent", {})

        with ThreadPoolExecutor(max_workers=16) as pool:
            results = list(pool.map(request, range(16)))
        self.assertTrue(any(result.get("error") == "capacity" for result in results))
        runtime_log = Path(os.environ["MLOG_OPS_TEST_RUNTIME_LOG"]).read_text(
            encoding="utf-8", errors="replace")
        self.assertIn('"decision":"capacity"', runtime_log)

    def test_z_authorization_matrix_list_and_direct_call(self):
        for label in ("reader", "runner-wildcard", "player", "legacy"):
            token = self.tokens[label]["access_token"]
            status, listed = self._rpc_http(token, _rpc("tools/list", request_id=100))
            self.assertEqual(status, 200, label)
            self.assertNotIn(ops_transport.CAPABILITIES,
                             {tool["name"] for tool in listed["result"]["tools"]}, label)
            status, reply = self._call(token, ops_transport.CAPABILITIES, {}, 101)
            self.assertEqual(status, 200, label)
            self.assertTrue(reply["result"]["isError"], label)
            self.assertEqual(reply["result"]["structuredContent"]["error"], "forbidden", label)

        _, strict = self._call(self.tokens["ops-b"]["access_token"], ops_transport.EXEC, {
            "action": "uptime", "args": {}, "timeout": 10,
            "request_id": "strict-reject", "subject": "forged",
        }, 102)
        self.assertTrue(strict["result"]["isError"])
        self.assertEqual(strict["result"]["structuredContent"]["error"], "invalid_arguments")

        static_status, static_list = self._rpc_http(
            "static-fixture-token", _rpc("tools/list", request_id=110))
        self.assertEqual(static_status, 200)
        self.assertFalse(any(name in {tool["name"] for tool in static_list["result"]["tools"]}
                             for name in ops_gateway.TOOLS))
        status, static_call = self._call("static-fixture-token", ops_transport.CAPABILITIES, {}, 111)
        self.assertEqual(status, 200)
        self.assertTrue(static_call["result"]["isError"])

        expired = self.tokens["reader"]["access_token"]
        data = oauth._load()
        data["tokens"][expired]["exp"] = 0
        oauth._save(data)
        status, rejected = self._rpc_http(expired, _rpc("tools/list", request_id=120))
        self.assertEqual(status, 401)
        self.assertEqual(rejected["error"]["code"], -32001)

        replacement = self._issue_extra("wrong-audience", "520001", "mcp", "reader")
        data = oauth._load()
        data["tokens"][replacement]["audience"] = "https://other.example.invalid"
        oauth._save(data)
        self.assertEqual(self._rpc_http(replacement, _rpc("tools/list", request_id=121))[0], 401)

        requested_without_grant = self.tokens["runner-wildcard"]
        self.assertNotIn("ops:diagnostics", requested_without_grant["scope"].split())
        wrong_issuer = self._issue_extra("wrong-issuer", "520002", "mcp", "reader")
        data = oauth._load()
        data["tokens"][wrong_issuer].update({
            "scope": "mcp ops:diagnostics", "issuer": "https://attacker.example.invalid",
            "subject": "subject", "ops_grant_version": 1,
        })
        oauth._save(data)
        _, attacker_list = self._rpc_http(wrong_issuer, _rpc("tools/list", request_id=122))
        self.assertNotIn(ops_transport.CAPABILITIES,
                         {tool["name"] for tool in attacker_list["result"]["tools"]})
        _, attacker_call = self._call(wrong_issuer, ops_transport.CAPABILITIES, {}, 123)
        self.assertEqual(attacker_call["result"]["structuredContent"]["error"], "forbidden")

        revoked_ops = self.tokens["ops-a"]
        self.assertTrue(oauth.revoke_ops(ISSUER, SUBJECT_A))
        _, revoked_list = self._rpc_http(revoked_ops["access_token"], _rpc("tools/list", request_id=130))
        self.assertNotIn(ops_transport.CAPABILITIES,
                         {tool["name"] for tool in revoked_list["result"]["tools"]})
        _, revoked_call = self._call(revoked_ops["access_token"],
                                     ops_transport.CAPABILITIES, {}, 131)
        self.assertTrue(revoked_call["result"]["isError"])
        self.assertEqual(revoked_call["result"]["structuredContent"]["error"], "forbidden")

        rotated_status, _, rotated = self._post("/token", urlencode({
            "grant_type": "refresh_token",
            "client_id": self.clients["ops-a"]["client_id"],
            "refresh_token": revoked_ops["refresh_token"],
        }))
        self.assertEqual(rotated_status, 200)
        self.assertNotIn("ops:diagnostics", rotated["scope"].split())
        self.assertTrue(oauth.grant_ops(ISSUER, SUBJECT_A))
        _, stale_call = self._call(rotated["access_token"], ops_transport.CAPABILITIES, {}, 132)
        self.assertTrue(stale_call["result"]["isError"])
        self.tokens["ops-a"]["access_token"] = self._issue_extra(
            "reauthorized-a", SUBJECT_A, "mcp ops:diagnostics", "reader")

        # Use a token issued by Ops-B's own OAuth client. Reader is the wrong
        # client for this family, even though its identity is Ops-B.
        token_to_revoke = self._issue_extra(
            "ops-b-client-revocation", SUBJECT_B, "mcp ops:diagnostics", "reader",
            client_label="ops-b")
        reader_client_id = self.clients["reader"]["client_id"]
        other_client_id = self.clients["ops-b"]["client_id"]
        self.assertNotEqual(reader_client_id, other_client_id)
        token_entry = oauth.resolve(token_to_revoke)
        self.assertIsNotNone(token_entry)
        self.assertEqual(token_entry["client_id"], other_client_id)
        family_id = token_entry["family_id"]

        wrong_client_status, _, _ = self._post("/revoke", urlencode({
            "token": token_to_revoke, "client_id": reader_client_id,
        }))
        self.assertEqual(wrong_client_status, 200)
        self.assertIsNotNone(oauth.resolve(token_to_revoke))
        wrong_client_list_status, wrong_client_list = self._rpc_http(
            token_to_revoke, _rpc("tools/list", request_id=139))
        self.assertEqual(wrong_client_list_status, 200)
        self.assertIn(ops_transport.CAPABILITIES,
                      {tool["name"] for tool in wrong_client_list["result"]["tools"]})

        correct_client_status, _, _ = self._post("/revoke", urlencode({
            "token": token_to_revoke, "client_id": other_client_id,
        }))
        self.assertEqual(correct_client_status, 200)
        revoked_data = oauth._load()
        self.assertTrue(revoked_data["families"][family_id]["revoked"])
        self.assertFalse(any(entry.get("family_id") == family_id
                             for entry in revoked_data["tokens"].values()))
        self.assertFalse(any(entry.get("family_id") == family_id
                             for entry in revoked_data["refresh"].values()))
        self.assertIsNone(oauth.resolve(token_to_revoke))
        self.assertEqual(self._rpc_http(token_to_revoke,
                                        _rpc("tools/list", request_id=140))[0], 401)
        self.tokens["ops-b"]["access_token"] = self._issue_extra(
            "reauthorized-b", SUBJECT_B, "mcp ops:diagnostics", "reader")

    def _issue_extra(self, label, subject, scope, profile, client_label="reader"):
        client = self.clients[client_label]
        verifier = "extra-verifier-" + label
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).decode("ascii").rstrip("=")
        fields = {
            "client_id": client["client_id"], "redirect_uri": client["redirect_uris"][0],
            "response_type": "code", "code_challenge_method": "S256",
            "code_challenge": challenge, "scope": scope, "login_ticket": "fixture-" + label,
        }
        who = {"name": label, "profile": profile,
               "issuer": ISSUER, "subject": subject}
        from unittest.mock import patch
        with patch.object(oauth.GITHUB, "consume_ticket", return_value=who):
            consent = self._post("/authorize", urlencode(fields))
        code = parse_qs(urlsplit(consent[1]).query)["code"][0]
        status, _, pair = self._post("/token", urlencode({
            "grant_type": "authorization_code", "client_id": client["client_id"],
            "redirect_uri": client["redirect_uris"][0], "code": code,
            "code_verifier": verifier,
        }))
        self.assertEqual(status, 200)
        return pair["access_token"]

    def test_zz_runtime_offline_hides_ops_tools_and_direct_call_fails_closed(self):
        if not RUNTIME_PID:
            self.skipTest("CI did not provide the isolated runtime process ID")
        result = subprocess.run(["sudo", "-n", "kill", "-TERM", RUNTIME_PID],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        deadline = time.monotonic() + 8
        while Path(SOCKET_PATH).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(Path(SOCKET_PATH).exists())
        token = self.tokens["ops-b"]["access_token"]
        _, listed = self._rpc_http(token, _rpc("tools/list", request_id=150))
        self.assertNotIn(ops_transport.CAPABILITIES,
                         {tool["name"] for tool in listed["result"]["tools"]})
        _, call = self._call(token, ops_transport.CAPABILITIES, {}, 151)
        self.assertTrue(call["result"]["isError"])
        self.assertEqual(call["result"]["structuredContent"]["error"], "unavailable")
        runtime_user = os.environ["MLOG_OPS_RUNTIME_USER"]
        ops_root = os.environ["MLOG_OPS_RUNTIME_ROOT"]
        runtime_config = os.environ["MLOG_OPS_RUNTIME_CONFIG"]
        restarted = subprocess.Popen([
            "sudo", "-n", "-u", runtime_user, "env", "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONPATH=" + ops_root, "bash", "-c",
            'echo "$$" > "$1"; shift; exec "$@"', "bash", RUNTIME_PID_FILE,
            sys.executable, "-m", "mlogent_ops.server_runtime",
            "--config", runtime_config, "--socket", SOCKET_PATH,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 10
        while not Path(SOCKET_PATH).exists() and time.monotonic() < deadline:
            if restarted.poll() is not None:
                self.fail("Ops runtime failed to restart")
            time.sleep(0.05)
        self.assertTrue(Path(SOCKET_PATH).exists())
        _, restored = self._rpc_http(token, _rpc("tools/list", request_id=152))
        self.assertIn(ops_transport.CAPABILITIES,
                      {tool["name"] for tool in restored["result"]["tools"]})
        restarted_pid = Path(RUNTIME_PID_FILE).read_text(encoding="ascii").strip()
        stop = subprocess.run(["sudo", "-n", "kill", "-TERM", restarted_pid],
                              capture_output=True, text=True)
        self.assertEqual(stop.returncode, 0, stop.stderr)
        deadline = time.monotonic() + 8
        while Path(SOCKET_PATH).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(Path(SOCKET_PATH).exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
