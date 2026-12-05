"""Regression checks for FTS publication validation and interrupted builds."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "knowledge" / "tools"))
sys.path.insert(0, str(ROOT / "tools"))

import kb
import publish_db


class PublisherRecoveryTests(unittest.TestCase):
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
                patch.dict(sys.modules, {"numpy": numpy_stub}),
            )
            with common[0], common[1], common[2], common[3], common[4], common[5], common[6], common[7], common[8]:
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
