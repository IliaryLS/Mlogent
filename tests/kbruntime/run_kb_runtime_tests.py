"""Focused Knowledge Runtime correctness and separation checks."""
from __future__ import annotations

import json
import hashlib
import io
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
KNOWLEDGE_TOOLS = ROOT / "knowledge" / "tools"
_SCHEDULER_TEST_DIR = tempfile.TemporaryDirectory(prefix="mlog-kbruntime-scheduler-")
os.environ["MLOG_RESOURCE_DB"] = str(Path(_SCHEDULER_TEST_DIR.name) / "scheduler.sqlite3")
sys.path.insert(0, str(TOOLS))
sys.path.append(str(KNOWLEDGE_TOOLS))

import kb
import repo_index
import structured_query
import publish_db


class CorpusBoundary(unittest.TestCase):
    def test_build_corpus_contains_no_repository_code_or_tests(self):
        corpus = kb._corpus()
        self.assertTrue(corpus)
        self.assertFalse(any(kind == "code" for _, kind in corpus))
        self.assertFalse(any(path.suffix == ".py" for path, _ in corpus))
        self.assertFalse(any(any(part.startswith("_") for part in path.parts)
                             for path, _ in corpus))
        self.assertTrue(any(kind == "evidence" for _, kind in corpus))
        self.assertTrue(all(path.is_file() for path, _ in corpus))

    def test_legacy_entry_point_forwards_to_one_core(self):
        import importlib.util
        path = KNOWLEDGE_TOOLS / "kb.py"
        spec = importlib.util.spec_from_file_location("legacy_kb_entry", path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader
        spec.loader.exec_module(module)
        self.assertIs(module._core._section_chunks, kb._section_chunks)
        self.assertEqual(module._core.__file__, kb.__file__)

    def test_repository_code_search_is_separate_and_ast_based(self):
        hits = repo_index.search("SQLite revision CAS", k=5, root=ROOT)
        self.assertTrue(hits)
        self.assertTrue(all(hit["language"] == "python" for hit in hits))
        self.assertTrue(all(hit["parser"] == "python-ast" for hit in hits))
        self.assertFalse(any(hit["path"].startswith("tests/") for hit in hits))

    def test_builtin_readonly_list_matches_writable_counter_semantics(self):
        semantics = json.loads((ROOT / "tools" / "instr_semantics.json").read_text(encoding="utf-8"))
        readonly = semantics["builtin_readonly_vars"]
        self.assertEqual(len(readonly), 33)
        self.assertNotIn("@counter", readonly)
        self.assertIn("@counter", semantics["builtin_special_writable"])
        article = (ROOT / "knowledge/06-mlog/M02-variables-and-scope.md").read_text(encoding="utf-8")
        self.assertIn("33 entries", article)
        self.assertIn("non-constant variable", article)

    def test_processor_coordinates_are_tile_center_coordinates_in_pinned_source(self):
        article = (ROOT / "knowledge/06-mlog/M02-variables-and-scope.md").read_text(encoding="utf-8")
        source = (ROOT / "Mindustry-Source/core/src/mindustry/core/World.java").read_text(encoding="utf-8")
        self.assertIn("center coordinates in **tile units**", article)
        self.assertIn("pinned to v159.3 source", article)
        self.assertIn("Whole numbers are at centers of tiles", source)

    def test_processor_and_display_draw_buffers_have_separate_caps(self):
        article = (ROOT / "knowledge/06-mlog/M05-drawing-and-text.md").read_text(encoding="utf-8")
        executor = (ROOT / "Mindustry-Source/core/src/mindustry/logic/LExecutor.java").read_text(encoding="utf-8")
        display = (ROOT / "Mindustry-Source/core/src/mindustry/world/blocks/logic/LogicDisplay.java").read_text(encoding="utf-8")
        self.assertIn("256 commands", article)
        self.assertIn("1024 queued commands", article)
        self.assertIn("maxGraphicsBuffer = 256", executor)
        self.assertIn("maxDisplayBuffer = 1024", executor)
        self.assertIn("maxDisplayBuffer - commands.size", display)


class FtsScope(unittest.TestCase):
    def test_version_filter_matches_release_tag_without_prefix_false_positives(self):
        self.assertTrue(kb._version_matches("v160.7", ["v160.7_rt"]))
        self.assertFalse(kb._version_matches("v160", ["v160.7_rt"]))
        self.assertFalse(kb._version_matches("v160.7", ["v160.70"]))

    def test_scope_is_applied_before_sparse_top_k(self):
        with tempfile.TemporaryDirectory() as directory:
            conn = sqlite3.connect(Path(directory) / "scope.sqlite3")
            conn.executescript("""
                CREATE TABLE chunks(id INTEGER PRIMARY KEY, path TEXT, kind TEXT);
                CREATE VIRTUAL TABLE fts USING fts5(text,heading,path,
                    content='chunks',content_rowid='id',tokenize='trigram');
                INSERT INTO chunks VALUES(1,'knowledge/fact.md','doc');
                INSERT INTO chunks VALUES(2,'tools/fact.py','code');
                INSERT INTO chunks VALUES(3,'tests/fact_test.py','code');
                INSERT INTO fts(rowid,text,heading,path) VALUES(1,'duo power range fact','', 'knowledge/fact.md');
                INSERT INTO fts(rowid,text,heading,path) VALUES(2,'duo power range fact','', 'tools/fact.py');
                INSERT INTO fts(rowid,text,heading,path) VALUES(3,'duo power range fact','', 'tests/fact_test.py');
            """)
            # A one-result candidate limit must still return the only allowed row.
            self.assertEqual(kb._sparse(conn, "duo power range", 1, {1})[0][0], 1)
            conn.close()


class IndexBuildTests(unittest.TestCase):
    def test_git_archive_preserves_formal_bytes_across_checkout_line_endings(self):
        revision = "47969b3b71f84edbf1a882ce886f68e88536c19a"
        relative = "dsh-preset-mlog/README.md"
        for setting in ("true", "false"):
            with self.subTest(core_autocrlf=setting):
                archive = subprocess.check_output([
                    "git", "-C", str(ROOT), "-c", f"core.autocrlf={setting}",
                    "archive", revision, relative,
                ])
                with tarfile.open(fileobj=io.BytesIO(archive)) as stream:
                    formal = stream.extractfile(relative).read()
                original = formal[:-1] + b"\r\n"
                self.assertEqual(hashlib.sha256(formal).hexdigest(),
                                 "7a38906246188bf1aa8a0ca8db6118388e5349a207865a88f6d1fa706806ab7d")
                self.assertEqual(hashlib.sha256(original).hexdigest(),
                                 "ba2680431f5edffe6298571a9222a43a5450c389867861cb85623b45e6d83db5")
                self.assertEqual(kb._section_chunks(formal.decode("utf-8-sig"), relative, "doc"),
                                 kb._section_chunks(original.decode("utf-8-sig"), relative, "doc"))

    def test_staging_build_records_provenance_without_touching_active_index(self):
        class FakeEmbedder:
            def embed(self, texts):
                for _ in texts:
                    yield [1.0] + [0.0] * 511

        active = kb.DB_PATH
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "staged.sqlite3"
            with patch.object(kb, "_embedder", return_value=FakeEmbedder()):
                stats = kb._build_unlocked(quiet=True, output=target)
            self.assertTrue(target.is_file())
            self.assertEqual(kb.DB_PATH, active)
            self.assertGreater(stats["chunks"], 0)
            conn = sqlite3.connect(target)
            try:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(chunks)")}
                self.assertIn("meta_json", columns)
                kinds = dict(conn.execute("SELECT kind,count(*) FROM chunks GROUP BY kind"))
                self.assertNotIn("code", kinds)
                self.assertIn("evidence", kinds)
                meta = dict(conn.execute("SELECT key,value FROM index_meta"))
                self.assertEqual(meta["schema_version"], "2")
                self.assertTrue(meta["corpus_manifest_sha256"])
                self.assertIn(meta["source_worktree_dirty"], ("0", "1"))
                self.assertRegex(meta["source_revision"], r"^[0-9a-f]{40}$")
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(conn.execute("SELECT count(*) FROM chunks WHERE content_hash=''").fetchone()[0], 0)
            finally:
                conn.close()
            with patch.object(kb, "DB_PATH", target):
                hits = kb.search("处理器执行模型 accumulator", k=3, mode="sparse", version="v160.7")
            self.assertTrue(hits)
            self.assertTrue(hits[0].get("game_version"))
            self.assertTrue(hits[0].get("content_hash"))

    @staticmethod
    def _make_publishable(path: Path, text: str):
        version = (kb.knowledge_corpus.source_version(kb.ROOT)
                   or kb.knowledge_corpus.LEGACY_VERSION)
        pin = kb.knowledge_corpus.select(version)
        conn = sqlite3.connect(path)
        conn.executescript("""
            CREATE TABLE chunks(id INTEGER PRIMARY KEY, path TEXT, start INTEGER, end INTEGER,
                kind TEXT, heading TEXT, text TEXT, vec BLOB,
                meta_json TEXT NOT NULL DEFAULT '{}', content_hash TEXT NOT NULL);
            CREATE VIRTUAL TABLE fts USING fts5(text,heading,path,
                content='chunks',content_rowid='id',tokenize='trigram');
            CREATE TABLE index_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        """)
        conn.execute("INSERT INTO chunks(path,start,end,kind,heading,text,vec,meta_json,content_hash) "
                     "VALUES(?,?,?,?,?,?,?,?,?)",
                     ("knowledge/test.md", 1, 1, "doc", "test", text,
                      b"\0" * (512 * 4), "{}", "a" * 64))
        conn.execute("INSERT INTO fts(rowid,text,heading,path) VALUES(1,?,?,?)",
                     (text, "test", "knowledge/test.md"))
        conn.executemany("INSERT INTO index_meta(key,value) VALUES(?,?)", [
                ("schema_version", "2"),
                ("chunker_version", dict(pin.index_settings).get(
                    "chunker_version", "kb-chunker-v3")),
                ("embedding_model", kb.EMB_MODEL), ("embedding_dimensions", "512"),
                ("corpus_manifest_sha256", pin.sha256), ("corpus_version", version),
                ("source_revision", "a" * 40), ("source_worktree_dirty", "0"),
                ("data_record_text_version", "record-content-v2")])
        conn.commit(); conn.close()

    def test_publish_keeps_rollback_copy_and_validates_active_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            staged, active = root / "staged.sqlite3", root / "active.sqlite3"
            self._make_publishable(staged, "new staged fact text")
            self._make_publishable(active, "old active fact text")
            with patch.object(kb, "validate_corpus_source", return_value="a" * 40):
                result = publish_db.publish(staged, active)
            self.assertTrue(Path(result["rollback"]).is_file())
            self.assertEqual(publish_db.validate(active)["chunks"], 1)
            conn = sqlite3.connect(active)
            try:
                self.assertEqual(conn.execute("select text from chunks").fetchone()[0],
                                 "new staged fact text")
            finally:
                conn.close()

    def test_failed_publish_restores_prior_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            staged, active = root / "staged.sqlite3", root / "active.sqlite3"
            self._make_publishable(staged, "new staged fact text")
            self._make_publishable(active, "old active fact text")
            original = publish_db._copy_into_open_target
            failed_once = False
            def corrupt_then_fail(src, dst):
                nonlocal failed_once
                if failed_once:
                    return original(src, dst)
                failed_once = True
                conn = sqlite3.connect(dst)
                conn.execute("delete from chunks")
                conn.commit(); conn.close()
                raise RuntimeError("injected publish interruption")

            with (patch.object(publish_db, "_copy_into_open_target", side_effect=corrupt_then_fail),
                  patch.object(kb, "validate_corpus_source", return_value="a" * 40)):
                with self.assertRaisesRegex(RuntimeError, "injected"):
                    publish_db.publish(staged, active)
            conn = sqlite3.connect(active)
            try:
                self.assertEqual(conn.execute("select text from chunks").fetchone()[0],
                                 "old active fact text")
            finally:
                conn.close()

    def test_publish_refuses_a_staging_index_from_dirty_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            staged = Path(directory) / "staged.sqlite3"
            self._make_publishable(staged, "new staged fact text")
            conn = sqlite3.connect(staged)
            conn.execute("update index_meta set value='1' where key='source_worktree_dirty'")
            conn.commit(); conn.close()
            with self.assertRaisesRegex(ValueError, "dirty source worktree"):
                publish_db.validate(staged)

    def test_publish_refuses_sparse_only_or_wrong_dimension_vectors(self):
        with tempfile.TemporaryDirectory() as directory:
            staged = Path(directory) / "staged.sqlite3"
            self._make_publishable(staged, "new staged fact text")
            conn = sqlite3.connect(staged)
            conn.execute("update index_meta set value='0' where key='embedding_dimensions'")
            conn.commit(); conn.close()
            with self.assertRaisesRegex(ValueError, "sparse-only staging"):
                publish_db.validate(staged)

            conn = sqlite3.connect(staged)
            conn.execute("update index_meta set value='2' where key='embedding_dimensions'")
            conn.commit(); conn.close()
            with self.assertRaisesRegex(ValueError, "do not match embedding_dimensions"):
                publish_db.validate(staged)

    def test_publish_refuses_null_vectors(self):
        with tempfile.TemporaryDirectory() as directory:
            staged = Path(directory) / "staged.sqlite3"
            self._make_publishable(staged, "new staged fact text")
            conn = sqlite3.connect(staged)
            conn.execute("update chunks set vec=NULL")
            conn.commit(); conn.close()
            with self.assertRaisesRegex(ValueError, "1 chunk vectors do not match"):
                publish_db.validate(staged)


class StructuredFacts(unittest.TestCase):
    def test_exact_numeric_fact_has_version_unit_and_source(self):
        result = structured_query.lookup("Duo 的射程是多少？")
        self.assertEqual(result["status"], "found")
        self.assertEqual(result["value"], 160)
        self.assertEqual(result["game_version"], "v160.7")
        self.assertIn("knowledge/00-data/turrets.json#id=duo", result["source"])
        self.assertIn("world units", result["unit"])

    def test_unknown_version_does_not_guess(self):
        result = structured_query.lookup("duo range", version="v999.0")
        self.assertEqual(result["status"], "unknown")

    def test_version_filter_requires_an_exact_version(self):
        result = structured_query.lookup("duo range", version="v160")
        self.assertEqual(result["status"], "unknown")

    def test_unknown_exact_field_does_not_fall_through_to_semantic_search(self):
        result = structured_query.lookup("duo damage")
        self.assertEqual(result["status"], "unknown")

    def test_complete_table_can_answer_exact_nonexistent_block_id(self):
        result = structured_query.lookup("Mindustry 是否有名为 quantum-compressor-9000 的原版方块？")
        self.assertEqual(result["status"], "not_found")
        self.assertEqual(result["source"], "knowledge/00-data/blocks.json")


class McpWiring(unittest.TestCase):
    def test_tool_reaches_structured_runtime_before_retrieval(self):
        import mlog_mcp
        with patch("mlogent.mcp.queries._knowledge_preflight",
                   return_value={"kb": kb, "selected": None, "legacy_fallback": True}):
            result = mlog_mcp.HANDLERS["mlog_kb"]({"query": "duo range"})
        self.assertEqual(result["mode"], "structured")
        self.assertEqual(result["value"], 160)

    def test_version_filters_are_backward_compatible_optional_arguments(self):
        import mlog_mcp
        with patch("mlogent.mcp.queries._knowledge_preflight",
                   return_value={"kb": kb, "selected": None, "legacy_fallback": True}):
            result = mlog_mcp.HANDLERS["mlog_kb"]({"query": "duo range", "version": "v999.0"})
        self.assertEqual(result["status"], "unknown")

    def test_mcp_returns_exact_unknown_instead_of_semantic_matches(self):
        import mlog_mcp
        with patch("mlogent.mcp.queries._knowledge_preflight",
                   return_value={"kb": kb, "selected": None, "legacy_fallback": True}):
            result = mlog_mcp.HANDLERS["mlog_kb"]({
                "query": "Mindustry 是否有名为 quantum-compressor-9000 的原版方块？"})
        self.assertEqual(result["status"], "not_found")

    def test_mcp_json_rpc_transport_reaches_structured_runtime(self):
        import mlog_mcp_http
        with patch("mlogent.mcp.queries._knowledge_preflight",
                   return_value={"kb": kb, "selected": None, "legacy_fallback": True}):
            status, reply = mlog_mcp_http.dispatch({
                "jsonrpc": "2.0", "id": 41, "method": "tools/call",
                "params": {"name": "mlog_kb", "arguments": {"query": "duo range"}}})
        self.assertEqual(status, 200)
        self.assertEqual(reply["id"], 41)
        self.assertFalse(reply["result"]["isError"])
        text = reply["result"]["content"][0]["text"]
        self.assertIn('"mode": "structured"', text)
        self.assertIn('"value": 160', text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
