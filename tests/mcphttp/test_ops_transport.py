import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import mlog_ops_transport as ops


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.transport = ops.OpsTransport(concurrency=1, control_concurrency=1)
        self.arguments = {"timeout": 1, "action": "uptime", "args": {}, "request_id": "test"}

    def test_uncertainty_and_no_retry(self):
        for op in (ops.EXEC, ops.START, ops.CANCEL, ops.STATUS):
            for stage, failure, code in (
                ("connect", OSError(), "unavailable"),
                ("sendall", OSError(), "unavailable"),
                ("recv", TimeoutError(), "timeout"),
                ("recv", ConnectionResetError(), "unavailable"),
                ("recv", [b"{broken}\n", b""], "protocol_error"),
                ("recv", [b'{"v":1,"ok":true,"result":{}}\n', b""], "protocol_error"),
                ("recv", [b"{}\n{}\n", b""], "protocol_error"),
                ("recv", [b"x" * 65537], "protocol_error"),
                ("recv", [b"{} ", b""], "protocol_error"),
            ):
                with self.subTest(op=op, stage=stage, code=code):
                    client = MagicMock()
                    setattr(getattr(client, stage), "side_effect", failure)
                    with (patch.object(ops.socket, "AF_UNIX", 1, create=True),
                          patch.object(ops.socket, "socket") as factory):
                        factory.return_value.__enter__.return_value = client
                        with self.assertRaises(ops.OpsTransportError) as caught:
                            self.transport.exchange(op, "subject", self.arguments)
                        factory.assert_called_once()
                        self.assertEqual(caught.exception.code, code)
                        self.assertEqual(caught.exception.outcome_unknown,
                                         stage != "connect" and op != ops.STATUS)

    def test_execution_saturation_reserves_control_capacity(self):
        self.assertTrue(self.transport._execution_slots.acquire(blocking=False))
        with self.assertRaisesRegex(ops.OpsTransportError, "capacity"):
            self.transport.exchange(ops.START, "subject", self.arguments)
        with patch.object(self.transport, "_exchange", return_value={}) as call:
            self.transport.exchange(ops.CANCEL, "subject", {})
            call.assert_called_once()

    def test_validation_before_connect(self):
        for op, arguments in (
            ("exec", self.arguments),
            (ops.EXEC, {**self.arguments, "timeout": True}),
            (ops.EXEC, {**self.arguments, "timeout": 31}),
            (ops.EXEC, {**self.arguments, "extra": "x" * 8192}),
        ):
            with self.subTest(op=op, arguments=list(arguments)):
                with patch.object(ops.socket, "socket") as factory:
                    with self.assertRaisesRegex(ops.OpsTransportError, "invalid_arguments"):
                        self.transport.exchange(op, "subject", arguments)
                    factory.assert_not_called()

    def test_envelope_and_result_validation(self):
        with self.assertRaises(ValueError):
            ops._decode(b'{"v":1,"v":1,"ok":false,"error":"degraded"}')
        for code in ("capacity", "degraded", "result_expired", "request_conflict"):
            frame = json.dumps(dict(v=1, ok=False, error=code)).encode()
            self.assertEqual(ops._decode(frame)["error"], code)
        task = dict(task_id="a" * 32, action="uptime", state="exited",
                    created_at=1.125, exit_code=2, truncated=dict(stdout=False, stderr=False))
        for op in (ops.EXEC, ops.START, ops.STATUS, ops.CANCEL):
            args = dict(action="uptime", task_id=task["task_id"])
            self.assertTrue(ops._result_valid(op, task, args))
            self.assertFalse(ops._result_valid(op, {**task, "exit_code": False}, args))
        self.assertTrue(ops._result_valid(ops.LIST, {"tasks": [task]}, {}))
        page = dict(data="中文", next_cursor=5, eof=True, truncated=False, untrusted=True)
        self.assertTrue(ops._result_valid(ops.READ, page, dict(cursor=3, limit=2)))
        self.assertFalse(ops._result_valid(ops.READ, {**page, "untrusted": False},
                                           dict(cursor=3, limit=2)))
        capabilities = dict(actions={"uptime": {}}, max_timeout=30,
                            result_retention_seconds=300, request_deduplication_seconds=900,
                            degraded=False, accepting_tasks=True)
        self.assertTrue(ops._result_valid(ops.CAPABILITIES, capabilities, {}))
        self.assertTrue(ops._result_valid(ops.CAPABILITIES,
                                         dict(capabilities, degraded=True, accepting_tasks=False), {}))
        self.assertFalse(ops._result_valid(ops.CAPABILITIES,
                                          {k: v for k, v in capabilities.items()
                                           if k not in {"degraded", "accepting_tasks"}}, {}))
        running = {**task, "state": "running", "exit_code": None}
        self.assertFalse(ops._result_valid(ops.EXEC, running,
                                           {"action": "uptime", "task_id": task["task_id"]}))
        self.assertTrue(ops._result_valid(ops.START, running,
                                          {"action": "uptime", "task_id": task["task_id"]}))
        self.assertFalse(ops._result_valid(ops.CANCEL, running,
                                           {"action": "uptime", "task_id": task["task_id"]}))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux AF_UNIX acceptance")
    def test_local_unix_socket_exchange(self):
        request = {}
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "ops.sock")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(path)
                listener.listen()
                listener.settimeout(2)

                def serve():
                    peer, _ = listener.accept()
                    with peer:
                        peer.settimeout(2)
                        with peer.makefile("rb") as stream:
                            request.update(json.loads(stream.readline()))
                        peer.sendall(b'{"v":1,"ok":true,"result":{"tasks":[]}}\n')

                worker = threading.Thread(target=serve, daemon=True)
                worker.start()
                result = ops.OpsTransport(path).exchange(ops.LIST, "subject", {})
                worker.join(2)
                self.assertEqual(result["result"], {"tasks": []})
                self.assertEqual(request, dict(v=1, op=ops.LIST, subject="subject",
                                               scope="ops:diagnostics"))


if __name__ == "__main__":
    unittest.main()
