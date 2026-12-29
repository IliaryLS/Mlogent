"""Focused C1 contract checks for opt-in MCP knowledge Search → Read."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
_TMP = tempfile.TemporaryDirectory(prefix="mlog-mcp-kb-access-")
os.environ.setdefault("MLOG_RESOURCE_DB", str(Path(_TMP.name) / "scheduler.sqlite3"))
_users_file = Path(_TMP.name) / "users.json"
_users_file.write_text(json.dumps({"static_profile": "reader"}), encoding="utf-8")
os.environ["MLOG_USERS_FILE"] = str(_users_file)
sys.path.insert(0, str(TOOLS))

import kb
import kb_grep
import mlog_mcp
import mlog_mcp_http_profiles
import repo_index
from mlogent.mcp import queries


class McpKnowledgeAccess(unittest.TestCase):
    def test_non_cjk_queries_skip_the_expansion_table(self):
        import cjken

        with patch.dict(os.environ, {"MLOG_NO_EXPAND": ""}), \
                patch.object(cjken, "table", return_value={"处理器": ["processor"]}) as table:
            for query in ("Mindustry logic processor", "LExecutor.java:10", "logic → control"):
                self.assertEqual(cjken.expand(query), (query, []))
            table.assert_not_called()
            self.assertEqual(cjken.expand("logic 处理器"),
                             ("logic 处理器 processor", [("处理器", ["processor"])]))
            table.assert_called_once_with()

    def test_pooled_document_checks_keep_order_and_recheck_missing_files(self):
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as directory, ThreadPoolExecutor(max_workers=2) as pool:
            root = Path(directory)
            names = ["z.md", "missing.md", "a.md", "z.md"]
            (root / "z.md").write_bytes(b"z")
            (root / "a.md").write_bytes(b"a")
            with (
                patch.object(kb, "ROOT", root),
                patch.object(kb, "KNOWLEDGE_DIR", root / "knowledge"),
                patch.object(kb, "DOC_FILES", names),
                patch.object(kb, "DOC_GLOBS", []),
            ):
                def paths():
                    return [p.name for p, _ in kb._corpus(pool=pool, resolve_aliases=False)]

                self.assertEqual(paths(), ["z.md", "a.md", "z.md"])
                (root / "missing.md").write_bytes(b"found")
                self.assertEqual(paths(), names)
                self.assertEqual(kb._corpus(pool=pool), kb._corpus())

    def test_nested_knowledge_read_observes_caller_cancellation(self):
        from contextlib import closing
        import threading
        import mlog_resource_scheduler as resources

        with tempfile.TemporaryDirectory() as tmp:
            scheduler = resources.ResourceScheduler(Path(tmp) / "scheduler.db")
            grant = scheduler._attempt_grant
            for stage in ("queued", "owned", "ranking"):
                token = threading.Event()
                reader = stage == "owned"
                outer = resources.ResourceRequest(
                    "caller", "reader", "knowledge" if reader else "static_pool",
                    str(kb.DB_PATH.resolve()) if reader else "host",
                    "read", cancellation_token=token)

                def attempt(request, *args, **kwargs):
                    if stage == "queued":
                        token.set()
                    return grant(request, *args, **kwargs)

                def rank(*args, **kwargs):
                    if stage == "ranking":
                        token.set()
                    return []

                with (
                    self.subTest(stage=stage),
                    patch.object(resources, "SCHEDULER", scheduler),
                    scheduler.hold_many([outer]),
                    patch.object(scheduler, "_attempt_grant", side_effect=attempt),
                    patch.object(kb, "_search_unlocked", side_effect=rank) as called,
                ):
                    if reader:
                        token.set()
                    with self.assertRaises(resources.ResourceCancelled):
                        kb.search("processor", mode="sparse")
                    self.assertEqual(called.call_count, int(stage == "ranking"))
                with closing(scheduler._connect()) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM resource_requests").fetchone()[0], 0)

    def test_compact_search_rechecks_cancellation_after_git(self):
        import threading
        import mlog_resource_scheduler as resources

        token = threading.Event()
        outer = resources.ResourceRequest("caller", "reader", "static_pool", "host", "read",
                                           cancellation_token=token)

        class Pending:
            def result(self):
                token.set()
                return "a" * 40, False

        snapshot = {"index": {"state": "available"}, "_pending_git": Pending()}
        with (
            tempfile.TemporaryDirectory() as tmp,
            resources.ResourceScheduler(Path(tmp) / "scheduler.db").hold_many([outer]),
            patch.object(queries, "_structured_lookup", return_value=None),
            patch.object(queries, "_knowledge_snapshot", return_value=snapshot),
            patch.object(queries, "_knowledge_legacy", return_value={"mode": "sparse", "hits": []}),
            patch.object(queries, "_issue_reference") as issue,
        ):
            with self.assertRaises(resources.ResourceCancelled):
                queries._compact_search({"query": "processor"})
            issue.assert_not_called()

    def test_compact_search_rechecks_the_actual_index_before_ranking(self):
        from contextlib import closing
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "index.json").write_bytes(b"{}")
            db, other = root / "active.db", root / "new.db"
            manifest = queries._manifest_sha256([])
            original_open = kb._open

            def build(path, revision, corpus):
                with closing(sqlite3.connect(path)) as conn:
                    if corpus is not None:
                        conn.execute("CREATE TABLE index_meta(key TEXT PRIMARY KEY, value TEXT)")
                        conn.executemany("INSERT INTO index_meta VALUES (?, ?)",
                                         [("source_revision", revision), ("corpus_manifest_sha256", corpus)])
                        conn.commit()

            def publish():
                # Initial metadata has been read. This is the connection
                # opened for ranking, after any wait for the knowledge lease.
                other.replace(db)
                return original_open()

            for corpus in (manifest, "stale", None):
                with (
                    self.subTest(corpus=corpus),
                    patch.object(kb, "ROOT", root),
                    patch.object(kb, "KNOWLEDGE_DIR", root),
                    patch.object(kb, "DB_PATH", db),
                    patch.object(kb, "_corpus", return_value=[]),
                    patch.object(kb, "_open", side_effect=publish) as opened,
                    patch.object(kb, "_scope_clause", side_effect=AssertionError("ranked a new index")) as scope,
                    patch.object(queries, "_git_identity", return_value=("a" * 40, False)),
                    patch.object(queries, "_structured_lookup", return_value=None),
                    patch.object(queries, "_issue_reference") as issue,
                ):
                    db.unlink(missing_ok=True)
                    build(db, "a" * 40, manifest)
                    build(other, "b" * 40, corpus)
                    result = queries._compact_search({"query": "processor", "_index_guard": None})
                    opened.assert_called_once()
                    scope.assert_not_called()
                    issue.assert_not_called()
                    self.assertEqual(result["status"], "stale_index" if corpus is not None else "index_error")
                    self.assertEqual(result["snapshot"]["source_revision"], "a" * 40)
                    if corpus is not None:
                        self.assertEqual(result["snapshot"]["index"]["source_revision"], "b" * 40)
                    self.assertEqual(result["hits"], [])

    def test_index_guard_and_ranking_share_one_transaction(self):
        import sqlite3

        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE index_meta (key TEXT, value TEXT)")
        connection.execute("INSERT INTO index_meta VALUES ('source_revision', 'original')")
        connection.commit()
        phases = []

        def check(meta):
            self.assertEqual(meta, {"source_revision": "original"})
            self.assertTrue(connection.in_transaction)
            phases.append("identity")

        def rank(*args):
            self.assertTrue(connection.in_transaction)
            phases.append("ranking")
            raise RuntimeError("stop before materializing hits")

        with patch.object(kb, "_open", return_value=connection), patch.object(kb, "_scope_clause", rank):
            with self.assertRaisesRegex(RuntimeError, "stop before materializing hits"):
                kb._search_unlocked("processor", mode="sparse", _index_guard=check)
        self.assertEqual(phases, ["identity", "ranking"])
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")

    def test_compact_search_joins_source_check_before_reply_and_on_error(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading

        caller = threading.current_thread()
        for failure in (None, "lookup", "git"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                (root / "index.json").write_bytes(b"{}")
                checking = threading.Event()
                looked_up = threading.Event()
                finished = threading.Event()

                def identify(path):
                    self.assertIsNot(threading.current_thread(), caller)
                    self.assertEqual(path, root)
                    checking.set()
                    try:
                        self.assertTrue(looked_up.wait(2))
                        if failure == "git":
                            raise RuntimeError("git failed")
                        return "a" * 40, True
                    finally:
                        finished.set()

                def lookup(args, *, structured_fact, checked_snapshot):
                    self.assertIs(threading.current_thread(), caller)
                    self.assertTrue(checking.wait(2))
                    looked_up.set()
                    self.assertEqual(args["query"], "processor")
                    self.assertIsNone(structured_fact)
                    self.assertEqual(checked_snapshot["index"]["state"], "missing")
                    self.assertEqual(checked_snapshot["corpus_sha256"], queries._manifest_sha256([]))
                    if failure == "lookup":
                        raise RuntimeError("lookup failed")
                    return {"mode": "sparse", "hits": []}

                with (
                    patch.object(kb, "ROOT", root),
                    patch.object(kb, "KNOWLEDGE_DIR", root),
                    patch.object(kb, "DB_PATH", root / "missing.db"),
                    patch.object(kb, "_corpus", return_value=[]),
                    patch.object(queries, "_snapshot_io", side_effect=lambda: ThreadPoolExecutor(max_workers=1)),
                    patch.object(queries, "_structured_lookup", return_value=None),
                    patch.object(queries, "_git_identity", side_effect=identify),
                    patch.object(queries, "_knowledge_legacy", side_effect=lookup),
                    patch.object(queries, "_issue_reference") as issue,
                ):
                    if failure:
                        with self.assertRaisesRegex(RuntimeError, failure + " failed"):
                            queries._compact_search({"query": "processor"})
                    else:
                        reply = queries._compact_search({"query": "processor"})
                        self.assertEqual(reply["snapshot"]["source_revision"], "a" * 40)
                        self.assertTrue(reply["snapshot"]["source_worktree_dirty"])
                        self.assertNotIn("_pending_git", json.dumps(reply))
                    self.assertTrue(finished.is_set())
                    issue.assert_not_called()

    def test_compact_source_overlap_preserves_index_gate_and_provenance(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import closing
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "index.json").write_bytes(b"{}")
            db = root / "index.sqlite3"
            connect = sqlite3.connect

            def track(*args, **kwargs):
                connection = connect(*args, **kwargs)
                opened.append(connection)
                return connection

            with (
                patch.object(kb, "ROOT", root),
                patch.object(kb, "KNOWLEDGE_DIR", root),
                patch.object(kb, "DB_PATH", db),
                patch.object(kb, "_corpus", return_value=[]),
                patch.object(queries, "_snapshot_io", side_effect=lambda: ThreadPoolExecutor(max_workers=1)),
                patch.object(queries, "_git_identity", return_value=("b" * 40, True)) as identity,
                patch.object(queries, "_structured_lookup", return_value=None),
                patch.object(queries, "_knowledge_legacy") as lookup,
            ):
                for code in ("index_error", "stale_index"):
                    with closing(sqlite3.connect(db)) as cx:
                        if code == "stale_index":
                            cx.execute("CREATE TABLE index_meta (key TEXT, value TEXT)")
                    opened = []
                    try:
                        with patch.object(queries.sqlite3, "connect", side_effect=track):
                            result = queries._compact_search({"query": "processor"})
                        self.assertEqual(len(opened), 1)
                        # A connection context by itself only ends a transaction.
                        # Retain a strong reference to rule out incidental GC.
                        with self.assertRaises(sqlite3.ProgrammingError):
                            opened[0].execute("SELECT 1")
                    finally:
                        for connection in opened:
                            connection.close()
                    self.assertEqual(result["status"], code)
                    self.assertEqual(result["snapshot"]["source_revision"], "b" * 40)
                    self.assertTrue(result["snapshot"]["source_worktree_dirty"])
                    self.assertNotIn("_pending_git", json.dumps(result))
                    lookup.assert_not_called()
                self.assertEqual(identity.call_count, 2)

    def test_git_identity_observes_edits_during_parallel_hashing(self):
        from concurrent.futures import ThreadPoolExecutor
        import hashlib

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            knowledge = root / "knowledge"
            knowledge.mkdir()
            paths = [knowledge / f"article-{i}.md" for i in range(12)]
            for path in paths:
                path.write_bytes(b"original")
            articles = [{"path": path.relative_to(root).as_posix()} for path in paths]
            (knowledge / "index.json").write_text(
                json.dumps({"domains": [{"articles": articles}]}), encoding="utf-8")
            target = paths[-1]
            read_bytes = Path.read_bytes

            def read(path):
                if path == target and read_bytes(path) == b"original":
                    path.write_bytes(b"edited")
                return read_bytes(path)

            def status(checkout):
                self.assertEqual(checkout, root)
                return "a" * 40, read_bytes(target) == b"edited"

            # One worker makes early status sampling deterministic. Any job
            # submitted before article discovery finishes before the edit.
            with (
                patch.object(kb, "ROOT", root),
                patch.object(kb, "KNOWLEDGE_DIR", knowledge),
                patch.object(kb, "DB_PATH", root / "absent.sqlite3"),
                patch.object(queries, "_snapshot_io", side_effect=lambda: ThreadPoolExecutor(max_workers=1)),
                patch.object(queries, "_may_have_git", return_value=True),
                patch.object(queries, "_checkout_status", side_effect=status) as checkout,
                patch.object(Path, "read_bytes", read),
                patch.dict(queries._EVIDENCE_REFS, clear=True),
            ):
                snapshot = queries._knowledge_snapshot()
                allowed = snapshot.pop("_allowed_paths")
                ref = queries._issue_reference(
                    path=articles[-1]["path"], scope="knowledge", snapshot=snapshot,
                    content_sha256=hashlib.sha256(b"edited").hexdigest(), start=1, end=1,
                    allowed_paths=allowed)
                result = queries._read_reference({"action": "read", "evidence_ref": ref})
                self.assertEqual(result.get("text"), "edited", result)
                self.assertTrue(snapshot["source_worktree_dirty"])
                self.assertEqual(checkout.call_count, 2)

    def test_git_discovery_keeps_parent_worktrees_and_explicit_overrides(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            package = root / "export"
            package.mkdir()
            with patch.dict(os.environ, {"GIT_DIR": str(root / "custom")}):
                self.assertTrue(queries._may_have_git(package))
            with patch.dict(os.environ, {}, clear=True):
                marker = root / ".git"
                marker.write_text("gitdir: worktree", encoding="utf-8")
                self.assertTrue(queries._may_have_git(package))
                marker.unlink()
                marker.mkdir()
                self.assertTrue(queries._may_have_git(package))
                with patch.object(Path, "lstat", side_effect=PermissionError):
                    self.assertTrue(queries._may_have_git(package))

    def test_source_queue_bounds_read_ahead_and_cancels_unconsumed_work(self):
        from unittest.mock import Mock

        jobs = []

        def submit(fn, item):
            job = Mock()
            job.result.return_value = fn(item)
            jobs.append(job)
            return job

        pool = Mock()
        pool.submit.side_effect = submit
        results = queries._ordered_source_map(pool, lambda x: x * 2, range(1000))
        self.assertEqual(next(results), 0)
        self.assertGreater(len(jobs), 1)
        self.assertLessEqual(len(jobs), 32)
        queued = len(jobs)
        self.assertEqual(next(results), 2)
        self.assertEqual(len(jobs), queued + 1)
        results.close()
        for job in jobs[:2]:
            job.cancel.assert_not_called()
        for job in jobs[2:]:
            job.cancel.assert_called_once_with()

    def test_source_queue_checks_parents_again_in_the_next_snapshot(self):
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            folder = root / "nested"
            folder.mkdir()
            docs = [folder / f"{i}.md" for i in range(71)]
            for doc in docs:
                doc.write_bytes(b"verified")
            sources = [(doc, None) for doc in docs]
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = list(queries._source_hashes(sources, (root,), pool))
                self.assertEqual([path for _, path, _ in first], docs)
                is_link = Path.is_symlink
                with (
                    patch.object(Path, "is_symlink", lambda path: path == folder or is_link(path)),
                    patch.object(Path, "read_bytes", side_effect=AssertionError("followed redirected parent")),
                ):
                    self.assertEqual(list(queries._source_hashes(sources, (root,), pool)), [])

    def test_source_queue_rechecks_each_parent_at_read_time(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event, get_ident

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            folder = root / "nested"
            folder.mkdir()
            first, second = folder / "a.md", folder / "b.md"
            for path in (first, second):
                path.write_bytes(b"expected")
            original_check = Path.is_symlink
            for workers in (1, 2):
                with self.subTest(workers=workers):
                    ready, redirected = Event(), Event()
                    readers = {}

                    def check(path):
                        if path == second:
                            # B has resolved its path. Redirect its parent only
                            # after A has checked the same directory.
                            self.assertTrue(ready.wait(5))
                            readers["b"] = get_ident()
                            redirected.set()
                        return (path == folder and redirected.is_set()) or original_check(path)

                    def read(path):
                        self.assertEqual(path, first, "followed the replaced parent")
                        readers["a"] = get_ident()
                        ready.set()
                        if workers > 1:
                            self.assertTrue(redirected.wait(5))
                        return b"expected"

                    with (
                        patch.object(Path, "is_symlink", check),
                        patch.object(Path, "read_bytes", read),
                        ThreadPoolExecutor(max_workers=workers) as pool,
                    ):
                        rows = list(queries._source_hashes([(first, None), (second, None)], (root,), pool))
                    self.assertEqual([row[1] for row in rows], [first])
                    self.assertEqual(len(set(readers.values())), workers)

    def test_source_queue_closes_both_stages_on_failure_or_consumer_exit(self):
        from unittest.mock import Mock

        # Run work only when demanded, leaving both queues observably pending.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            sources = [(root / f"{i}.md", None) for i in range(100)]
            for path, _ in sources:
                path.touch()

            for fail in (True, False):
                with self.subTest(fail=fail):
                    jobs = {"resolve": [], "hash": []}

                    def submit(fn, item):
                        job = Mock()
                        job.result.side_effect = lambda: fn(item)
                        jobs["resolve" if fn is queries._resolve_source else "hash"].append(job)
                        return job

                    def check_pending():
                        for stage, group in jobs.items():
                            pending = [job for job in group if not job.result.called]
                            self.assertTrue(pending, stage)
                            for job in pending:
                                job.cancel.assert_called_once_with()

                    pool = Mock()
                    pool.submit.side_effect = submit
                    rows = queries._source_hashes(sources, (root,), pool)
                    if fail:
                        with patch.object(Path, "read_bytes", side_effect=PermissionError("unreadable")):
                            try:
                                next(rows)
                            except PermissionError:
                                # Keep the traceback alive. Cleanup must be synchronous.
                                check_pending()
                            else:
                                self.fail("source read failure was swallowed")
                    else:
                        self.assertEqual(next(rows)[1], sources[0][0])
                        rows.close()
                        check_pending()

    def test_source_queue_keeps_front_future_tracked_while_waiting(self):
        from concurrent.futures import Future
        from unittest.mock import Mock

        # Simulate an interruption on the waiting thread before a worker
        # starts. Cover both a full window and a short final window.
        for count in (1, 64):
            with self.subTest(count=count):
                jobs = []

                def submit(fn, item):
                    future = Future()
                    jobs.append(future)
                    return future

                pool = Mock()
                pool.submit.side_effect = submit
                results = queries._ordered_source_map(pool, str, range(count))
                with patch.object(Future, "result", side_effect=InterruptedError("wait interrupted")):
                    with self.assertRaises(InterruptedError):
                        next(results)
                self.assertEqual(len(jobs), min(32, count))
                self.assertTrue(all(job.cancelled() for job in jobs))

    def test_queued_read_rejects_redirection_after_reservation(self):
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / "verified.md"
            source.write_bytes(b"reserved")
            with (
                patch.object(queries, "_resolve_source", side_effect=[source, root.parent / "untrusted"]),
                patch.object(Path, "read_bytes", side_effect=AssertionError("read after redirection")),
                ThreadPoolExecutor(max_workers=1) as pool,
            ):
                self.assertEqual(list(queries._source_hashes([(source, None)], (root,), pool)), [])

    def test_threaded_manifest_preserves_alias_order_and_live_digests(self):
        from concurrent.futures import ThreadPoolExecutor
        import hashlib

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            other = root / "hidden.md"
            fake = root / "first-alias.md"
            other.write_bytes(b"not a source")
            paths = [root / f"article-{i}.md" for i in range(35)]
            for idx, path in enumerate(paths):
                path.write_bytes(str(idx).encode())
            sources = [(fake, None)] + [(path, None) for path in paths]
            # A rejected first alias must reserve the canonical name across
            # batches. The later document spelling must never be read.
            sources.extend([(other, None), (paths[0], None), (paths[1], "official.json")])
            resolve = queries._resolve_source
            original_read = Path.read_bytes
            is_link = Path.is_symlink

            def read(path):
                self.assertNotIn(path, (other, fake))
                return original_read(path)

            with (
                patch.object(kb, "ROOT", root),
                patch.object(queries, "_resolve_source", lambda path: other if path == fake else resolve(path)),
                patch.object(Path, "is_symlink", lambda p: p == fake or is_link(p)),
                patch.object(Path, "read_bytes", read),
                ThreadPoolExecutor(max_workers=3) as pool,
            ):
                sequential = list(queries._source_hashes(sources, (root,), None))
                parallel = list(queries._source_hashes(sources, (root,), pool))
                self.assertEqual(sequential, parallel)
                self.assertEqual([x[0] for x in parallel], [p.name for p in paths] + ["official.json"])
                self.assertEqual(parallel[-1][2], hashlib.sha256(b"1").hexdigest())
                stamp = paths[1].stat()
                paths[1].write_bytes(b"x")
                os.utime(paths[1], ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                again = list(queries._source_hashes(sources, (root,), pool))
                self.assertEqual(again[-1][2], hashlib.sha256(b"x").hexdigest())
                self.assertEqual(again[1][2], again[-1][2])

    def test_parallel_manifest_rejects_escape_and_propagates_read_failure(self):
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            root = base / "knowledge"
            root.mkdir()
            inside, outside = root / "file.md", base / "outside.md"
            inside.write_bytes(b"ok")
            outside.write_bytes(b"private")
            with ThreadPoolExecutor(max_workers=2) as pool:
                sources = [(outside, None), (root / "missing", None), (outside, "untrusted")]
                self.assertEqual(list(queries._source_hashes(sources, (root,), pool)), [])
                with patch.object(Path, "read_bytes", side_effect=PermissionError):
                    with self.assertRaises(PermissionError):
                        list(queries._source_hashes([(inside, None)], (root,), pool))

    def test_sparse_materializes_only_ranked_rows_and_observes_replacement(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "kb.sqlite3"
            materialized = []

            def open_index():
                conn = sqlite3.connect(target)
                conn.create_function("payload", 2,
                                     lambda cid, value: materialized.append(cid) or value)
                return conn

            def rank(conn, query, candidates, allowed_ids):
                self.assertEqual(allowed_ids, {1, 2})
                return [(2, 1.0)]

            for value in ("first", "next"):
                replacement = target.with_name("stage.sqlite3")
                conn = sqlite3.connect(replacement)
                try:
                    conn.execute("CREATE TABLE docs (id INTEGER PRIMARY KEY, path TEXT, text TEXT)")
                    conn.executemany("INSERT INTO docs VALUES (?, ?, ?)", [
                        (1, "knowledge/ignored.md", "not selected"),
                        (2, "knowledge/current.md", value), (3, "tools/other", "not visible")])
                    conn.execute("CREATE VIEW chunks AS SELECT id, path, 1 AS start, 1 AS end, "
                                 "'doc' AS kind, '' AS heading, payload(id, text) AS text FROM docs")
                    conn.commit()
                finally:
                    conn.close()
                os.replace(replacement, target)
                with patch.object(kb, "_open", side_effect=open_index), \
                        patch.object(kb, "_sparse", side_effect=rank):
                    result = kb._search_unlocked("logic", mode="sparse", k=1)
                self.assertEqual([row["text"] for row in result], [value])
                self.assertEqual(materialized, [2])
                materialized.clear()

    def test_failed_ranking_releases_index_before_traceback_goes_away(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "kb.sqlite3"
            conn = sqlite3.connect(target)
            conn.execute("CREATE TABLE chunks (id INTEGER PRIMARY KEY, path TEXT, kind TEXT)")
            conn.execute("INSERT INTO chunks VALUES (1, 'knowledge/doc.md', 'doc')")
            conn.commit()
            with patch.object(kb, "_open", return_value=conn), \
                    patch.object(kb, "_sparse", side_effect=RuntimeError("interrupted rank")):
                with self.assertRaisesRegex(RuntimeError, "interrupted rank"):
                    kb._search_unlocked("logic", mode="sparse", k=1)
            with self.assertRaises(sqlite3.ProgrammingError):
                conn.execute("SELECT 1")
            os.replace(target, target.with_name("old.sqlite3"))

    def test_git_checks_head_and_local_changes_on_each_read(self):
        import subprocess

        root = Path(_TMP.name)
        head = b"a" * 40
        clean = b"# branch.oid " + head + b"\0# branch.head draft\0# branch.ab +? -?\0"
        for tail, dirty in ((b"", False), (b"? untracked\n# header\0", True),
                            (b"1 .M tracked\0", True), (b"2 R. renamed\0# previous name\0", True)):
            with patch.object(queries.subprocess, "run",
                              return_value=subprocess.CompletedProcess([], 0, clean + tail)) as git:
                self.assertEqual(queries._checkout_status(root), (head.decode(), dirty))
                git.assert_called_once()
                self.assertIn("-z", git.call_args.args[0])
                self.assertIn("--porcelain=v2", git.call_args.args[0])
                self.assertEqual(git.call_args.kwargs.get("env", {}).get("GIT_OPTIONAL_LOCKS"), "0")
        with patch.object(queries.subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 129, b""),
                subprocess.CompletedProcess([], 0, "b" * 40 + "\n"),
                subprocess.CompletedProcess([], 0, b"?? local\n")]) as git:
            self.assertEqual(queries._checkout_status(root), ("b" * 40, True))
            self.assertEqual([call.kwargs["env"]["GIT_OPTIONAL_LOCKS"] for call in git.call_args_list],
                             ["0", "0", "0"])

    def test_git_snapshot_does_not_refresh_or_lock_the_index(self):
        import shutil
        import subprocess

        if not shutil.which("git"):
            self.skipTest("requires Git")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="1")
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env, clear=True):
            root = Path(tmp)

            def git(*args):
                return subprocess.run(["git", "-C", tmp, *args], check=True, capture_output=True).stdout

            git("init", "--template=")
            tracked = root / "tracked"
            tracked.write_bytes(b"first\n")
            git("add", "tracked")
            git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "test")
            head = git("rev-parse", "HEAD").decode("ascii").strip()
            # Drop stat data so an ordinary status would rewrite the index.
            git("read-tree", "--empty")
            git("read-tree", "HEAD")
            index = root / ".git" / "index"
            lock = index.with_suffix(".lock")
            before = index.read_bytes()
            self.assertEqual(queries._checkout_status(root), (head, False))
            self.assertEqual(index.read_bytes(), before)
            self.assertFalse(lock.exists())
            lock.write_bytes(b"another writer")
            (root / "untracked").touch()
            self.assertEqual(queries._checkout_status(root), (head, True))
            (root / "untracked").unlink()
            tracked.write_bytes(b"second\n")
            self.assertEqual(queries._checkout_status(root), (head, True))
            self.assertEqual(lock.read_bytes(), b"another writer")
            self.assertEqual(index.read_bytes(), before)
            self.assertEqual(os.environ["GIT_OPTIONAL_LOCKS"], "1")

    def test_stdio_discovery_matches_imported_implementation(self):
        import subprocess

        message = {"jsonrpc": "2.0", "method": "tools/list", "id": 1}
        observed = []
        mlog_mcp.handle(message, emit=observed.append)
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(TOOLS / "mlog_mcp.py")],
                                cwd=ROOT, input=(json.dumps(message) + "\n").encode(),
                                capture_output=True, check=True, timeout=10)
        self.assertNotIn(b"Exception in thread", result.stderr)
        self.assertNotIn(b"Traceback (most recent call last)", result.stderr)
        self.assertEqual(json.loads(result.stdout), json.loads(json.dumps(observed[-1])))

    def test_discovery_uses_shared_simulation_limits_without_loading_tool_runtimes(self):
        import subprocess

        program = """
import sys
sys.path.insert(0, "tools")
import mlog_mcp as server
messages = []
server.handle({"jsonrpc": "2.0", "method": "tools/list", "id": 1}, emit=messages.append)
assert messages[-1]["result"]["tools"]
loaded = {"mlogcheck", "mlogir", "mlogval", "mlogsim", "msch", "mlogent.mcp.blueprints",
          "mlogent.mcp.simulation", "urllib.request"}.intersection(sys.modules)
assert not loaded, loaded
import mlogsim
schema = next(t for t in server.TOOLS if t["name"] == "mlog_sim")["inputSchema"]
power = schema["properties"]["power_profile"]
assert power["maxItems"] == mlogsim.POWER_PROFILE_MAX_POINTS
limit = power["items"]["properties"]["power_per_second"]["maximum"]
assert limit == mlogsim.POWER_PROFILE_MAX_PER_SECOND
"""
        subprocess.run([sys.executable, "-I", "-B", "-c", program], cwd=ROOT, check=True)

    def test_snapshot_resolves_each_source_once_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            article = root / "single.md"
            article.write_bytes(b"current")
            (root / "index.json").write_text('{"domains":[]}', encoding="utf-8")
            resolve = Path.resolve
            checks = []

            def count(path, *args, **kwargs):
                if path == article:
                    checks.append(kwargs.get("strict"))
                return resolve(path, *args, **kwargs)

            with (
                patch.object(kb, "ROOT", root), patch.object(kb, "KNOWLEDGE_DIR", root),
                patch.object(kb, "DB_PATH", root / "absent"),
                patch.object(kb, "DOC_FILES", ["single.md"]), patch.object(kb, "DOC_GLOBS", []),
                patch.object(queries, "_git_identity", return_value=("unknown", True)),
                patch.object(Path, "resolve", count),
            ):
                first = queries._knowledge_snapshot()
                self.assertEqual(checks, [True])
                with patch.object(kb, "DOC_FILES", ["single.md", "single.md"]):
                    self.assertEqual(len(kb._corpus()), 1)
                    self.assertEqual(queries._knowledge_snapshot(), first)
                self.assertEqual(first["_allowed_paths"], {"single.md": article})

    def test_snapshot_rejected_alias_cannot_be_replaced_by_a_later_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            article = root / "single.md"
            article.write_bytes(b"current")
            link = root / "alias.md"
            try:
                link.symlink_to(article)
            except OSError as exc:
                self.skipTest(f"symlink creation is unavailable on this runner: {exc}")
            seen = set()
            self.assertIsNone(queries._safe_source_under(link, (root,), set(), seen))
            self.assertIsNone(queries._safe_source_under(article, (root,), set(), seen))
            self.assertEqual(queries._safe_source_under(article, (root,), set(), set()), article)

    def test_cached_parent_cannot_hide_a_redirect_inside_the_same_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            parent = root / "source"
            parent.mkdir()
            article = parent / "article.md"
            article.write_bytes(b"original")
            verified = set()
            self.assertEqual(queries._safe_source_under(article, (root,), verified), article)
            self.assertIn(str(parent), verified)
            target = root / "other"
            parent.rename(target)
            try:
                parent.symlink_to(target, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f"symlink creation is unavailable on this runner: {exc}")
            self.assertTrue(article.resolve().is_relative_to(root))
            self.assertIsNone(queries._safe_source_under(article, (root,), verified))

    def test_index_metadata_shortcut_requires_every_returned_source_field(self):
        fields = {"title": "test", "document_id": "doc", "status": "active",
                  "domain": "logic", "confidence": "S", "game_version": ["v160.7"],
                  "src": ["Logic.java"]}

        def metadata(data):
            return kb._result_metadata((1, "knowledge/test.md", 1, 1, "doc", "", "", b"",
                                        json.dumps(data), "hash"))

        with patch.object(kb, "_corpus_metadata", return_value={"knowledge/test.md": fields}) as source:
            complete = metadata(fields)
            source.assert_not_called()
            self.assertEqual(complete["content_hash"], "hash")
            self.assertEqual(complete["source"], fields["src"])
            for missing in fields:
                with self.subTest(missing=missing):
                    partial = {k: v for k, v in fields.items() if k != missing}
                    self.assertEqual(metadata(partial), complete)
            self.assertEqual(source.call_count, len(fields))

    def test_official_term_filter_preserves_literal_aliases_and_name_priority(self):
        import official_terms
        short = {"kind": "block", "id": "short", "zh_CN": "处理", "en": "Short",
                 "aliases": [], "turret": False}
        long = {**short, "id": "long", "zh_CN": "处理器", "en": "Long", "aliases": ["a+b"]}
        with patch.object(official_terms, "catalog", return_value=[short, long]):
            for query in ("查找处理器", "alias a+b", "LONG"):
                self.assertEqual([r["id"] for r in official_terms.lookup(query)], ["long"])
            self.assertEqual(official_terms.lookup("aaab"), [])

    def test_compact_search_looks_up_each_fact_or_miss_once_per_request(self):
        # A miss can be reused for this search, never across calls or from input.
        request = {"query": "  logic processor  ", "response_mode": "compact",
                   "structured_fact": {"mode": "structured", "status": "forged"}}
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(kb, "DB_PATH", Path(__file__)), \
                patch.object(kb, "MODELS", Path(directory)), \
                patch.object(kb, "search", return_value=[]) as search, \
                patch.object(queries, "_knowledge_snapshot", side_effect=lambda *, search_pool=None: {
                    "index": {"state": "available"}}), \
                patch.object(queries, "_structured_lookup", return_value=None) as lookup:
            for attempt in (1, 2):
                self.assertEqual(queries.knowledge(request)["status"], "no_hits")
                self.assertEqual(lookup.call_count, attempt)
                lookup.assert_called_with("logic processor", None)
            self.assertEqual(search.call_count, 2)
            self.assertEqual(queries.knowledge({**request, "response_mode": "full"})["count"], 0)
            self.assertEqual(lookup.call_count, 3)
        with patch.object(queries, "_structured_lookup", wraps=queries._structured_lookup) as lookup:
            self.assertEqual(self._compact_search(query="duo range")["mode"], "structured")
            lookup.assert_called_once_with("duo range", None)

    def test_non_fact_skips_entities_but_named_block_still_checks_table(self):
        import structured_query
        with patch.object(structured_query._core, "_entities",
                          side_effect=AssertionError("unexpected entity scan")):
            self.assertIsNone(structured_query.lookup("Mindustry logic processor"))
            missing = structured_query.lookup("block named missing-test-block-1234")
            self.assertEqual((missing["status"], missing["field"]), ("not_found", "id"))

    def test_read_rejects_manifest_replacement_during_live_hashes(self):
        # A dirty checkout and a release without Git cannot signal another edit.
        for count in (1, 12):
            for remove in ("article", "record"):
                with self.subTest(count=count, remove=remove), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory).resolve()
                    knowledge = root / "knowledge"
                    knowledge.mkdir()
                    articles = [{"path": f"knowledge/{i:02}.md"} for i in range(count)]
                    for article in articles:
                        (root / article["path"]).write_bytes(b"current")
                    record = "knowledge/data.json"
                    (root / record).write_bytes(b'[{"id":"test","label":"current"}]')
                    index = knowledge / "index.json"
                    initial = {"domains": [{"articles": articles}], "data": [{"path": record}]}
                    index.write_text(json.dumps(initial), encoding="utf-8")
                    changed = json.loads(json.dumps(initial))
                    if remove == "article":
                        target = changed["domains"][0]["articles"].pop()["path"]
                        selector = {"start": 1, "end": 1}
                    else:
                        target = changed["data"].pop()["path"]
                        selector = {"selector": "id=test"}
                    with (
                        patch.object(kb, "ROOT", root), patch.object(kb, "KNOWLEDGE_DIR", knowledge),
                        patch.object(kb, "DB_PATH", root / "absent"),
                        patch.object(kb, "DOC_FILES", []), patch.object(kb, "DOC_GLOBS", []),
                        patch.object(queries, "_git_identity", return_value=("unknown", True)),
                    ):
                        snapshot = queries._knowledge_snapshot()
                        paths = snapshot.pop("_allowed_paths")
                        ref = queries._issue_reference(
                            path=target, scope="knowledge", snapshot=snapshot, allowed_paths=paths,
                            content_sha256=hashlib.sha256(paths[target].read_bytes()).hexdigest(), **selector)
                        self.assertIsNotNone(ref)
                        args = {"action": "read", "evidence_ref": ref}
                        self.assertEqual(queries._read_reference(args)["status"], "ok")
                        original = Path.read_bytes
                        edits = []

                        def replace(path):
                            if path == root / articles[0]["path"] and not edits:
                                index.write_text(json.dumps(changed), encoding="utf-8")
                                edits.append(path)
                            return original(path)

                        with patch.object(Path, "read_bytes", replace):
                            reply = queries._read_reference(args)
                        self.assertEqual(len(edits), 1)
                        self.assertTrue(paths[target].is_file())
                        self.assertEqual(reply["status"], "error", reply)
                        self.assertEqual(reply["error"]["code"], "stale_evidence")
                        self.assertEqual(queries._read_reference(args)["error"]["code"], "stale_evidence")

    def test_reference_publication_follows_the_entire_reply(self):
        import threading
        import mlog_resource_scheduler as resources

        for edge in ("change", "cancel", "fit_cancel", "budget", "success"):
            with self.subTest(edge=edge), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                index = root / "index.json"
                index.write_bytes(b"{}")
                article = root / "example.md"
                article.write_bytes(b"one\ntwo")
                digest = hashlib.sha256(article.read_bytes()).hexdigest()
                snapshot = {"index": {"state": "available"},
                            "_source_index": (index, hashlib.sha256(index.read_bytes()).hexdigest()),
                            "_allowed_paths": {article.name: article}}
                hits = [{"path": article.name, "start": i, "end": i, "content_hash": digest,
                         "text": "body", "title": "x" * 1200} for i in (1, 2)]
                token = threading.Event()
                outer = resources.ResourceRequest("caller", "reader", "static_pool", "host", "read",
                                                  cancellation_token=token)
                read = Path.read_bytes
                fit = queries._fit_budget
                visible_during = []

                def observe(path):
                    raw = read(path)
                    if path == article:
                        visible_during.append(list(queries._EVIDENCE_REFS))
                        if len(visible_during) == 2:
                            if edge == "change":
                                index.write_bytes(b'{"domains":[]}')
                            elif edge == "cancel":
                                token.set()
                    return raw

                def fit_reply(*args, **kwargs):
                    reply = fit(*args, **kwargs)
                    if edge == "fit_cancel":
                        token.set()
                    return reply

                with (
                    resources.ResourceScheduler(root / "scheduler.db").hold_many([outer]),
                    patch.object(kb, "ROOT", root), patch.object(kb, "KNOWLEDGE_DIR", root),
                    patch.dict(queries._EVIDENCE_REFS, clear=True),
                    patch.object(queries, "_structured_lookup", return_value=None),
                    patch.object(queries, "_knowledge_snapshot", return_value=snapshot),
                    patch.object(queries, "_knowledge_legacy", return_value={"mode": "sparse", "hits": hits}),
                    patch.object(queries, "_fit_budget", side_effect=fit_reply),
                    patch.object(Path, "read_bytes", observe),
                ):
                    args = {"query": "example", "k": 2, "budget_bytes": 1024 if edge == "budget" else 8192}
                    if edge in ("cancel", "fit_cancel"):
                        with self.assertRaises(resources.ResourceCancelled):
                            queries._compact_search(args)
                    else:
                        result = queries._compact_search(args)
                        if edge == "change":
                            self.assertEqual(result["status"], "stale_index")
                            self.assertEqual(result["hits"], [])
                        elif edge == "budget":
                            self.assertFalse(result.get("hits"))
                        else:
                            self.assertEqual(result["status"], "ok")
                            self.assertEqual(len(result["hits"]), 2)
                            self.assertEqual(list(queries._EVIDENCE_REFS),
                                             [hit["evidence_ref"] for hit in result["hits"]])
                    if edge != "success":
                        self.assertFalse(queries._EVIDENCE_REFS)
                    self.assertEqual(visible_during, [[], []])

    def test_structured_citation_cannot_switch_to_an_updated_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            path = root / "turrets.json"
            fact = {"mode": "structured", "status": "found", "source": "turrets.json#id=duo",
                    "entity": "duo", "field": "range", "value": 160, "game_version": "160.8"}
            before = {"id": "duo", "range": 160, "ver": "160.8"}
            for replacement in ([dict(before, range=161)], [dict(before, ver="161")], [before, before]):
                with (
                    self.subTest(rows=replacement),
                    patch.object(kb, "ROOT", root), patch.object(kb, "KNOWLEDGE_DIR", root),
                    patch.dict(queries._EVIDENCE_REFS, clear=True),
                    patch.object(queries, "_structured_lookup", return_value=fact),
                    patch.object(queries, "_knowledge_snapshot", return_value={
                        "index": {"state": "missing"}, "_allowed_paths": {path.name: path}}),
                ):
                    path.write_text(json.dumps(replacement), encoding="utf-8")
                    result = queries._compact_search({"query": "duo range"})
                    self.assertEqual(result["status"], "stale_index")
                    self.assertNotIn("structured", result)
                    self.assertFalse(queries._EVIDENCE_REFS)

    def test_automatic_hybrid_never_retries_a_scheduler_rejection(self):
        import mlog_resource_scheduler as resources

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "models--bge-small-zh").mkdir()
            for reason in (resources.ResourceTimeout, resources.ResourceCapacityError, resources.ResourceCancelled):
                with (
                    self.subTest(reason=reason),
                    patch.dict(os.environ, {}),
                    patch.object(queries, "_structured_lookup", return_value=None),
                    patch.object(kb, "DB_PATH", Path(__file__)),
                    patch.object(kb, "MODELS", root),
                    patch.object(kb, "LIBS", root),
                    patch.object(kb, "search", side_effect=reason("scheduler rejected")) as search,
                ):
                    os.environ.pop("KB_MODE", None)
                    with self.assertRaises(reason):
                        queries._knowledge_legacy({"query": "processor"})
                    search.assert_called_once()
                    self.assertEqual(search.call_args.kwargs["mode"], "hybrid")

    def test_compact_search_rechecks_manifest_before_publication(self):
        for when in ("rank", "cite", "removed"):
            with self.subTest(when=when), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                knowledge = root / "knowledge"
                knowledge.mkdir()
                rel = "knowledge/file.md"
                article = root / rel
                article.write_bytes(b"current")
                digest = hashlib.sha256(b"current").hexdigest()
                index = knowledge / "index.json"
                index.write_text(json.dumps({"domains": [{"articles": [{"path": rel}]}]}), encoding="utf-8")
                events = []
                original = Path.read_bytes

                def replace():
                    if when == "removed":
                        index.unlink()
                    else:
                        index.write_bytes(b"{}")
                    events.append(when)

                def rank(*args, **kwargs):
                    if when != "cite":
                        replace()
                    return {"mode": "sparse", "hits": [{"path": rel, "start": 1, "end": 1,
                                                         "content_hash": digest, "text": "current"}]}

                def observe(path):
                    raw = original(path)
                    if path == article and ranking.called and not events:
                        replace()
                    return raw

                with (
                    patch.object(kb, "ROOT", root), patch.object(kb, "KNOWLEDGE_DIR", knowledge),
                    patch.object(kb, "DB_PATH", root / "absent"),
                    patch.object(kb, "DOC_FILES", []), patch.object(kb, "DOC_GLOBS", []),
                    patch.object(queries, "_git_identity", return_value=("unknown", True)),
                    patch.object(queries, "_structured_lookup", return_value=None),
                    patch.object(queries, "_knowledge_legacy", side_effect=rank) as ranking,
                    patch.object(Path, "read_bytes", observe),
                ):
                    refs = set(queries._EVIDENCE_REFS)
                    reply = queries._compact_search({"query": "current", "k": 1})
                    self.assertEqual(events, [when])
                    self.assertEqual(reply["hits"], [])
                    self.assertEqual(set(queries._EVIDENCE_REFS), refs)
                    self.assertNotIn("_source_index", reply["snapshot"])
                    self.assertIn(reply["status"], {"stale_index", "no_evidence_ref"})

    def test_snapshot_rechecks_source_bytes_and_containment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "repo"
            knowledge = root / "knowledge"
            knowledge.mkdir(parents=True)
            article = knowledge / "test.md"
            article.write_bytes(b"one")
            outside = root.parent / "outside.md"
            outside.write_bytes(b"outside")
            (knowledge / "index.json").write_text(
                json.dumps({"data": [{"path": "../outside.md"}]}), encoding="utf-8")
            with patch.object(kb, "ROOT", root), patch.object(kb, "KNOWLEDGE_DIR", knowledge), \
                    patch.object(kb, "DB_PATH", root / "absent"), \
                    patch.object(kb, "_corpus", return_value=[(article, "doc"), (outside, "doc")]), \
                    patch.object(queries, "_git_identity", return_value=("unknown", True)):
                before = queries._knowledge_snapshot()
                stamp = article.stat()
                article.write_bytes(b"two")
                os.utime(article, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                after = queries._knowledge_snapshot()
                self.assertNotEqual(before["corpus_sha256"], after["corpus_sha256"])
                for snapshot in (before, after):
                    self.assertEqual(snapshot["_allowed_paths"], {"knowledge/test.md": article})

    def test_sparse_skips_vector_column_and_keeps_scope_and_filters(self):
        import sqlite3

        def open_index():
            db = sqlite3.connect(":memory:")
            db.execute("CREATE TABLE chunks (id INTEGER, path TEXT, start INTEGER, end INTEGER, "
                       "kind TEXT, heading TEXT, text TEXT, vec BLOB, meta_json TEXT, content_hash TEXT)")
            for number, path, kind in [(1, "knowledge/test.md", "doc"), (2, "README.md", "doc"),
                                       (3, "tools/test.py", "code")]:
                db.execute("INSERT INTO chunks VALUES (?, ?, 1, 2, ?, '', 'logic', ?, ?, 'abc')",
                           (number, path, kind, b"unused", json.dumps({"domain": "logic"})))
            db.set_authorizer(lambda action, table, column, *_:
                              sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_READ and column == "vec"
                              else sqlite3.SQLITE_OK)
            return db

        def sparse(conn, query, candidates, allowed_ids):
            return [(cid, 1.0) for cid in sorted(allowed_ids)]

        metadata = {"knowledge/test.md": {"domain": "other", "status": "active",
                                         "game_version": ["v160.7"]}}
        with patch.object(kb, "_open", side_effect=open_index), \
                patch.object(kb, "_sparse", side_effect=sparse), \
                patch.object(kb, "_corpus_metadata", return_value=metadata), \
                patch.dict(sys.modules, {"numpy": None}):
            def find(**filters):
                return [r["path"] for r in kb._search_unlocked("logic", mode="sparse", **filters)]
            self.assertEqual(find(), ["knowledge/test.md"])
            self.assertCountEqual(find(scope="all"), ["knowledge/test.md", "README.md"])
            self.assertEqual(find(domain="logic", version="160.7", status="active"), ["knowledge/test.md"])
            for filters in [dict(domain="other"), dict(status="archived"), dict(version="v99")]:
                self.assertEqual(find(**filters), [])

    def _compact_search(self, **extra):
        return queries.knowledge({"query": "LogicBlock instructionsPerTick",
                                  "response_mode": "compact", **extra})

    def test_legacy_request_retains_exact_default_response(self):
        request = {"query": "duo range"}
        self.assertEqual(queries.knowledge(request), queries._knowledge_legacy(request))

    @patch.object(kb, "DB_PATH", Path(_TMP.name) / "missing.sqlite3")
    def test_search_then_read_returns_verified_physical_lines(self):
        result = self._compact_search()
        self.assertEqual(result["schema"], "mlog-kb-compact/v1")
        self.assertTrue(result["hits"])
        hit = result["hits"][0]
        self.assertRegex(hit["content_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(hit["line_range"]["unit"], "source_line")
        self.assertRegex(hit["evidence_ref"], r"^ev1_")
        read = queries.knowledge({"action": "read", "evidence_ref": hit["evidence_ref"]})
        self.assertEqual(read["status"], "ok")
        self.assertEqual(read["line_range"]["start"], hit["line_range"]["start"])
        self.assertIn("instructionsPerTick", read["text"])
        self.assertEqual(read["response_bytes"], len(json.dumps(read, ensure_ascii=False).encode("utf-8")))

    @patch.object(kb, "DB_PATH", Path(_TMP.name) / "missing.sqlite3")
    def test_keyword_fallback_sources_are_bound_to_their_own_manifest(self):
        result = queries.knowledge({"query": "stop 语句执行时对 @counter 做了什么？",
                                    "response_mode": "compact"})
        self.assertEqual(result["mode"], "keyword")
        self.assertEqual(result["snapshot"]["retrieval_corpus"]["scope"], "keyword_knowledge")
        self.assertTrue(result["hits"])
        read = queries.knowledge({"action": "read", "evidence_ref": result["hits"][0]["evidence_ref"]})
        self.assertEqual(read["status"], "ok")
        self.assertIn("corpus_sha256", read)

    def test_structured_exact_record_uses_selector_without_invented_lines(self):
        found = queries.knowledge({"query": "duo range", "response_mode": "compact"})
        citation = found["citation"]
        self.assertEqual(citation["selector"], "id=duo")
        self.assertIsNone(citation["line_range"])
        self.assertRegex(citation["content_sha256"], r"^[0-9a-f]{64}$")
        read = queries.knowledge({"action": "read", "evidence_ref": citation["evidence_ref"]})
        self.assertEqual(read["selector"], "id=duo")
        self.assertIsNone(read["line_range"])
        self.assertEqual(read["record"]["range"], 160)
        self.assertEqual(read["response_bytes"], len(json.dumps(read, ensure_ascii=False).encode("utf-8")))

    def test_structured_unknown_does_not_fall_through(self):
        with patch.object(kb_grep, "search", side_effect=AssertionError("must not retrieve")):
            result = queries.knowledge({"query": "duo range", "version": "v999.0",
                                        "response_mode": "compact"})
        self.assertEqual(result["mode"], "structured")
        self.assertEqual(result["status"], "unknown")
        self.assertFalse(result["hits"])

    def test_compact_structured_fact_survives_stale_index(self):
        current = queries._knowledge_snapshot()
        stale = {**current, "index": {**current["index"], "state": "stale"}}
        with patch.object(queries, "_knowledge_snapshot", return_value=stale), \
                patch.object(kb, "search", side_effect=AssertionError("structured lookup must not search SQLite")):
            result = queries.knowledge({"query": "duo range", "response_mode": "compact"})
        self.assertEqual(result["mode"], "structured")
        self.assertEqual(result["status"], "found")
        self.assertEqual(result["structured"]["value"], 160)
        self.assertEqual(result["snapshot"]["index"]["state"], "stale")
        self.assertRegex(result["citation"]["evidence_ref"], r"^ev1_")

    def test_budget_counts_full_result_and_marks_omissions(self):
        result = self._compact_search(k=20, budget_bytes=4096)
        encoded_size = len(json.dumps(result, ensure_ascii=False).encode("utf-8"))
        self.assertLessEqual(encoded_size, 4096)
        self.assertEqual(result["budget"]["response_bytes"], encoded_size)
        self.assertEqual(result["budget"]["token_estimate"]["value"], (encoded_size + 2) // 3)
        self.assertIn("heuristic only", result["budget"]["token_estimate"]["method"])
        self.assertIn("hits_omitted", result["truncation"])
        if result["truncated"]:
            self.assertIsNotNone(result["truncation"]["next_offset"])

    def test_compact_stale_snapshot_requires_research(self):
        hit = self._compact_search()["hits"][0]
        current = queries._knowledge_snapshot()
        changed = {**current, "corpus_sha256": "0" * 64}
        with patch.object(queries, "_knowledge_snapshot", return_value=changed):
            read = queries.knowledge({"action": "read", "evidence_ref": hit["evidence_ref"]})
        self.assertEqual(read["error"]["code"], "stale_evidence")

    def test_no_index_and_sparse_model_degradation_are_explicit(self):
        snapshot = {"scope": "knowledge", "corpus_sha256": "a" * 64,
                    "source_revision": "b" * 40, "source_worktree_dirty": False,
                    "index": {"state": "missing", "corpus_sha256": None,
                              "source_revision": None, "schema_version": None,
                              "chunker_version": None}}
        fallback = {"count": 0, "mode": "keyword", "hits": [], "official_terms": []}
        with patch.object(queries, "_knowledge_snapshot", return_value=snapshot), \
                patch.object(queries, "_knowledge_legacy", return_value=fallback):
            result = queries._compact_search({"query": "missing item", "response_mode": "compact"})
        self.assertEqual(result["status"], "no_hits")
        self.assertTrue(result["degraded"])
        self.assertEqual(result["degradation_reason"], "index_missing")

        snapshot["index"] = {"state": "available", "corpus_sha256": "a" * 64,
                             "source_revision": "b" * 40, "schema_version": "2",
                             "chunker_version": "kb-chunker-v2"}
        sparse = {"count": 0, "mode": "sparse", "hits": [], "official_terms": []}
        with patch.object(queries, "_knowledge_snapshot", return_value=snapshot), \
                patch.object(queries, "_knowledge_legacy", return_value=sparse):
            result = queries._compact_search({"query": "sparse only", "response_mode": "compact"})
        self.assertTrue(result["degraded"])
        self.assertEqual(result["degradation_reason"], "embedding_runtime_unavailable")

    def test_read_rejects_paths_and_invalid_ranges(self):
        unknown = queries.knowledge({"action": "read", "evidence_ref": "../../etc/passwd"})
        self.assertEqual(unknown["error"]["code"], "reference_expired")
        hit = self._compact_search()["hits"][0]
        invalid_range = queries.knowledge({"action": "read", "evidence_ref": hit["evidence_ref"],
                                           "start_line": 0, "end_line": 1})
        self.assertEqual(invalid_range["error"]["code"], "invalid_range")
        extra_path = queries.knowledge({"action": "read", "evidence_ref": hit["evidence_ref"],
                                        "path": "/etc/passwd"})
        self.assertEqual(extra_path["error"]["code"], "invalid_request")

    def test_repo_index_is_explicit_and_read_is_tracked_python_only(self):
        result = queries.knowledge({"query": "def knowledge", "kind": "code",
                                    "response_mode": "compact", "k": 1})
        self.assertEqual(result["mode"], "repo_ast")
        self.assertTrue(result["hits"])
        hit = result["hits"][0]
        self.assertTrue(hit["path"].endswith(".py"))
        read = queries.knowledge({"action": "read", "evidence_ref": hit["evidence_ref"]})
        self.assertEqual(read["status"], "ok")
        self.assertIn("def knowledge", read["text"])

    def test_repo_ast_symlink_results_are_rejected_in_full_and_compact_modes(self):
        with tempfile.TemporaryDirectory(prefix="mlog-kb-repo-") as root_dir, \
                tempfile.TemporaryDirectory(prefix="mlog-kb-external-") as outside_dir:
            root = Path(root_dir)
            secret = Path(outside_dir) / "external_secret.py"
            secret.write_text("EXTERNAL_AST_SECRET = 'never return this'\n", encoding="utf-8")
            link = root / "external.py"
            try:
                link.symlink_to(secret)
            except OSError as exc:
                self.skipTest(f"symlink creation is unavailable on this runner: {exc}")

            self.assertNotIn(link, repo_index._files(root))
            untrusted_hit = {"name": "external_secret", "kind": "module", "path": "external.py",
                             "start": 1, "end": 1, "text": secret.read_text(encoding="utf-8")}
            with patch.object(kb, "ROOT", root), \
                    patch.object(repo_index, "search", return_value=[untrusted_hit]):
                for response_mode in ("full", "compact"):
                    result = queries.knowledge({"query": "external_secret", "kind": "code",
                                                "response_mode": response_mode})
                    self.assertNotIn("EXTERNAL_AST_SECRET", json.dumps(result))
                    self.assertEqual(result["status"], "no_hits")

    def test_repo_ast_cache_invalidates_same_size_same_timestamp_edits(self):
        with tempfile.TemporaryDirectory(prefix="mlog-kb-cache-") as directory:
            root = Path(directory)
            source = root / "cache_fixture.py"
            source.write_text("def alpha_name():\n    return 1\n", encoding="utf-8")
            self.assertTrue(repo_index.search("alpha_name", root=root))
            before = source.stat()

            source.write_text("def bravo_name():\n    return 1\n", encoding="utf-8")
            os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
            after = source.stat()
            self.assertEqual(after.st_size, before.st_size)
            self.assertEqual(after.st_mtime_ns, before.st_mtime_ns)
            self.assertFalse(repo_index.search("alpha_name", root=root))
            self.assertTrue(repo_index.search("bravo_name", root=root))

    def test_reader_cannot_search_or_read_repository_code(self):
        _, listed = mlog_mcp_http_profiles.dispatch(
            {"jsonrpc": "2.0", "id": 31, "method": "tools/list"},
            profile="reader", principal="reader-code-test")
        kb_tool = next(tool for tool in listed["result"]["tools"] if tool["name"] == "mlog_kb")
        self.assertEqual(kb_tool["inputSchema"]["properties"]["kind"]["enum"],
                         ["knowledge", "all"])

        runner_search = {"jsonrpc": "2.0", "id": 32, "method": "tools/call",
                         "params": {"name": "mlog_kb", "arguments": {
                             "query": "def knowledge", "kind": "code",
                             "response_mode": "compact", "k": 1}}}
        _, runner_reply = mlog_mcp_http_profiles.dispatch(
            runner_search, profile="runner", principal="runner-code-test")
        runner_data = json.loads(runner_reply["result"]["content"][0]["text"])
        self.assertTrue(runner_data["hits"])
        code_ref = runner_data["hits"][0]["evidence_ref"]

        runner_read = {"jsonrpc": "2.0", "id": 35, "method": "tools/call",
                       "params": {"name": "mlog_kb", "arguments": {
                           "action": "read", "evidence_ref": code_ref}}}
        _, runner_read_reply = mlog_mcp_http_profiles.dispatch(
            runner_read, profile="runner", principal="runner-code-test")
        runner_read_data = json.loads(runner_read_reply["result"]["content"][0]["text"])
        self.assertEqual(runner_read_data["status"], "ok")
        self.assertIn("def knowledge", runner_read_data["text"])

        for response_mode in ("full", "compact"):
            search = {"jsonrpc": "2.0", "id": 33, "method": "tools/call",
                      "params": {"name": "mlog_kb", "arguments": {
                          "query": "def knowledge", "kind": "code",
                          "response_mode": response_mode}}}
            _, denied = mlog_mcp_http_profiles.dispatch(
                search, profile="reader", principal="reader-code-test")
            self.assertEqual(denied["error"]["code"], -32602)
            self.assertNotIn("def knowledge", json.dumps(denied))

        read = {"jsonrpc": "2.0", "id": 34, "method": "tools/call",
                "params": {"name": "mlog_kb", "arguments": {
                    "action": "read", "evidence_ref": code_ref}}}
        _, denied_read = mlog_mcp_http_profiles.dispatch(
            read, profile="reader", principal="reader-code-test")
        self.assertEqual(denied_read["error"]["code"], -32602)
        self.assertIn("not authorized", denied_read["error"]["message"])

    def test_stdio_and_reader_http_keep_the_same_search_read_contract(self):
        def call_handle(request):
            collected = []
            mlog_mcp.handle(request, emit=collected.append)
            return collected[0]["result"]["content"][0]["text"]

        search_request = {"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                          "params": {"name": "mlog_kb", "arguments": {
                              "query": "LogicBlock instructionsPerTick", "response_mode": "compact"}}}
        search_text = call_handle(search_request)
        search_result = json.loads(search_text)
        read_request = {"jsonrpc": "2.0", "id": 11, "method": "tools/call",
                        "params": {"name": "mlog_kb", "arguments": {
                            "action": "read", "evidence_ref": search_result["hits"][0]["evidence_ref"]}}}
        self.assertEqual(json.loads(call_handle(read_request))["status"], "ok")

        status, reply = mlog_mcp_http_profiles.dispatch(
            search_request, profile="reader", principal="test-reader")
        self.assertEqual(status, 200)
        http_result = json.loads(reply["result"]["content"][0]["text"])
        status, reply = mlog_mcp_http_profiles.dispatch({**read_request, "id": 12, "params": {
            "name": "mlog_kb", "arguments": {"action": "read",
                "evidence_ref": http_result["hits"][0]["evidence_ref"]}}},
            profile="reader", principal="test-reader")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(reply["result"]["content"][0]["text"])["status"], "ok")

    def test_symlink_cannot_enter_trusted_corpus(self):
        with tempfile.TemporaryDirectory(prefix="mlog-kb-link-") as directory:
            link = Path(directory) / "outside.md"
            try:
                # A real existing target makes the check deterministic on
                # Windows too, where /etc/passwd is not a valid file path.
                link.symlink_to(kb.ROOT / "README.md")
            except OSError as exc:
                self.skipTest(f"symlink creation is unavailable on this runner: {exc}")
            with patch.object(kb, "_corpus", return_value=[(link, "doc")]):
                with self.assertRaisesRegex(ValueError, "invalid_path"):
                    queries._trusted_path("outside.md", scope="knowledge")


if __name__ == "__main__":
    unittest.main(verbosity=2)
