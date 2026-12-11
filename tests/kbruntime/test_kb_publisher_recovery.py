"""Regression checks for FTS publication validation and interrupted builds."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import types
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "knowledge" / "tools"))
sys.path.insert(0, str(ROOT / "tools"))

import kb
import publish_db


class PublisherRecoveryTests(unittest.TestCase):
    def test_runtime_publish_requires_current_data_record_version(self):
        def create_database(path: Path, marker: str | None,
                            chunker_version: str = "kb-chunker-v3",
                            corpus_version: str | None = None):
            with closing(sqlite3.connect(path)) as cx:
                cx.executescript(
                    "CREATE TABLE chunks("
                    "id INTEGER PRIMARY KEY, path TEXT, start INTEGER, end INTEGER, "
                    "kind TEXT, heading TEXT, text TEXT, vec BLOB, meta_json TEXT, "
                    "content_hash TEXT);"
                    "CREATE VIRTUAL TABLE fts USING fts5("
                    "text, heading, path, content='chunks', content_rowid='id');"
                    "CREATE TABLE index_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                    "INSERT INTO chunks VALUES(1, 'knowledge/test.md', 1, 1, 'doc', 'test', "
                    "'runtime validation content', zeroblob(8), '{}', '" + "a" * 64 + "');"
                    "INSERT INTO fts(rowid,text,heading,path) SELECT id,text,heading,path FROM chunks;"
                )
                metadata = {
                    "schema_version": "2",
                    "chunker_version": chunker_version,
                    "embedding_model": "test-embedding",
                    "embedding_dimensions": "2",
                    "corpus_manifest_sha256": "b" * 64,
                    "source_revision": "c" * 40,
                    "source_worktree_dirty": "0",
                }
                if corpus_version is not None:
                    metadata["corpus_version"] = corpus_version
                if marker is not None:
                    metadata["data_record_text_version"] = marker
                cx.executemany("INSERT INTO index_meta(key,value) VALUES (?,?)", metadata.items())
                cx.commit()

        with tempfile.TemporaryDirectory(prefix="mlogent-publish-data-version-") as directory:
            root = Path(directory)
            missing = root / "missing.sqlite3"
            create_database(missing, None)
            # The legacy validation path remains usable for existing active databases.
            self.assertEqual(
                publish_db.validate(missing, require_runtime_schema=False)["chunks"], 1)
            with self.assertRaisesRegex(ValueError, "data_record_text_version"):
                publish_db.validate(missing, require_runtime_schema=True)

            old = root / "old.sqlite3"
            create_database(old, "record-content-v1")
            with self.assertRaisesRegex(ValueError, "must be 'record-content-v2'"):
                publish_db.validate(old, require_runtime_schema=True)

            old_chunker = root / "old-chunker.sqlite3"
            create_database(old_chunker, "record-content-v2", "kb-chunker-v2")
            with self.assertRaisesRegex(ValueError, "chunker_version must be 'kb-chunker-v3'"):
                publish_db.validate(old_chunker, require_runtime_schema=True)

            current = root / "current.sqlite3"
            create_database(current, "record-content-v2")
            self.assertEqual(publish_db.validate(current)["chunks"], 1)

            candidate_old_chunker = root / "candidate-v3.sqlite3"
            create_database(candidate_old_chunker, "record-content-v2", "kb-chunker-v3",
                            "canonical-en-v6")
            with self.assertRaisesRegex(ValueError, "must be 'kb-chunker-v4'"):
                publish_db.validate(candidate_old_chunker)

            candidate_chunker = root / "candidate-v4.sqlite3"
            create_database(candidate_chunker, "record-content-v2", "kb-chunker-v4",
                            "canonical-en-v6")
            self.assertEqual(publish_db.validate(candidate_chunker)["chunks"], 1)

            reviewed_v5 = root / "reviewed-v5.sqlite3"
            create_database(reviewed_v5, "record-content-v2", "kb-chunker-v3",
                            "canonical-en-v5")
            self.assertEqual(publish_db.validate(reviewed_v5)["chunks"], 1)

    def test_fts_integrity_gate_rejects_missing_postings(self):
        with tempfile.TemporaryDirectory(prefix="mlogent-publish-fts-") as directory:
            path = Path(directory) / "kb.sqlite3"
            with closing(sqlite3.connect(path)) as cx:
                cx.executescript(
                    "CREATE TABLE chunks(id INTEGER PRIMARY KEY, text TEXT);"
                    "CREATE VIRTUAL TABLE fts USING fts5(text, content='chunks', content_rowid='id');"
                    "INSERT INTO chunks VALUES(1, 'distinctive searchable phrase');"
                    "INSERT INTO fts(rowid, text) SELECT id, text FROM chunks;"
                )

            self.assertEqual(publish_db.validate(path, require_runtime_schema=False)["chunks"], 1)
            with closing(sqlite3.connect(path)) as cx:
                cx.execute("INSERT INTO fts(fts) VALUES('delete-all')")
                cx.commit()
                # External-content row counts still mirror chunks after the postings are gone.
                self.assertEqual(cx.execute("SELECT count(*) FROM fts").fetchone()[0], 1)
                self.assertEqual(cx.execute(
                    "SELECT count(*) FROM fts WHERE fts MATCH 'distinctive'"
                ).fetchone()[0], 0)

            with self.assertRaisesRegex(ValueError, "FTS5 integrity_check failed"):
                publish_db.validate(path, require_runtime_schema=False)

    def test_failed_embedding_closes_and_removes_partial_before_retry(self):
        with tempfile.TemporaryDirectory(prefix="mlogent-build-recovery-") as directory:
            root = Path(directory)
            doc = root / "article.md"
            doc.write_text("# Recovery\nA sufficiently long paragraph for an index build.\n", encoding="utf-8")
            knowledge = root / "knowledge"
            knowledge.mkdir()
            (knowledge / "index.json").write_text(json.dumps({"data": []}), encoding="utf-8")
            output = root / "staging" / "kb.sqlite3"
            output.parent.mkdir()
            active = root / "active.sqlite3"

            class BrokenEmbedder:
                def embed(self, batch):
                    raise RuntimeError("injected embedding failure")

            class GoodEmbedder:
                def embed(self, batch):
                    return [[0.0] * 512 for _ in batch]

            class FakeArray:
                def tobytes(self):
                    return bytes(512 * 4)

            numpy_stub = types.SimpleNamespace(asarray=lambda *_args, **_kwargs: FakeArray())
            common = (
                patch.object(kb, "KB_DIR", root / "kb"),
                patch.object(kb, "DB_PATH", active),
                patch.object(kb, "ROOT", root),
                patch.object(kb, "KNOWLEDGE_DIR", knowledge),
                patch.object(kb, "_corpus", return_value=[(doc, "doc")]),
                patch.object(kb, "_corpus_metadata", return_value={}),
                patch.object(kb, "_data_summaries", return_value=[]),
                patch.object(kb, "_metadata_for", return_value={"content_hash": "test"}),
                patch.object(kb.knowledge_corpus, "legacy_only", return_value=True),
                patch.dict(sys.modules, {"numpy": numpy_stub}),
            )
            with ExitStack() as stack:
                for context in common:
                    stack.enter_context(context)
                with patch.object(kb, "_embedder", return_value=BrokenEmbedder()):
                    with self.assertRaisesRegex(RuntimeError, "injected embedding failure"):
                        kb._build_unlocked(quiet=True, output=output)

                building = output.with_name(output.name + ".building")
                self.assertFalse(building.exists())
                self.assertFalse(Path(str(building) + "-wal").exists())
                self.assertFalse(Path(str(building) + "-shm").exists())

                with patch.object(kb, "_embedder", return_value=GoodEmbedder()):
                    result = kb._build_unlocked(quiet=True, output=output)
                self.assertTrue(output.is_file())
                self.assertEqual(result["chunks"], 1)
                self.assertFalse(building.exists())


if __name__ == "__main__":
    unittest.main()
