#!/usr/bin/env python3
"""Phase 2.2-B1 Task State SQLite CAS and legacy snapshot tests."""
from __future__ import annotations

import hashlib
import importlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack, closing

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))


class TaskStateDBTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = tempfile.TemporaryDirectory(prefix="mlog-taskstate-db-suite-")
        cls.old_scheduler_db = os.environ.get("MLOG_RESOURCE_DB")
        os.environ["MLOG_RESOURCE_DB"] = str(Path(cls.shared.name) / "scheduler.sqlite3")
        import taskstate as ts
        cls.ts = ts

    @classmethod
    def tearDownClass(cls):
        if cls.old_scheduler_db is None:
            os.environ.pop("MLOG_RESOURCE_DB", None)
        else:
            os.environ["MLOG_RESOURCE_DB"] = cls.old_scheduler_db
        cls.shared.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mlog-taskstate-db-case-")
        self.root = Path(self.temp.name)
        self.old_env = {key: os.environ.get(key) for key in
                        ("MLOG_WORKFLOW_DB", "MLOG_TASK_DIR", "MLOG_TASK_BACKEND")}
        self.db_path = self.root / "workflow.sqlite3"
        self.legacy = self.root / "legacy-tasks"
        os.environ["MLOG_WORKFLOW_DB"] = str(self.db_path)
        os.environ["MLOG_TASK_DIR"] = str(self.legacy)
        os.environ["MLOG_TASK_BACKEND"] = "sqlite"
        if "workflow_db" in sys.modules:
            importlib.reload(sys.modules["workflow_db"])

    def tearDown(self):
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.temp.cleanup()

    def test_revision_cas_has_one_winner_across_independent_processes(self):
        task = self.ts.begin(task_id="T001", source="print 1\n")
        self.assertEqual(task["revision"], 1)
        self.assertEqual(task["source_sha256"], hashlib.sha256(b"print 1\n").hexdigest())
        barrier = self.root / "barrier"
        barrier.mkdir()
        ready_a, ready_b, go = (barrier / name for name in ("a.ready", "b.ready", "go"))
        worker = r'''
import os, sys, time
sys.path.insert(0, os.path.join(os.environ["REPO_ROOT"], "tools"))
import taskstate as ts
import workflow_db
task = ts.load("T001")
ready = os.environ["READY_FILE"]
# A visible marker must contain both lines, even if the worker is preempted.
with open(ready + ".tmp", "x", encoding="utf-8") as f:
    f.write(str(task["revision"]) + "\n" + str(workflow_db.database_path()))
os.replace(ready + ".tmp", ready)
while not os.path.exists(os.environ["GO_FILE"]):
    time.sleep(0.005)
try:
    ts.record(task, stage=os.environ["TASK_STAGE"], ok=True, source="print 1\n")
    print("SUCCESS", task["revision"])
except ts.TaskConflict as exc:
    print("CONFLICT", exc.expected, exc.actual)
'''
        env_a = dict(os.environ, REPO_ROOT=str(ROOT), READY_FILE=str(ready_a),
                     GO_FILE=str(go), TASK_STAGE="static")
        env_b = dict(os.environ, REPO_ROOT=str(ROOT), READY_FILE=str(ready_b),
                     GO_FILE=str(go), TASK_STAGE="compilation")
        with ExitStack() as workers:
            procs = []
            for env in (env_a, env_b):
                proc = workers.enter_context(subprocess.Popen(
                    [sys.executable, "-X", "utf8", "-c", worker],
                    cwd=str(ROOT), env=env, text=True,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE))
                # On a failed assertion a child may still be waiting for go.
                # Stop it before Popen.__exit__ closes the pipes and waits.
                workers.callback(proc.kill)
                procs.append(proc)
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not (ready_a.is_file() and ready_b.is_file()):
                if any(proc.poll() is not None for proc in procs):
                    break
                time.sleep(0.01)
            self.assertTrue(ready_a.is_file() and ready_b.is_file(),
                            "workers did not reach the revision barrier")
            a = ready_a.read_text(encoding="utf-8").splitlines()
            b = ready_b.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(a), 2, a)
            self.assertEqual(len(b), 2, b)
            self.assertEqual(a[0], "1")
            self.assertEqual(b[0], "1")
            self.assertEqual(Path(a[1]), Path(b[1]))
            go.touch()
            outputs = []
            for proc in procs:
                stdout, stderr = proc.communicate(timeout=20)
                self.assertEqual(proc.returncode, 0, stderr or stdout)
                outputs.append(stdout.strip())
        self.assertEqual(sum(out.startswith("SUCCESS") for out in outputs), 1, outputs)
        self.assertEqual(sum(out.startswith("CONFLICT") for out in outputs), 1, outputs)

        current = self.ts.load("T001")
        self.assertEqual(current["revision"], 2)
        self.assertEqual(len(current["history"]), 1)
        with closing(sqlite3.connect(self.db_path)) as cx:
            self.assertEqual(cx.execute("SELECT count(*) FROM task_events WHERE task_id='T001'").fetchone()[0], 2)
            events = cx.execute("SELECT revision,event_type FROM task_events "
                                "WHERE task_id='T001' ORDER BY revision").fetchall()
        self.assertEqual(events, [(1, "begin"), (2, "record")])
        with closing(sqlite3.connect(self.db_path)) as cx:
            with self.assertRaises(sqlite3.IntegrityError):
                cx.execute("UPDATE task_events SET event_type='rewritten' WHERE task_id='T001'")
            with self.assertRaises(sqlite3.IntegrityError):
                cx.execute("DELETE FROM task_events WHERE task_id='T001'")

    def test_failed_event_insert_rolls_back_task_revision_and_payload(self):
        task = self.ts.begin(task_id="T002", source="print 2\n")
        before = self.ts.load("T002")
        with closing(sqlite3.connect(self.db_path)) as cx:
            cx.execute("CREATE TRIGGER reject_task_record BEFORE INSERT ON task_events "
                       "WHEN NEW.event_type='record' BEGIN SELECT RAISE(ABORT,'event rejected'); END")
            cx.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.ts.record(task, stage="static", ok=True, source="print 2\n")
        after = self.ts.load("T002")
        self.assertEqual(after["revision"], before["revision"])
        self.assertEqual(after["history"], before["history"])
        with closing(sqlite3.connect(self.db_path)) as cx:
            self.assertEqual(cx.execute("SELECT count(*) FROM task_events WHERE task_id='T002'").fetchone()[0], 1)

    def test_resume_protocol_and_clear_preserve_event_history(self):
        task = self.ts.begin(task_id="T003", source="print 3\n")
        self.ts.record(task, stage="static", ok=True, source="print 3\n")
        reopened = self.ts.begin(task_id="T003", hypothesis="continue from saved task")
        self.assertEqual(reopened["revision"], 3)
        self.assertEqual(reopened["completed_stages"], ["static"])
        noted = self.ts.note("T003", next_step="check next stage")
        self.assertEqual(noted["revision"], 4)
        self.assertEqual(noted["next_step"], "check next stage")
        resumed = self.ts.resume("T003")
        self.assertEqual(set(resumed), {"task_id", "schema", "source_version", "completed_stages",
                                        "failed_stages", "stale_stages", "next_stage", "recheck",
                                        "source_changed", "current_hypothesis", "next_step", "last", "hint"})
        self.assertEqual(resumed["task_id"], "T003")
        self.assertEqual(resumed["next_stage"], "simulation")
        self.assertEqual(resumed["next_step"], "check next stage")
        self.assertEqual(self.ts.clear("T003"), ["T003"])
        self.assertIsNone(self.ts.load("T003"))
        archived_task = self.ts.load("T003", include_archived=True)
        self.assertEqual(archived_task["revision"], 5)
        self.assertIn("T003", self.ts.ids(include_archived=True))
        with closing(sqlite3.connect(self.db_path)) as cx:
            archived = cx.execute("SELECT archived_at,revision FROM tasks WHERE task_id='T003'").fetchone()
            events = cx.execute("SELECT event_type FROM task_events WHERE task_id='T003' "
                                "ORDER BY revision").fetchall()
        self.assertIsNotNone(archived[0])
        self.assertEqual(archived[1], 5)
        self.assertEqual(events, [("begin",), ("record",), ("begin",), ("note",), ("archive",)])

    def test_json_migration_keeps_source_and_snapshot_unchanged_after_cutover(self):
        os.environ["MLOG_TASK_BACKEND"] = "json"
        task = self.ts.begin(task_id="T004", source="print 4\n", path=str(self.legacy))
        source_file = self.legacy / "T004.json"
        source_bytes = source_file.read_bytes()
        source_hash = hashlib.sha256(source_bytes).hexdigest()
        snapshot = self.root / "legacy-snapshot"
        result = self.ts.migrate_json(str(self.legacy), str(snapshot))
        self.assertFalse(result["already_imported"])
        self.assertEqual(result["task_count"], 1)
        self.assertEqual(hashlib.sha256(source_file.read_bytes()).hexdigest(), source_hash)
        self.assertEqual(hashlib.sha256((snapshot / "T004.json").read_bytes()).hexdigest(), source_hash)
        self.assertEqual(json.loads((snapshot / "SNAPSHOT.json").read_text(encoding="utf-8"))["task_count"], 1)
        os.environ.pop("MLOG_TASK_BACKEND", None)
        imported = self.ts.load("T004")
        self.assertEqual(imported["task_id"], task["task_id"])
        self.assertEqual(imported["revision"], 1)
        self.assertEqual(imported["source_sha256"], task["source_sha256"])
        self.assertEqual(self.ts.migrate_json(str(self.legacy), str(self.root / "unused-snapshot"))["already_imported"], True)
        cli_env = dict(os.environ, MLOG_TASK_BACKEND="sqlite")
        cli = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "tools" / "taskstate.py"),
                              "migrate-json", "--from", str(self.legacy), "--snapshot", str(snapshot)],
                             cwd=str(ROOT), env=cli_env, capture_output=True, text=True,
                             encoding="utf-8", timeout=20)
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertTrue(json.loads(cli.stdout)["already_imported"])
        os.environ["MLOG_TASK_BACKEND"] = "json"
        with self.assertRaisesRegex(RuntimeError, "read-only snapshot"):
            self.ts.load("T004")
        os.environ.pop("MLOG_TASK_BACKEND", None)
        with self.assertRaisesRegex(RuntimeError, "read-only snapshot"):
            self.ts.clear("T004", path=str(self.legacy))
        with self.assertRaisesRegex(RuntimeError, "read-only snapshot"):
            self.ts.clear("T004", path=str(snapshot))
        self.ts.clear("T004")
        self.assertEqual(source_file.read_bytes(), source_bytes)
        self.assertEqual((snapshot / "T004.json").read_bytes(), source_bytes)

    def test_failed_import_rolls_back_rows_and_preserves_json_snapshot(self):
        os.environ["MLOG_TASK_BACKEND"] = "json"
        self.ts.begin(task_id="T005", source="print 5\n", path=str(self.legacy))
        source_file = self.legacy / "T005.json"
        original = source_file.read_bytes()
        st = self.ts.WorkflowTaskStore(initialize=True, allow_legacy=True)
        conflict = self.ts._blank("T005", "7.0")
        st.save(conflict, event_type="preexisting")
        snapshot = self.root / "failed-import-snapshot"
        with self.assertRaises(self.ts.TaskConflict) as caught:
            self.ts.migrate_json(str(self.legacy), str(snapshot))
        self.assertEqual(caught.exception.expected, None)
        self.assertEqual(caught.exception.actual, 1)
        self.assertEqual(source_file.read_bytes(), original)
        self.assertTrue((snapshot / "T005.json").is_file())
        with closing(sqlite3.connect(self.db_path)) as cx:
            self.assertEqual(cx.execute("SELECT count(*) FROM task_imports").fetchone()[0], 0)
            self.assertEqual(cx.execute("SELECT count(*) FROM task_events WHERE task_id='T005'").fetchone()[0], 1)

    def test_sqlite_cutover_refuses_unimported_legacy_json(self):
        os.environ["MLOG_TASK_BACKEND"] = "json"
        task = self.ts.begin(task_id="T006", source="print 6\n", path=str(self.legacy))
        before = (self.legacy / "T006.json").read_bytes()
        os.environ["MLOG_TASK_BACKEND"] = "sqlite"
        with self.assertRaisesRegex(RuntimeError, "has not been imported"):
            self.ts.load(task["task_id"])
        self.assertEqual((self.legacy / "T006.json").read_bytes(), before)

    def test_corrupt_imported_workflow_db_never_falls_back_to_json(self):
        os.environ["MLOG_TASK_BACKEND"] = "json"
        task = self.ts.begin(task_id="T007", source="print 7\n", path=str(self.legacy))
        self.ts.migrate_json(str(self.legacy), str(self.root / "corrupt-db-snapshot"))
        with closing(sqlite3.connect(self.db_path)) as cx:
            cx.execute("PRAGMA user_version=1")
        os.environ.pop("MLOG_TASK_BACKEND", None)
        with self.assertRaisesRegex(RuntimeError, "cannot safely determine"):
            self.ts.load(task["task_id"])
        self.assertTrue((self.legacy / "T007.json").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
