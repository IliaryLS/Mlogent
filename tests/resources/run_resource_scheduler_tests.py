#!/usr/bin/env python3
"""Concurrency and recovery contracts for the host-local resource scheduler."""
from __future__ import annotations

from contextlib import closing
import multiprocessing as mp
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from mlog_resource_scheduler import (ResourceCancelled, ResourceCapacityError,
                                     ResourceRequest, ResourceScheduler,
                                     ResourceTimeout, requests_for_tool)
import mlog_resource_scheduler as resource_module


def _process_holder(db, gate, events):
    scheduler = ResourceScheduler(db)
    req = ResourceRequest("hold", "worker", "sim", "host", timeout=5, lease_seconds=3)
    gate.wait(5)
    with scheduler.hold(req):
        events.put(("start", time.monotonic()))
        time.sleep(.25)
        events.put(("end", time.monotonic()))


def _crash_holder(db):
    scheduler = ResourceScheduler(db)
    req = ResourceRequest("crash", "worker", "world", "one", timeout=5, lease_seconds=.35)
    lease = scheduler.acquire(req)
    lease.__enter__()
    os._exit(0)  # simulate process termination without lease cleanup


def _interrupted_reads(db, acquired, stop):
    """Leave both phases of both read lanes behind, as a killed stdio process does."""
    scheduler = ResourceScheduler(db)
    for kind in ("knowledge", "static_pool"):
        current = ResourceRequest("active", "reader", kind, "test", operation="read")
        scheduler.acquire(current)
        scheduler._admit(ResourceRequest("pending", "reader", kind, "test", operation="read"))
    acquired.set()
    stop.wait(15)
    os._exit(0)


class StdioStartupTests(unittest.TestCase):
    def _launch(self, platform, *, script=True, error=None):
        """Exercise the real entry point without replacing the process's sys or imports."""
        import builtins
        from types import SimpleNamespace

        entry = ROOT / "tools" / "mlog_mcp.py"
        caller = threading.current_thread()
        parallel = script and platform == "win32"
        started, catalog = threading.Event(), threading.Event()
        ready = threading.Event()
        attempts, reads = [], []
        typed = threading.local()

        class Input:
            def __iter__(self):
                reads.append(ready.is_set())
                return iter(())

        stream = SimpleNamespace(platform=platform, path=[str(entry.parent)], stdin=Input())

        def observe(name, *args, **kw):
            if name == "sys":
                return stream
            if name == "typing":
                module = builtins.__import__(name, *args, **kw)
                typed.ready = True
                return module
            if name == "mlog_resource_scheduler":
                attempts.append(threading.current_thread() is caller)
                if parallel:
                    self.assertFalse(attempts[-1], "scheduler blocks the catalog")
                    started.set()
                    self.assertTrue(getattr(typed, "ready", False), "typing may be incomplete")
                    self.assertTrue(catalog.wait(5), "catalog did not overlap scheduler startup")
                if error is not None:
                    raise error
                ready.set()
                return resource_module
            if name == "world_probe" and parallel:
                self.assertTrue(started.wait(5), "scheduler was not started")
                catalog.set()
            return builtins.__import__(name, *args, **kw)

        scope = {"__name__": "__main__" if script else "mlog_mcp", "__file__": str(entry),
                 "__builtins__": dict(vars(builtins), __import__=observe)}
        code = compile(entry.read_bytes(), str(entry), "exec")
        if error is not None:
            with self.assertRaises(type(error)) as caught:
                exec(code, scope)
            self.assertIs(caught.exception, error)
        elif script:
            with self.assertRaises(SystemExit) as done:
                exec(code, scope)
            self.assertEqual(done.exception.code, 0)
        else:
            exec(code, scope)
        self.assertEqual(attempts, [not parallel])
        self.assertEqual(reads, [True] if script and error is None else [])
        if error is None:
            self.assertIs(scope["_resource_scheduler"], resource_module)

    def test_windows_stdio_overlaps_scheduler_and_joins_before_input(self):
        self._launch("win32")

    def test_windows_stdio_propagates_scheduler_failure_without_retry_or_input(self):
        self._launch("win32", error=RuntimeError("scheduler initialization failed"))

    def test_import_and_non_windows_start_synchronously(self):
        self._launch("win32", script=False)
        self._launch("linux")


class ResourceSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="mlog-resources-")
        self.db = Path(self.tmp.name) / "resources.sqlite3"
        self.scheduler = ResourceScheduler(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def request(self, task, *, kind="pool", rid="one", op="exclusive", **kw):
        return ResourceRequest(task, kw.pop("principal", task), kind, rid,
                               operation=op, **kw)

    def test_same_resource_exclusive_and_metrics(self):
        entered, release = threading.Event(), threading.Event()
        finished = []
        first = self.request("first")
        second = self.request("second", timeout=2)

        def hold(req, wait=False):
            with self.scheduler.hold(req):
                if wait:
                    entered.set()
                    release.wait(2)
                else:
                    finished.append("second")

        t1 = threading.Thread(target=hold, args=(first, True))
        t1.start()
        self.assertTrue(entered.wait(1))
        t2 = threading.Thread(target=hold, args=(second, False))
        t2.start()
        time.sleep(.1)
        self.assertEqual(finished, [])
        release.set()
        t1.join(2); t2.join(2)
        self.assertEqual(finished, ["second"])
        metrics = self.scheduler.snapshot()["pool/one"]
        self.assertGreaterEqual(metrics["resource_wait_seconds"], .08)
        self.assertGreater(metrics["resource_hold_seconds"], 0)
        self.assertGreaterEqual(metrics["max_queue_depth"], 1)

    def test_queued_principals_rotate_before_same_principal_backlog(self):
        active = self.request("active-p1", principal="p1")
        lease = self.scheduler.acquire(active)
        lease.__enter__()
        p1_first = self.request("p1-first", principal="p1")
        p1_second = self.request("p1-second", principal="p1")
        p2_first = self.request("p2-first", principal="p2")
        deadlines = {r.request_id: self.scheduler._admit(r)
                     for r in (p1_first, p1_second, p2_first)}
        lease.release()
        self.assertIsNone(self.scheduler._attempt_grant(p1_first, deadlines[p1_first.request_id]))
        self.assertIsNotNone(self.scheduler._attempt_grant(p2_first, deadlines[p2_first.request_id]))
        self.scheduler._release(p2_first, 0)
        self.assertIsNotNone(self.scheduler._attempt_grant(p1_first, deadlines[p1_first.request_id]))
        self.scheduler._release(p1_first, 0)
        self.assertIsNotNone(self.scheduler._attempt_grant(p1_second, deadlines[p1_second.request_id]))
        self.scheduler._release(p1_second, 0)

    def _reader_process(self, pid):
        with patch.object(resource_module, "_windows_read_owner", return_value=("local", pid, pid + 100)):
            return ResourceScheduler(self.db)

    def test_rebuild_waits_for_live_reader_then_reclaims_only_dead_reads(self):
        prior = self._reader_process(11)
        current = self._reader_process(12)
        reader = self.request("reader", kind="knowledge", op="read")
        prior.acquire(reader)
        prior._admit(self.request("waiting", kind="knowledge", op="read"))
        self.assertTrue(prior.cancel(reader.request_id))
        writer = self.request("build", kind="knowledge", op="write")
        with patch.object(resource_module, "_owner_exited", return_value=False) as exited:
            deadline = current._admit(writer)
            self.assertIsNone(current._attempt_grant(writer, deadline))
            exited.return_value = True
            self.assertEqual(current._attempt_grant(writer, deadline), 0)
        current._release(writer, 0)
        with closing(current._connect()) as cx:
            for table in ("resource_requests", "resource_read_owners"):
                self.assertEqual(cx.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0)

    def test_first_read_after_interruption_cannot_stall_an_earlier_rebuild(self):
        prior = self._reader_process(11)
        current = self._reader_process(12)
        build = self.request("build", kind="knowledge", op="write", principal="knowledge-service")
        rebuild = self.request("next", kind="knowledge", op="write", principal="knowledge-service")
        lost = self.request("lost", kind="knowledge", op="read", principal="stdio")
        retry = self.request("retry", kind="knowledge", op="read", principal="stdio")
        # A reader is killed while queued behind a build. Its first retry must
        # neither overtake nor block the writer that queued before the retry.
        clock = [time.time()]
        with patch.object(resource_module.time, "time", side_effect=lambda: clock[0]), \
                patch.object(resource_module, "_owner_exited", return_value=False) as exited:
            active = current.acquire(build)
            prior._admit(lost)
            clock[0] += .1
            writer_deadline = current._admit(rebuild)
            exited.return_value = True
            clock[0] += .1
            retry_deadline = current._admit(retry)
            active.release()
            self.assertIsNone(current._attempt_grant(retry, retry_deadline))
            self.assertEqual(current._attempt_grant(rebuild, writer_deadline), 1)
            current._release(rebuild, 0)
            self.assertEqual(current._attempt_grant(retry, retry_deadline), 0)
            current._release(retry, 0)

    def test_same_tick_uses_queue_order_before_request_ids(self):
        # A restarted client can register in the same clock tick as a
        # pending rebuild. A UUID is an identity, not an arrival order.
        with patch.object(resource_module.time, "time", return_value=time.time()):
            cases = (("read", "retry"), ("read", "builder"), ("write", "other"))
            for i, (op, principal) in enumerate(cases):
                with self.subTest(operation=op, principal=principal):
                    scope = op + "-" + principal
                    writer = self.request("first", kind="knowledge", rid=scope, op="write",
                                          principal="builder", request_id="f" * 31 + str(i))
                    later = self.request("second", kind="knowledge", rid=scope, op=op,
                                         principal=principal, request_id="0" * 31 + str(i))
                    deadline = self.scheduler._admit(writer)
                    later_deadline = self.scheduler._admit(later)
                    self.assertIsNone(self.scheduler._attempt_grant(later, later_deadline))
                    self.assertEqual(self.scheduler._attempt_grant(writer, deadline), 1)
                    self.scheduler._release(writer, 0)
                    self.assertEqual(self.scheduler._attempt_grant(later, later_deadline), 0)
                    self.scheduler._release(later, 0)

    def test_handoff_rechecks_deadline_after_metrics_and_heartbeat_start(self):
        scheduler = self._reader_process(11)
        for stage in ("metrics", "heartbeat"):
            with self.subTest(stage=stage):
                request = self.request(stage, kind="knowledge", op="read", timeout=1)
                clock = [time.time()]
                metric = scheduler._metric
                start = threading.Thread.start

                def record(req, **kwargs):
                    metric(req, **kwargs)
                    if stage == "metrics" and "wait" in kwargs:
                        clock[0] += 1

                def launch(thread):
                    start(thread)
                    if stage == "heartbeat":
                        clock[0] += 1

                with patch.object(resource_module.time, "time", side_effect=lambda: clock[0]), \
                        patch.object(scheduler, "_metric", side_effect=record), \
                        patch.object(threading.Thread, "start", launch):
                    with self.assertRaises(ResourceTimeout):
                        with scheduler.hold(request):
                            self.fail("dispatched at the deadline")
                self._assert_no_read_lease(scheduler)

    def test_failed_heartbeat_start_releases_acquired_read_and_preserves_error(self):
        scheduler = self._reader_process(11)
        request = self.request("search", kind="knowledge", op="read")
        failure = RuntimeError("heartbeat unavailable")
        with patch.object(threading.Thread, "start", side_effect=failure):
            with self.assertRaises(RuntimeError) as raised:
                with scheduler.acquire(request):
                    self.fail("dispatched without heartbeat")
        self.assertIs(raised.exception, failure)
        self._assert_no_read_lease(scheduler)
        with scheduler.hold(self.request("rebuild", kind="knowledge", op="write")):
            pass

    def _assert_no_read_lease(self, scheduler):
        with closing(scheduler._connect()) as cx:
            self.assertEqual(cx.execute("SELECT COUNT(*) FROM resource_requests").fetchone()[0], 0)
            self.assertEqual(cx.execute("SELECT COUNT(*) FROM resource_read_owners").fetchone()[0], 0)

    def test_admission_uses_fresh_expiry_and_original_deadline_after_lock_wait(self):
        start = time.time()
        self.scheduler._admit(self.request("old", timeout=.5), now=start)
        req = self.request("new", timeout=2, queue_limit=1)
        with patch.object(resource_module.time, "time", return_value=start + 1):
            self.assertEqual(self.scheduler._admit(req, now=start), start + 2)
            with self.assertRaises(ResourceTimeout):
                self.scheduler._admit(self.request("late", timeout=.5, queue_limit=1), now=start)
        self.scheduler._cancel_waiter(req)
        with closing(self.scheduler._connect()) as cx:
            self.assertIsNone(cx.execute("SELECT 1 FROM resource_requests").fetchone())

    def test_grant_update_or_commit_must_not_dispatch_after_deadline(self):
        scheduler = self._reader_process(12)
        connect = scheduler._connect
        for trigger in ("update", "commit"):
            with self.subTest(trigger=trigger):
                clock = [time.time()]
                granting = False

                def statement(sql):
                    nonlocal granting
                    if sql.startswith("UPDATE resource_requests SET state='active'"):
                        granting = True
                    if granting and (trigger == "update" or sql == "COMMIT"):
                        clock[0] += 2
                        granting = False

                def delayed_grant():
                    cx = connect()
                    cx.set_trace_callback(statement)
                    return cx

                req = self.request(trigger, kind="knowledge", op="read", timeout=1)
                with (
                    patch.object(scheduler, "_connect", side_effect=delayed_grant),
                    patch.object(resource_module.time, "time", side_effect=lambda: clock[0]),
                    self.assertRaises(ResourceTimeout),
                    scheduler.hold(req),
                ):
                    self.fail("expired grant reached application code")
                with closing(connect()) as cx:
                    for table in ("resource_requests", "resource_read_owners"):
                        self.assertIsNone(cx.execute("SELECT 1 FROM " + table).fetchone())
                    if trigger == "update":
                        self.assertIsNone(cx.execute("SELECT 1 FROM resource_principals").fetchone())

    def test_grant_wait_cannot_activate_after_deadline(self):
        clock = [time.time()]
        connect = self.scheduler._connect
        begins = []

        def statement(sql):
            if sql == "BEGIN IMMEDIATE":
                begins.append(sql)
                if len(begins) == 2:
                    clock[0] += 2

        def delayed_grant():
            cx = connect()
            cx.set_trace_callback(statement)
            return cx

        req = self.request("late-grant", kind="knowledge", op="read", timeout=1)
        with (
            patch.object(self.scheduler, "_connect", side_effect=delayed_grant),
            patch.object(resource_module.time, "time", side_effect=lambda: clock[0]),
        ):
            with self.assertRaises(ResourceTimeout):
                self.scheduler.acquire(req)
        with closing(connect()) as cx:
            self.assertIsNone(cx.execute("SELECT 1 FROM resource_requests").fetchone())
            self.assertIsNone(cx.execute("SELECT 1 FROM resource_principals").fetchone())

    def test_reader_setup_counts_against_deadline_and_releases_its_queue_entry(self):
        clock = [time.time()]
        connect = self.scheduler._connect

        def delayed_connect():
            clock[0] += 2
            return connect()

        # Exercise local read accounting on every platform without sleeps.
        with patch.object(resource_module, "_windows_read_owner", return_value=("db", os.getpid(), 1)):
            self.scheduler._init_db()
        req = self.request("slow-open", kind="knowledge", op="read", timeout=1)
        with (
            patch.object(self.scheduler, "_connect", side_effect=delayed_connect),
            patch.object(resource_module.time, "time", side_effect=lambda: clock[0]),
        ):
            with self.assertRaises(ResourceTimeout):
                self.scheduler.acquire(req)
        with closing(connect()) as cx:
            self.assertIsNone(cx.execute("SELECT 1 FROM resource_requests").fetchone())
            self.assertIsNone(cx.execute("SELECT 1 FROM resource_read_owners").fetchone())

    def test_different_resources_run_at_the_same_time(self):
        both = threading.Barrier(2)
        done = []
        def work(rid):
            with self.scheduler.hold(self.request(rid, rid=rid)):
                both.wait(2)
                done.append(rid)
        threads = [threading.Thread(target=work, args=(rid,)) for rid in ("a", "b")]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        self.assertEqual(set(done), {"a", "b"})

    def test_mcp_knowledge_fallback_uses_static_pool(self):
        requests = requests_for_tool("mlog_kb", {"query": "world"},
                                     task_id="kb-1", principal="alice",
                                     root=ROOT)
        self.assertEqual(len(requests), 1)
        self.assertEqual((requests[0].resource_type, requests[0].operation),
                         ("static_pool", "read"))

    def test_artifact_paths_coordinate_readers_with_writers(self):
        common = {"task_id": "file-test", "principal": "alice", "root": ROOT}
        reader = requests_for_tool("mlog_extract", {"path": "out/shared.mlog"}, **common)
        writer = requests_for_tool("mindcode_compile", {"source": "end", "out": "out/shared.mlog"}, **common)
        read_target = next(r for r in reader if r.resource_type == "artifact")
        write_target = next(r for r in writer if r.resource_type == "artifact")
        self.assertEqual(read_target.resource_id, write_target.resource_id)
        self.assertEqual((read_target.operation, write_target.operation), ("read", "write"))

    def test_multiresource_readers_do_not_deadlock_each_other(self):
        completed = []
        errors = []
        def work(index):
            requests = requests_for_tool("mlog_check", {"path": "out/shared.mlog"},
                task_id="bundle-%d" % index, principal="alice", root=ROOT)
            try:
                with self.scheduler.hold_many(requests):
                    time.sleep(.02)
                    completed.append(index)
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(4)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(len(completed), 8)

    def test_kb_build_waits_for_search_reader_on_the_same_database(self):
        import kb
        db = Path(self.tmp.name) / "kb.sqlite3"
        reader = ResourceRequest("kb-reader", "alice", "knowledge",
                                 str(db.resolve()), operation="read", capacity=4)
        entered = threading.Event()
        calls = []
        def build_unlocked(quiet=False, output=None):
            entered.set()
            calls.append((quiet, output))
            return {"ok": True}
        with patch.object(resource_module, "SCHEDULER", self.scheduler), \
                patch.object(kb, "DB_PATH", db), \
                patch.object(kb, "_build_unlocked", side_effect=build_unlocked):
            with self.scheduler.hold(reader):
                thread = threading.Thread(target=kb.build, kwargs={"quiet": True})
                thread.start()
                self.assertFalse(entered.wait(.15))
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertTrue(entered.is_set())
        self.assertEqual(calls, [(True, None)])

    def test_shared_reads_then_exclusive_writer(self):
        entered = threading.Barrier(3)
        release = threading.Event()
        writer_entered = threading.Event()
        def reader(n):
            req = self.request("r%d" % n, op="read", capacity=2)
            with self.scheduler.hold(req):
                entered.wait(2)
                release.wait(2)
        readers = [threading.Thread(target=reader, args=(n,)) for n in range(2)]
        for thread in readers: thread.start()
        entered.wait(2)
        def writer():
            with self.scheduler.hold(self.request("writer", op="write", capacity=2, timeout=2)):
                writer_entered.set()
        wt = threading.Thread(target=writer); wt.start()
        time.sleep(.1)
        self.assertFalse(writer_entered.is_set())
        release.set()
        for thread in readers: thread.join(2)
        wt.join(2)
        self.assertTrue(writer_entered.is_set())

    def test_queue_full_and_timeout_are_distinct(self):
        active = self.scheduler.acquire(self.request("active"))
        active.__enter__()
        try:
            with self.assertRaises(ResourceCapacityError):
                self.scheduler.acquire(self.request("no-queue", queue_limit=0, timeout=1))
            with self.assertRaises(ResourceTimeout):
                self.scheduler.acquire(self.request("timeout", queue_limit=2, timeout=.08))
        finally:
            active.release()

    def test_waiting_request_can_be_cancelled(self):
        active = self.scheduler.acquire(self.request("active")); active.__enter__()
        token = threading.Event()
        req = self.request("cancel-me", timeout=3, cancellation_token=token)
        errors = []
        def wait():
            try: self.scheduler.acquire(req)
            except Exception as exc: errors.append(exc)
        thread = threading.Thread(target=wait); thread.start()
        time.sleep(.1); token.set(); thread.join(2)
        active.release()
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], ResourceCancelled)

    def test_cancel_notification_targets_only_matching_principal(self):
        token = threading.Event()
        req = self.request("rpc-77", principal="alice", cancellation_token=token)
        lease = self.scheduler.acquire(req)
        lease.__enter__()
        try:
            self.assertEqual(self.scheduler.cancel_task("rpc-77", "bob"), 0)
            self.assertEqual(self.scheduler.cancel_task("rpc-77", "alice"), 1)
            deadline = time.monotonic() + 2
            while not token.is_set() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(token.is_set())
        finally:
            lease.release()

    def test_exception_releases_active_lease(self):
        with self.assertRaisesRegex(RuntimeError, "boom"):
            with self.scheduler.hold(self.request("throws")):
                raise RuntimeError("boom")
        with self.scheduler.hold(self.request("after")):
            pass

    def test_two_processes_share_capacity_one(self):
        ctx = mp.get_context("spawn")
        gate = ctx.Barrier(2)
        events = ctx.Queue()
        workers = [ctx.Process(target=_process_holder, args=(str(self.db), gate, events)) for _ in range(2)]
        for process in workers: process.start()
        for process in workers: process.join(8)
        self.assertTrue(all(p.exitcode == 0 for p in workers))
        rows = [events.get(timeout=1) for _ in range(4)]
        starts = sorted(t for k, t in rows if k == "start")
        ends = sorted(t for k, t in rows if k == "end")
        self.assertEqual(len(starts), 2); self.assertEqual(len(ends), 2)
        self.assertGreaterEqual(starts[1], ends[0])

    @unittest.skipUnless(os.name == "nt", "Windows process lifetime check")
    def test_terminated_reader_frees_queue_and_capacity_but_live_reader_does_not(self):
        if self.scheduler._read_owner is None:
            self.skipTest("requires a local fixed volume with a process identity")
        ctx = mp.get_context("spawn")
        ready, stop = ctx.Event(), ctx.Event()
        child = ctx.Process(target=_interrupted_reads, args=(str(self.db), ready, stop))
        child.start()

        def following(kind):
            return self.request("next", kind=kind, rid="test", op="read", queue_limit=1, timeout=2)

        try:
            self.assertTrue(ready.wait(10))
            for kind in ("knowledge", "static_pool"):
                with self.assertRaises(ResourceCapacityError):
                    self.scheduler.acquire(following(kind))
        finally:
            stop.set()
            child.join(10)
        self.assertEqual(child.exitcode, 0)
        for kind in ("knowledge", "static_pool"):
            with self.scheduler.hold(following(kind)):
                pass
        with closing(self.scheduler._connect()) as cx:
            for table in ("resource_requests", "resource_read_owners"):
                self.assertEqual(cx.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0)

    @unittest.skipUnless(os.name == "nt", "Windows process lifetime check")
    def test_pid_reuse_and_uncertain_liveness(self):
        import _winapi
        with patch.object(_winapi, "OpenProcess", return_value=901), \
                patch.object(_winapi, "CloseHandle"), \
                patch.object(_winapi, "WaitForSingleObject", return_value=_winapi.WAIT_TIMEOUT), \
                patch.object(resource_module, "_creation_time", side_effect=[10, 11, None]):
            self.assertFalse(resource_module._owner_exited(8, 10))
            self.assertTrue(resource_module._owner_exited(8, 10))
            self.assertFalse(resource_module._owner_exited(8, 10))
        with patch.object(_winapi, "OpenProcess", side_effect=PermissionError()):
            self.assertFalse(resource_module._owner_exited(8, 10))

    def test_dead_reader_reaping_is_local_and_only_for_supported_reads(self):
        def scheduler(owner):
            with patch.object(resource_module, "_windows_read_owner", return_value=owner):
                return ResourceScheduler(self.db)

        prior = scheduler(("same", 11, 101))
        foreign = scheduler(("foreign", 12, 102))
        current = scheduler(("same", 13, 103))
        kept = []
        for index, (kind, op) in enumerate((("knowledge", "write"), ("static_pool", "exclusive"),
                                            ("world", "read"), ("artifact", "read"))):
            req = self.request("original", kind=kind, rid=str(index), op=op)
            prior._admit(req)
            kept.append(req.request_id)
        remote = self.request("remote", kind="knowledge", op="read")
        foreign._admit(remote)
        kept.append(remote.request_id)
        local = self.request("local", kind="knowledge", op="read")
        prior._admit(local)
        self.assertTrue(prior.cancel(local.request_id))
        with patch.object(resource_module, "_owner_exited", return_value=True) as exited:
            for kind, rid in (("knowledge", "0"), ("static_pool", "1"),
                              ("world", "2"), ("artifact", "3"), ("knowledge", "one")):
                following = self.request("new", kind=kind, rid=rid, op="read")
                current._admit(following)
                current._cancel_waiter(following)
            exited.assert_called_once_with(11, 101)
        with closing(current._connect()) as cx:
            self.assertCountEqual([r[0] for r in cx.execute("SELECT request_id FROM resource_requests")], kept)
            self.assertEqual(cx.execute("SELECT request_id FROM resource_read_owners").fetchall(),
                             [(remote.request_id,)])

    def test_legacy_rows_and_positional_inserts_survive_upgrade(self):
        db = Path(self.tmp.name) / "legacy.sqlite3"
        with patch.object(resource_module, "_windows_read_owner", return_value=None):
            legacy = ResourceScheduler(db)
        legacy._admit(self.request("before", kind="knowledge", op="read"))
        with patch.object(resource_module, "_windows_read_owner", return_value=("local", 13, 103)):
            current = ResourceScheduler(db)
        legacy._admit(self.request("after", kind="knowledge", op="read"))
        with patch.object(resource_module, "_owner_exited", return_value=True) as exited:
            with self.assertRaises(ResourceCapacityError):
                current.acquire(self.request("new", kind="knowledge", op="read", queue_limit=2))
            exited.assert_not_called()
        with closing(current._connect()) as cx:
            self.assertEqual(len(cx.execute("PRAGMA table_info(resource_requests)").fetchall()), 11)

    def test_crashed_process_lease_expires(self):
        ctx = mp.get_context("spawn")
        process = ctx.Process(target=_crash_holder, args=(str(self.db),))
        process.start(); process.join(5)
        self.assertEqual(process.exitcode, 0)
        start = time.monotonic()
        req = self.request("after-crash", kind="world", rid="one", timeout=2, lease_seconds=1)
        with self.scheduler.hold(req):
            self.assertGreaterEqual(time.monotonic() - start, .3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
