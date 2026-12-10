"""Bounded transport for the Mlogent-Ops V1 local protocol."""

import json
import socket
import threading
import time


DEFAULT_SOCKET = "/run/mlogent-server-runtime/ops.sock"
MAX_REQUEST = 8192
MAX_RESPONSE = 64 * 1024
ERRORS = frozenset({
    "invalid_request", "unsupported_version", "forbidden", "invalid_arguments",
    "action_denied", "request_conflict", "result_expired", "capacity",
    "task_not_found", "invalid_cursor", "unavailable",
})


class OpsTransportError(Exception):
    """A gateway fault, with uncertainty tracked independently of its cause."""

    def __init__(self, code, *, outcome_unknown=False):
        super().__init__(code)
        self.code = code
        self.outcome_unknown = outcome_unknown


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("invalid JSON number")


def _decode(frame):
    response = json.loads(
        frame.decode("utf-8"), object_pairs_hook=_unique_object,
        parse_constant=_reject_constant,
    )
    if not isinstance(response, dict) or type(response.get("v")) is not int:
        raise ValueError("invalid response envelope")
    if response["v"] != 1 or type(response.get("ok")) is not bool:
        raise ValueError("invalid response envelope")
    if response["ok"]:
        if response.keys() == {"v", "ok", "result"} and isinstance(response["result"], dict):
            return response
    elif response.keys() == {"v", "ok", "error"}:
        error = response["error"]
        if isinstance(error, str) and error in ERRORS:
            return response
    raise ValueError("invalid response envelope")


def _set_deadline(sock, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    sock.settimeout(remaining)


class OpsTransport:
    """One connection per request, with no queue and no automatic retry."""

    def __init__(self, path=DEFAULT_SOCKET, *, concurrency=4):
        self._path = path
        self._slots = threading.BoundedSemaphore(concurrency)

    def exchange(self, op, subject, arguments, *, execution_timeout=0):
        envelope = dict(arguments)
        envelope.update(v=1, op=op, subject=subject, scope="ops:diagnostics")
        try:
            frame = json.dumps(envelope, allow_nan=False, ensure_ascii=False).encode("utf-8") + b"\n"
        except (ValueError, TypeError, RecursionError) as exc:
            raise OpsTransportError("invalid_arguments") from exc
        if len(frame) > MAX_REQUEST:
            raise OpsTransportError("invalid_arguments")
        if not self._slots.acquire(blocking=False):
            raise OpsTransportError("capacity")
        try:
            return self._exchange(frame, execution_timeout, op in {"exec", "start", "cancel"})
        finally:
            self._slots.release()

    def _exchange(self, frame, execution_timeout, mutates):
        sent_or_partial = False
        started = time.monotonic()
        overall_deadline = started + 5 + execution_timeout
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                _set_deadline(sock, started + 1)
                sock.connect(self._path)
                _set_deadline(sock, min(overall_deadline, time.monotonic() + 1))
                sent_or_partial = True
                sock.sendall(frame)
                deadline = min(overall_deadline, time.monotonic() + 3 + execution_timeout)
                response = bytearray()
                while True:
                    _set_deadline(sock, deadline)
                    chunk = sock.recv(min(8192, MAX_RESPONSE + 1 - len(response)))
                    if not chunk:
                        if response.endswith(b"\n") and response.count(b"\n") == 1:
                            return _decode(response)
                        raise ValueError("incomplete or multiple response lines")
                    response.extend(chunk)
                    if len(response) > MAX_RESPONSE:
                        raise ValueError("response exceeds frame limit")
        except TimeoutError as exc:
            raise OpsTransportError("timeout", outcome_unknown=mutates and sent_or_partial) from exc
        except OSError as exc:
            raise OpsTransportError("unavailable", outcome_unknown=mutates and sent_or_partial) from exc
        except (ValueError, RecursionError) as exc:
            raise OpsTransportError("protocol_error", outcome_unknown=mutates and sent_or_partial) from exc
