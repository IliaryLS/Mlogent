"""Bounded transport for the Mlogent-Ops V1 local protocol."""

import json
import math
import re
import socket
import threading
import time


DEFAULT_SOCKET = "/run/mlogent-server-runtime/ops.sock"
MAX_REQUEST = 8192
MAX_RESPONSE = 64 * 1024
EXEC = "ops_exec"
START = "ops_start"
CANCEL = "ops_cancel"
STATUS = "ops_status"
READ = "ops_read"
LIST = "ops_list"
CAPABILITIES = "ops_capabilities"
EXECUTION = {EXEC, START}
CONTROL = {CANCEL, STATUS, READ, LIST, CAPABILITIES}
ACTIONS = {"uptime", "cpu", "memory", "disk", "processes", "network",
           "service_status", "service_logs"}
STATES = {"running", "exited", "timed_out", "cancelled", "launch_failed",
          "cleanup_failed"}
UNIT_ACTIONS = {"service_status", "service_logs"}
ERRORS = frozenset({
    "invalid_request", "unsupported_version", "forbidden", "invalid_arguments",
    "action_denied", "request_conflict", "result_expired", "capacity",
    "task_not_found", "invalid_cursor", "unavailable", "degraded",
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


def _fields(value, names):
    return isinstance(value, dict) and value.keys() == set(names.split())


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _enum(value, options):
    return isinstance(value, str) and value in options


def _task(value):
    if not _fields(value, "task_id action state created_at exit_code truncated"):
        return False
    task_id, state, created = value["task_id"], value["state"], value["created_at"]
    exit_code, truncated = value["exit_code"], value["truncated"]
    return (
        isinstance(task_id, str) and re.fullmatch("[0-9a-f]{32}", task_id)
        and _enum(value["action"], ACTIONS) and _enum(state, STATES)
        and type(created) in {int, float} and 0 <= created <= 253402300799
        and math.isfinite(created)
        and (_integer(exit_code, -255, 255) if state == "exited" else exit_code is None)
        and _fields(truncated, "stdout stderr")
        and all(type(flag) is bool for flag in truncated.values())
    )


def _capabilities(value):
    base = "actions max_timeout result_retention_seconds request_deduplication_seconds"
    if not _fields(value, base + " degraded accepting_tasks"):
        return False
    if type(value["degraded"]) is not bool or value["accepting_tasks"] is not (not value["degraded"]):
        return False
    actions = value["actions"]
    if not isinstance(actions, dict) or not actions.keys() <= ACTIONS:
        return False
    for action, spec in actions.items():
        if action in UNIT_ACTIONS:
            if not _fields(spec, "units") or not isinstance(spec["units"], list):
                return False
            if not all(isinstance(unit, str) and unit for unit in spec["units"]):
                return False
        elif not _fields(spec, ""):
            return False
    return (
        _integer(value["max_timeout"], 1, 30)
        and _integer(value["result_retention_seconds"], 1, 2**31 - 1)
        and _integer(value["request_deduplication_seconds"], 1, 2**31 - 1)
    )


def _result_valid(op, result, arguments):
    if op == CAPABILITIES:
        return _capabilities(result)
    if op == LIST:
        return (_fields(result, "tasks") and isinstance(result["tasks"], list)
                and len(result["tasks"]) <= 34 and all(_task(task) for task in result["tasks"]))
    if op == READ:
        if not _fields(result, "data next_cursor untrusted eof truncated"):
            return False
        data, cursor = result["data"], result["next_cursor"]
        start, limit = arguments.get("cursor"), arguments.get("limit")
        return (
            isinstance(data, str) and _integer(start, 0, 32768) and _integer(limit, 1, 4096)
            and len(data) <= limit and _integer(cursor, 0, 32768)
            and cursor == start + len(data) and result["untrusted"] is True
            and type(result["eof"]) is bool and type(result["truncated"]) is bool
        )
    return (
        _task(result)
        and (op not in {EXEC, CANCEL} or result["state"] != "running")
        and (result["action"] == arguments.get("action") if op in EXECUTION
             else result["task_id"] == arguments.get("task_id"))
    )


class OpsTransport:
    """One connection per request, with no queue and no automatic retry."""

    def __init__(self, path=DEFAULT_SOCKET, *, concurrency=4, control_concurrency=2):
        self._path = path
        self._execution_slots = threading.BoundedSemaphore(concurrency)
        self._control_slots = threading.BoundedSemaphore(control_concurrency)

    def exchange(self, op, subject, arguments):
        if not _enum(op, EXECUTION | CONTROL):
            raise OpsTransportError("invalid_arguments")
        timeout = arguments.get("timeout", 0)
        if op in EXECUTION and not _integer(timeout, 1, 30):
            raise OpsTransportError("invalid_arguments")
        execution_timeout = timeout if op == EXEC else 0
        slots = self._execution_slots if op in EXECUTION else self._control_slots
        envelope = dict(arguments)
        envelope.update(v=1, op=op, subject=subject, scope="ops:diagnostics")
        try:
            frame = json.dumps(envelope, allow_nan=False, ensure_ascii=False).encode("utf-8") + b"\n"
        except (ValueError, TypeError, RecursionError) as exc:
            raise OpsTransportError("invalid_arguments") from exc
        if len(frame) > MAX_REQUEST:
            raise OpsTransportError("invalid_arguments")
        if not slots.acquire(blocking=False):
            raise OpsTransportError("capacity")
        try:
            return self._exchange(frame, execution_timeout, op, arguments)
        finally:
            slots.release()

    def _exchange(self, frame, execution_timeout, op, arguments):
        mutates = op in EXECUTION or op == CANCEL
        if not hasattr(socket, "AF_UNIX"):
            raise OpsTransportError("unavailable")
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
                            reply = _decode(response)
                            if reply["ok"] and not _result_valid(op, reply["result"], arguments):
                                raise ValueError("invalid operation result")
                            return reply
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
