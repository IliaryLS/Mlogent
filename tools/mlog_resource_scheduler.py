"""Cross-process, bounded resource admission for MCP work.

The scheduler owns short SQLite transactions only. A granted resource is a
lease row in a WAL database; application work runs after that transaction has
closed. Heartbeats recover capacity after process death, while context-manager
cleanup releases it on success, timeout, cancellation, or exception.
"""
from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time
import uuid

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from mlogent.mcp.router import normalize_tool_call  # noqa: E402


ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("MLOG_RESOURCE_DB", ROOT / "out" / "resource-scheduler.sqlite3"))
LEASE_SECONDS = 45.0
HEARTBEAT_SECONDS = 0.5
POLL_SECONDS = 0.025
_CURRENT_CANCELLATION = ContextVar("mlog_resource_cancellation", default=None)
_CURRENT_RESOURCES = ContextVar("mlog_resource_ownership", default=(None, ()))


def current_cancellation_token():
    return _CURRENT_CANCELLATION.get()


def current_resource_principal():
    return _CURRENT_RESOURCES.get()[0]


class ResourceError(RuntimeError):
    code = "resource_error"


class ResourceCapacityError(ResourceError):
    code = "resource_capacity"


class ResourceTimeout(ResourceError):
    code = "resource_timeout"


class ResourceCancelled(ResourceError):
    code = "resource_cancelled"


@dataclass
class ResourceRequest:
    task_id: str
    principal: str
    resource_type: str
    resource_id: str
    operation: str = "exclusive"  # exclusive | read | write
    priority: int = 0
    timeout: float = 90.0
    cancellation_token: threading.Event | None = None
    capacity: int = 1
    queue_limit: int = 32
    lease_seconds: float = LEASE_SECONDS
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self):
        for name in ("task_id", "principal", "resource_type", "resource_id"):
            if not str(getattr(self, name) or "").strip():
                raise ValueError("%s must be non-empty" % name)
        if self.operation not in ("exclusive", "read", "write"):
            raise ValueError("operation must be exclusive, read or write")
        if type(self.priority) is not int:
            raise ValueError("priority must be an integer")
        if self.timeout < 0 or self.capacity < 1 or self.queue_limit < 0 or self.lease_seconds <= 0:
            raise ValueError("invalid timeout, capacity, queue limit or lease duration")

    def check_cancelled(self):
        if self.cancellation_token is not None and self.cancellation_token.is_set():
            raise ResourceCancelled("resource request was cancelled")


class ResourceLease:
    def __init__(self, scheduler: "ResourceScheduler", request: ResourceRequest,
                 wait_seconds: float, queue_depth: int):
        self.scheduler = scheduler
        self.request = request
        self.resource_wait_seconds = wait_seconds
        self.resource_queue_depth = queue_depth
        self.resource_hold_seconds = 0.0
        self._released = False
        self._stop = threading.Event()
        self._cancelled = False
        self._thread = None
        self._started = time.monotonic()

    def __enter__(self):
        self._thread = threading.Thread(target=self._heartbeat, name="resource-lease-heartbeat", daemon=True)
        self._thread.start()
        return self

    def _heartbeat(self):
        while not self._stop.wait(HEARTBEAT_SECONDS):
            state = self.scheduler._heartbeat(self.request)
            if not state:
                self._cancelled = True
                if self.request.cancellation_token is not None:
                    self.request.cancellation_token.set()
                return
            if state == "cancel_requested":
                if self.request.cancellation_token is not None:
                    self.request.cancellation_token.set()

    def check_cancelled(self):
        if self._cancelled:
            raise ResourceCancelled("resource lease was cancelled or lost")
        self.request.check_cancelled()

    def _stop_heartbeat(self):
        if self._released:
            return None
        self._released = True
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=HEARTBEAT_SECONDS + 1)
        self.resource_hold_seconds = max(0.0, time.monotonic() - self._started)
        return self.resource_hold_seconds

    def release(self):
        held = self._stop_heartbeat()
        if held is not None:
            self.scheduler._release(self.request, held)

    def __exit__(self, *_exc):
        self.release()


class ResourceScheduler:
    """A small host-local lease coordinator shared by MCP processes."""

    def __init__(self, path: str | os.PathLike = DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._metrics_lock = threading.Lock()
        self._metrics = {}
        self._init_db()

    def _connect(self):
        cx = sqlite3.connect(str(self.path), timeout=5.0, isolation_level=None)
        cx.execute("PRAGMA busy_timeout=5000")
        cx.execute("PRAGMA synchronous=NORMAL")
        return cx

    def _init_db(self):
        with closing(self._connect()) as cx:
            cx.execute("PRAGMA journal_mode=WAL")
            cx.execute("""CREATE TABLE IF NOT EXISTS resource_requests(
                request_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, principal TEXT NOT NULL,
                resource_type TEXT NOT NULL, resource_id TEXT NOT NULL, operation TEXT NOT NULL,
                priority INTEGER NOT NULL, state TEXT NOT NULL, created REAL NOT NULL,
                deadline REAL NOT NULL, expires REAL NOT NULL)""")
            cx.execute("CREATE INDEX IF NOT EXISTS resource_queue_idx ON resource_requests(resource_type,resource_id,state,priority,created)")
            cx.execute("""CREATE TABLE IF NOT EXISTS resource_principals(
                resource_type TEXT NOT NULL, resource_id TEXT NOT NULL,
                principal TEXT NOT NULL, last_granted REAL NOT NULL,
                PRIMARY KEY(resource_type,resource_id,principal))""")

    @staticmethod
    def _scope(request):
        return request.resource_type, request.resource_id

    def _admit(self, request: ResourceRequest):
        now = time.time()
        deadline = now + request.timeout
        with closing(self._connect()) as cx:
            cx.execute("BEGIN IMMEDIATE")
            cx.execute("DELETE FROM resource_requests WHERE state IN ('active','cancel_requested') AND expires<=?", (now,))
            cx.execute("DELETE FROM resource_requests WHERE state='queued' AND deadline<=?", (now,))
            queued = cx.execute("SELECT count(*) FROM resource_requests WHERE resource_type=? AND resource_id=? AND state='queued'",
                                self._scope(request)).fetchone()[0]
            if queued >= request.queue_limit:
                cx.execute("ROLLBACK")
                raise ResourceCapacityError("%s/%s queue is full" % self._scope(request))
            cx.execute("INSERT INTO resource_requests VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (request.request_id, request.task_id, request.principal,
                        request.resource_type, request.resource_id, request.operation,
                        request.priority, "queued", now, deadline, deadline))
            queued_depth = queued + 1
            cx.execute("COMMIT")
        self._metric(request, depth=queued_depth)
        return deadline

    def _attempt_grant(self, request: ResourceRequest, deadline: float):
        now = time.time()
        scope = self._scope(request)
        with closing(self._connect()) as cx:
            cx.execute("BEGIN IMMEDIATE")
            cx.execute("DELETE FROM resource_requests WHERE state IN ('active','cancel_requested') AND expires<=?", (now,))
            cx.execute("DELETE FROM resource_requests WHERE state='queued' AND deadline<=?", (now,))
            current = cx.execute("SELECT state FROM resource_requests WHERE request_id=?", (request.request_id,)).fetchone()
            if not current:
                cx.execute("COMMIT")
                return None
            if current[0] == "cancelled":
                cx.execute("COMMIT")
                raise ResourceCancelled("resource request was cancelled")
            rows = cx.execute("""SELECT request_id,principal,operation,priority,created
                FROM resource_requests WHERE resource_type=? AND resource_id=? AND state='queued'
                ORDER BY priority DESC,created,request_id""", scope).fetchall()
            active = cx.execute("""SELECT principal,operation FROM resource_requests
                WHERE resource_type=? AND resource_id=? AND state IN ('active','cancel_requested')""", scope).fetchall()
            active_by_principal = {}
            for principal, _operation in active:
                active_by_principal[principal] = active_by_principal.get(principal, 0) + 1
            last_granted = {(principal): granted for principal, granted in cx.execute(
                "SELECT principal,last_granted FROM resource_principals WHERE resource_type=? AND resource_id=?",
                scope).fetchall()}
            heads = {}
            for row in rows:
                rid, principal, operation, priority, created = row
                heads.setdefault(principal, row)
            candidate = min(heads.values(), key=lambda r: (
                -r[3], active_by_principal.get(r[1], 0),
                last_granted.get(r[1], 0.0), r[4], r[0])) if heads else None
            current_ops = [op for _principal, op in active]
            compatible = False
            if candidate and candidate[0] == request.request_id:
                if request.operation == "read":
                    earlier_writer = any(r[2] != "read" and (r[3] > request.priority or
                                          (r[3] == request.priority and (r[4], r[0]) < (candidate[4], candidate[0])))
                                         for r in rows)
                    compatible = (not any(op != "read" for op in current_ops)
                                   and sum(op == "read" for op in current_ops) < request.capacity
                                   and not earlier_writer)
                else:
                    compatible = not active
            if compatible:
                depth = len(rows) - 1
                cx.execute("UPDATE resource_requests SET state='active',expires=? WHERE request_id=?",
                           (now + request.lease_seconds, request.request_id))
                cx.execute("""INSERT INTO resource_principals
                    (resource_type,resource_id,principal,last_granted) VALUES(?,?,?,?)
                    ON CONFLICT(resource_type,resource_id,principal)
                    DO UPDATE SET last_granted=excluded.last_granted""",
                    (request.resource_type, request.resource_id, request.principal, now))
                cx.execute("COMMIT")
                return depth
            cx.execute("COMMIT")
        return None

    def acquire(self, request: ResourceRequest) -> ResourceLease:
        deadline = self._admit(request)
        start = time.monotonic()
        try:
            while True:
                request.check_cancelled()
                if time.time() >= deadline:
                    raise ResourceTimeout("timed out waiting for %s/%s" % self._scope(request))
                depth = self._attempt_grant(request, deadline)
                if depth is not None:
                    wait = max(0.0, time.monotonic() - start)
                    self._metric(request, wait=wait, depth=depth)
                    return ResourceLease(self, request, wait, depth)
                time.sleep(POLL_SECONDS)
        except BaseException:
            self._cancel_waiter(request)
            raise

    @contextmanager
    def hold(self, request: ResourceRequest):
        lease = self.acquire(request)
        try:
            with lease:
                lease.check_cancelled()
                yield lease
        finally:
            lease.release()

    @contextmanager
    def hold_many(self, requests):
        """Acquire multiple resources in one global order to prevent deadlocks."""
        ordered = sorted(requests, key=lambda r: (r.resource_type, r.resource_id, r.operation))
        token = ordered[0].cancellation_token if ordered else None
        context_token = _CURRENT_CANCELLATION.set(token)
        owner_token = _CURRENT_RESOURCES.set((ordered[0].principal if ordered else None,
            tuple((r.resource_type, r.resource_id) for r in ordered)))
        with ExitStack() as stack:
            try:
                leases = [stack.enter_context(self.hold(request)) for request in ordered]
                yield leases
            finally:
                _CURRENT_CANCELLATION.reset(context_token)
                _CURRENT_RESOURCES.reset(owner_token)

    @staticmethod
    def owns_current_resource(resource_type: str, resource_id: str) -> bool:
        _principal, resources = _CURRENT_RESOURCES.get()
        return (resource_type, str(resource_id)) in resources

    def _cancel_waiter(self, request):
        with closing(self._connect()) as cx:
            cx.execute("DELETE FROM resource_requests WHERE request_id=? AND state IN ('queued','cancelled')", (request.request_id,))

    def cancel(self, request_id: str) -> bool:
        with closing(self._connect()) as cx:
            cx.execute("BEGIN IMMEDIATE")
            cur = cx.execute("UPDATE resource_requests SET state=CASE WHEN state='queued' THEN 'cancelled' ELSE 'cancel_requested' END WHERE request_id=? AND state IN ('queued','active')",
                             (request_id,))
            cx.execute("COMMIT")
            return cur.rowcount == 1

    def cancel_task(self, task_id: str, principal: str) -> int:
        """Cancel queued work and signal active work owned by this principal."""
        with closing(self._connect()) as cx:
            cx.execute("BEGIN IMMEDIATE")
            cur = cx.execute("""UPDATE resource_requests
                SET state=CASE WHEN state='queued' THEN 'cancelled' ELSE 'cancel_requested' END
                WHERE task_id=? AND principal=? AND state IN ('queued','active')""",
                (str(task_id), str(principal)))
            cx.execute("COMMIT")
            return cur.rowcount

    def _heartbeat(self, request):
        with closing(self._connect()) as cx:
            cx.execute("UPDATE resource_requests SET expires=? WHERE request_id=? AND state IN ('active','cancel_requested')",
                       (time.time() + request.lease_seconds, request.request_id))
            row = cx.execute("SELECT state FROM resource_requests WHERE request_id=?", (request.request_id,)).fetchone()
            return row[0] if row else None

    def _release(self, request, hold_seconds):
        with closing(self._connect()) as cx:
            cx.execute("DELETE FROM resource_requests WHERE request_id=?", (request.request_id,))
        self._metric(request, hold=hold_seconds)

    def _metric(self, request, *, wait=None, hold=None, depth=None):
        key = "%s/%s" % self._scope(request)
        with self._metrics_lock:
            row = self._metrics.setdefault(key, {"acquires": 0, "wait_total": 0.0,
                                                 "wait_max": 0.0, "hold_total": 0.0,
                                                 "hold_max": 0.0, "queue_depth_max": 0})
            if wait is not None:
                row["acquires"] += 1
                row["wait_total"] += wait
                row["wait_max"] = max(row["wait_max"], wait)
            if hold is not None:
                row["hold_total"] += hold
                row["hold_max"] = max(row["hold_max"], hold)
            if depth is not None:
                row["queue_depth_max"] = max(row["queue_depth_max"], depth)

    def snapshot(self):
        with self._metrics_lock:
            metrics = {key: dict(value) for key, value in self._metrics.items()}
        with closing(self._connect()) as cx:
            rows = cx.execute("""SELECT resource_type,resource_id,state,count(*) FROM resource_requests
                GROUP BY resource_type,resource_id,state""").fetchall()
        current = {}
        for rtype, rid, state, count in rows:
            current.setdefault("%s/%s" % (rtype, rid), {})[state] = count
        for key, state in current.items():
            metrics.setdefault(key, {}).update(state)
        return {key: {"resource_wait_seconds": value.get("wait_total", 0.0),
                      "resource_hold_seconds": value.get("hold_total", 0.0),
                      "resource_queue_depth": value.get("queued", 0),
                      "active": value.get("active", 0) + value.get("cancel_requested", 0),
                      "max_wait_seconds": value.get("wait_max", 0.0),
                      "max_hold_seconds": value.get("hold_max", 0.0),
                      "max_queue_depth": value.get("queue_depth_max", 0),
                      "acquires": value.get("acquires", 0)}
                for key, value in metrics.items()}

    def reset_metrics(self):
        """Reset this process's counters without touching active leases/queues."""
        with self._metrics_lock:
            self._metrics.clear()


SCHEDULER = ResourceScheduler()


def static_capacity():
    return max(1, min(4, os.cpu_count() or 1))


STATIC_TOOLS = frozenset({
    "mlog_doctor", "mlog_check", "mlog_ir", "mlog_values", "mlog_extract",
    "marker_from_svg", "mindcode_compile", "mlog_fidelity", "mlog_gen", "mlog_inject",
    "mlog_kb", "mlog_analyze", "mlog_code", "mlog_schem",
})
SIMULATION_TOOLS = frozenset({
    "mlog_sim", "mlog_trace", "mlog_explore", "scenario_run",
})


def requests_for_tool(name: str, arguments: dict, *, task_id: str, principal: str,
                      root: str | os.PathLike = ROOT, world_tools=(), world_reads=()):
    """Map an already-authorized tool call to reviewed resource domains.

    Unclassified handlers deliberately retain a single legacy lane until their
    state and side effects have been inspected.
    """
    root_id = str(Path(root).resolve())
    cancellation = threading.Event()
    request = lambda kind, rid, op="exclusive", cap=1, queue=32, timeout=90: ResourceRequest(
        task_id=str(task_id), principal=str(principal), resource_type=kind,
        resource_id=str(rid), operation=op, priority=0, timeout=timeout,
        cancellation_token=cancellation, capacity=cap, queue_limit=queue)

    call = normalize_tool_call(name, arguments if isinstance(arguments, dict) else {})
    norm_args = call.arguments
    canonical = call.canonical_tool

    def artifact(value, operation):
        path = Path(str(value)).expanduser()
        if not path.is_absolute():
            path = Path(root_id) / path
        return request("artifact", path.resolve(), operation,
                       cap=4 if operation == "read" else 1,
                       queue=32, timeout=30)

    # mlog_diff always runs the offline executor and the live game world, even
    # when called through the legacy V1 alias. Hold both resource domains for
    # the whole comparison so it cannot race another simulation or world write.
    if canonical == "mlog_analyze" and call.sub_action == "diff":
        resources = [
            request("simulation_pool", "host", "exclusive", cap=1, queue=8, timeout=90),
            request("world", root_id, "write", cap=1, queue=16),
        ]
        if isinstance(norm_args.get("path"), str) and norm_args["path"].strip():
            resources.append(artifact(norm_args["path"], "read"))
        return resources

    if canonical == "mlog_world_read":
        return [request("world", root_id, "read", cap=4, queue=16)]
    if canonical == "mlog_world_write":
        return [request("world", root_id, "write", cap=1, queue=16)]

    if name in world_tools or (name in {"mlog_diff", "mlog_explore", "scenario_run"}
                               and norm_args.get("via") == "world"):
        read = name in world_reads
        return [request("world", root_id, "read" if read else "write",
                        cap=4 if read else 1, queue=16)]

    if canonical == "mlog_kb" and call.sub_action == "artifact":
        return [request("artifact", norm_args.get("ref") or "unknown", "read", cap=4, queue=32, timeout=10)]

    is_validate_only = (
        (name == "mlog_validate" and not norm_args.get("ticks"))
        or (canonical == "mlog_sim" and call.sub_action == "validate" and not norm_args.get("ticks"))
    )
    if (name in SIMULATION_TOOLS or canonical == "mlog_sim") and not is_validate_only:
        if norm_args.get("via") == "world":
            return [request("world", root_id, "write", cap=1, queue=16)]
        resources = [request("simulation_pool", "host", "exclusive", cap=1, queue=8, timeout=90)]
        if canonical == "mlog_sim":
            for key in ("path", "save", "scene"):
                if isinstance(norm_args.get(key), str) and norm_args[key].strip():
                    resources.append(artifact(norm_args[key], "read"))
            if isinstance(norm_args.get("project"), str) and norm_args["project"].strip():
                resources.append(artifact(norm_args["project"], "write"))
        return resources

    if name in STATIC_TOOLS or canonical in ("mlog_kb", "mlog_analyze", "mlog_code", "mlog_schem") or is_validate_only:
        resources = [request("static_pool", "host", "read", cap=static_capacity(), queue=32)]
        for key in ("path", "mnd_path"):
            if isinstance(norm_args.get(key), str) and norm_args[key].strip():
                resources.append(artifact(norm_args[key], "read"))
        if canonical == "mlog_code" and call.sub_action == "generate" and isinstance(norm_args.get("source"), str) and norm_args["source"].strip():
            resources.append(artifact(norm_args["source"], "read"))
        if canonical == "mlog_code" and call.sub_action in ("generate", "compile") and isinstance(norm_args.get("out"), str) and norm_args["out"].strip():
            resources.append(artifact(norm_args["out"], "write"))
        return resources

    if name == "world_dashboard":
        return [request("world", root_id, "read", cap=4, queue=16)]
    if name in ("mlog_signature_request", "mlog_signature_submit"):
        resources = [request("app_state", root_id, "write", cap=1, queue=32)]
        if name == "mlog_signature_submit":
            resources.append(request("static_pool", "host", "read",
                                     cap=static_capacity(), queue=32))
        return resources
    if name == "mlog_task" or (canonical == "mlog_ops" and call.sub_action == "task"):
        return []
    return [request("legacy", "host", "exclusive", cap=1, queue=32)]
