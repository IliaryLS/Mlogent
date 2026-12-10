"""Exercise corpus selection across isolated release and index generations."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import build_release
import kb
import knowledge_corpus
import run_knowledge_quality_b2 as b2
import verify_knowledge_corpus
from mlogent.mcp.queries import _knowledge_snapshot


class FixedFixtureVectors:
    def embed(self, batch):
        return [[0.5, 0.5] for _ in batch]


class CorpusVersions(unittest.TestCase):
    version = "candidate-fixture-v1"
    article = "knowledge/01-execution/fixture.md"
    payload = b"# Fixture\n\nThis test-only article supplies several words for a SQLite index.\n"

    def setUp(self):
        with ExitStack() as stack:
            temp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            self.root = temp / "source"
            self.output = temp / "output"
            self.output.mkdir()
            self.source = self.root / self.article
            self.source.parent.mkdir(parents=True)
            self.source.write_bytes(self.payload)
            self.navigation = self.root / "knowledge/index.json"
            self.navigation.write_text(json.dumps({
                "domains": [{"articles": [{"id": "FIXTURE.001", "path": self.article}]}],
                "data": [],
            }), encoding="utf-8")
            self.git("init", "-q")
            self.git("add", "--all")
            self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                     "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture")
            self.revision = knowledge_corpus.clean_revision(self.root)
            expected = hashlib.sha256(self.payload).hexdigest()
            snapshot = hashlib.sha256(f"{self.article} {expected}".encode()).hexdigest()
            self.pin = knowledge_corpus.CorpusPin(self.version, 1, snapshot)
            stack.enter_context(patch.dict(knowledge_corpus.PINS, {self.version: self.pin}))
            stack.enter_context(patch.object(build_release, "ROOT", str(self.root)))
            stack.enter_context(patch.multiple(
                kb, ROOT=self.root, KNOWLEDGE_DIR=self.root / "knowledge",
                DATA_DIR=self.root / "knowledge/00-data", KB_DIR=self.output,
                DB_PATH=self.output / "active.sqlite3"))
            stack.enter_context(patch.object(kb, "_embedder", return_value=FixedFixtureVectors()))
            self.addCleanup(stack.pop_all().close)

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def package(self):
        archive = build_release.build("mcp", build_release.PACKAGES["mcp"], "fixture",
                                      str(self.output), build_release.tracked(),
                                      corpus_version=self.version)
        extracted = self.output / "package"
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(extracted)
        return extracted

    def test_candidate_package_and_index_generation(self):
        package = self.package()
        stage = self.output / "stage.sqlite3"
        result = kb._build_unlocked(output=stage, quiet=True, corpus_version=self.version)
        self.assertEqual(result["corpus_version"], self.version)
        self.assertEqual(verify_knowledge_corpus.verify(package, self.version, index=stage),
                         (self.pin.sha256, 1))
        with patch.object(kb, "DB_PATH", stage):
            self.assertEqual(_knowledge_snapshot()["index"]["state"], "available")
        with closing(sqlite3.connect(stage)) as conn:
            conn.execute("UPDATE index_meta SET value=? WHERE key='source_revision'", ("0" * 40,))
            conn.commit()
        with self.assertRaisesRegex(ValueError, "clean source revision"):
            verify_knowledge_corpus.verify(package, self.version, index=stage)
        with patch.object(kb, "DB_PATH", stage):
            self.assertEqual(_knowledge_snapshot()["index"]["state"], "stale")

    def test_builder_and_verifier_reject_unknown_or_tampered_corpus(self):
        package = self.package()
        with self.assertRaisesRegex(ValueError, "unknown corpus version"):
            build_release.knowledge_source_records("unreviewed")
        with self.assertRaisesRegex(ValueError, "unknown corpus version"):
            verify_knowledge_corpus.verify(package, "unreviewed")
        for tree in (self.root, package):
            article = tree / self.article
            article.write_bytes(self.payload + b"tampered")
            check = (lambda: build_release.knowledge_source_records(self.version)
                     if tree == self.root else verify_knowledge_corpus.verify(tree, self.version))
            with self.assertRaisesRegex(ValueError, "reviewed pin"):
                check()
            article.unlink()
            with self.assertRaises((ValueError, SystemExit)):
                check()
            article.write_bytes(self.payload)
            extra = tree / "knowledge/00-data/extra.json"
            extra.parent.mkdir()
            extra.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "absent from knowledge/index"):
                check()
            extra.unlink()

    def test_verifier_rejects_wrong_version_and_dirty_release_metadata(self):
        package = self.package()
        metadata_path = package / "RELEASE-METADATA.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        for field, value in (("knowledge_corpus_version", "b2-v1"),
                             ("source_worktree_dirty", True),
                             ("source_revision", "uncommitted")):
            metadata_path.write_text(json.dumps({**metadata, field: value}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "release provenance"):
                verify_knowledge_corpus.verify(package, self.version)

    def test_index_rejects_dirty_unknown_and_changed_sources(self):
        stage = self.output / "stage.sqlite3"
        with self.assertRaisesRegex(ValueError, "unknown corpus version"):
            kb._build_unlocked(output=stage, quiet=True, corpus_version="unreviewed")
        (self.root / "untracked.txt").touch()
        with self.assertRaisesRegex(ValueError, "clean checkout"):
            kb._build_unlocked(output=stage, quiet=True, corpus_version=self.version)
        self.source.write_bytes(self.payload + b"changed")
        with self.assertRaisesRegex(ValueError, "reviewed pin"):
            kb._build_unlocked(output=stage, quiet=True, corpus_version=self.version)
        self.assertFalse(stage.exists())

    def test_b2_evaluator_rejects_candidate_source(self):
        with self.assertRaisesRegex(ValueError, "b2-v1 corpus differs"):
            b2.corpus_snapshot()


if __name__ == "__main__":
    unittest.main()
