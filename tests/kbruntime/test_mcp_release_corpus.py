#!/usr/bin/env python3
"""Release gate for canonical English and extracted historical B2 corpus snapshots."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import shutil
import subprocess
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("build_release", ROOT / "tools" / "build_release.py")
assert SPEC and SPEC.loader
build_release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_release)
sys.path.insert(0, str(ROOT / "tools"))
import kb
import knowledge_corpus
sys.path.insert(0, str(ROOT / "knowledge" / "tools"))
import publish_db
sys.path.insert(0, str(ROOT / "tests" / "kbruntime"))
from frozen_b2_source import CONTENT_EQUIVALENT_B2_REVISION, materialize as materialize_b2_source


class FixedVectors:
    def __init__(self, dimensions: int = 512):
        self.dimensions = dimensions

    def embed(self, batch):
        return [[0.5] * self.dimensions for _ in batch]


def main() -> int:
    records = build_release.knowledge_source_records()
    corpus_version = knowledge_corpus.source_version(ROOT)
    assert corpus_version == "canonical-en-v3"
    canonical_pin = knowledge_corpus.select(corpus_version)
    expected_snapshot = canonical_pin.validate(records)
    frozen = json.loads((ROOT / "tests/kbruntime/knowledge_quality_b2_manifest.json").read_text(encoding="utf-8"))
    assert len(records) == 130
    assert expected_snapshot != frozen["knowledge_snapshot"]["corpus_sha256"]
    current_files = build_release.tracked()
    marker = "knowledge/CORPUS-VERSION"
    if marker not in current_files:
        current_files.append(marker)  # Include the new source marker in a dirty local checkout.

    with tempfile.TemporaryDirectory(prefix="mcp-corpus-release-gate-") as tmp:
        with patch.object(build_release, "source_revision", return_value=("a" * 40, False)):
            archive = build_release.build(
                "mcp", build_release.PACKAGES["mcp"], "corpus-gate", tmp,
                current_files,
            )
        build_release.verify_mcp_archive(archive, records, expected_snapshot)
        import verify_knowledge_corpus
        with zipfile.ZipFile(archive) as zf:
            names = set(zf.namelist())
            for required in (
                "Logic/逻辑代码规范.md",
                "dsh-preset-mlog/README.md",
                "mindustry-blueprint/EMULATOR-CROSSCHECK.md",
                "mindustry-blueprint/REFERENCE.md",
                "mindustry-blueprint/SKILL.md",
            ):
                assert required in names, f"missing source document: {required}"
            frozen_index = json.loads(zf.read("knowledge/index.json"))
            article_paths = [article["path"] for domain in frozen_index.get("domains", [])
                             for article in domain.get("articles", [])]
            chinese = [path for path in article_paths if any(ord(ch) > 127 for ch in path)]
            # Preserve exactly the three KB paths still held by active owners.
            expected_ownership_holds = {
                "knowledge/01-execution/E03-变量与内存边界.md",
                "knowledge/01-execution/E05-链接与@常量.md",
                "knowledge/06-mlog/M07-单位与逻辑控制.md",
            }
            assert set(chinese) == expected_ownership_holds, (
                f"unexpected non-English KB paths: {sorted(chinese)}")

            extracted = Path(tmp) / "extracted"
            extracted.mkdir()
            zf.extractall(extracted)
            assert verify_knowledge_corpus.verify(extracted) == (expected_snapshot, 130)
            assert not (extracted / ".git").exists()

            # Exercise the documented default build and publish commands from
            # an extracted package, where Git metadata is intentionally absent.
            kb_dir = extracted / "out" / "_kb"
            staging = kb_dir / "staging" / "kb.sqlite3"
            active = kb_dir / "kb.sqlite3"
            with patch.multiple(
                    kb, ROOT=extracted, KNOWLEDGE_DIR=extracted / "knowledge",
                    DATA_DIR=extracted / "knowledge" / "00-data", KB_DIR=kb_dir,
                    DB_PATH=active), patch.object(kb, "_embedder", return_value=FixedVectors()):
                assert kb.main(["build"]) == 0
                with zipfile.ZipFile(archive) as package_zip:
                    metadata = json.loads(package_zip.read("RELEASE-METADATA.json"))
                import sqlite3
                with closing(sqlite3.connect(staging)) as conn:
                    index_meta = dict(conn.execute("SELECT key, value FROM index_meta"))
                assert index_meta["corpus_version"] == corpus_version
                assert index_meta["source_revision"] == metadata["source_revision"]
                assert index_meta["source_worktree_dirty"] == "0"
                assert publish_db.main(["publish_db.py", str(staging), str(active)]) == 0
                with closing(kb._open()) as conn:
                    assert kb.admit_index(conn) == corpus_version

            # A damaged archive missing one Unicode source path must fail the gate.
            damaged = Path(tmp) / "missing-source.zip"
            missing = chinese[0]
            with zipfile.ZipFile(damaged, "w", zipfile.ZIP_DEFLATED) as out:
                for info in zf.infolist():
                    if info.filename != missing:
                        out.writestr(info, zf.read(info.filename))
            try:
                build_release.verify_mcp_archive(str(damaged), records, expected_snapshot)
            except SystemExit as exc:
                assert "missing corpus files" in str(exc)
            else:
                raise AssertionError("release gate accepted an archive missing a Unicode source file")

            damaged = Path(tmp) / "changed-source.zip"
            changed = records[0][0]
            with zipfile.ZipFile(archive) as original, zipfile.ZipFile(damaged, "w", zipfile.ZIP_DEFLATED) as out:
                for info in original.infolist():
                    payload = original.read(info.filename)
                    if info.filename == changed:
                        payload += b"tampered"
                    out.writestr(info, payload)
            try:
                build_release.verify_mcp_archive(str(damaged), records, expected_snapshot)
            except SystemExit as exc:
                assert "hash mismatch" in str(exc)
            else:
                raise AssertionError("release gate accepted a source file with a changed SHA-256")

        # Rebuild the B2 release from the Git archive whose corpus and frozen
        # evaluator inputs match the B2 manifest, then exercise defaults from
        # the extracted package with no .git directory.
        b2_root = materialize_b2_source(Path(tmp) / "b2-source")
        b2_manifest = json.loads(
            (b2_root / "tests/kbruntime/knowledge_quality_b2_manifest.json")
            .read_text(encoding="utf-8")
        )
        b2_records = kb.corpus_records(b2_root)
        b2_pin = knowledge_corpus.select(knowledge_corpus.LEGACY_VERSION)
        b2_snapshot = b2_pin.validate(b2_records)
        assert b2_snapshot == b2_manifest["knowledge_snapshot"]["corpus_sha256"]
        for rel, expected in b2_manifest["input_files"].items():
            assert hashlib.sha256((b2_root / rel).read_bytes()).hexdigest() == expected["sha256"]
        # -z preserves UTF-8 path bytes on Linux even when core.quotePath is
        # enabled; the default human-readable output escapes non-ASCII names.
        b2_files = [
            path for path in subprocess.check_output(
                ["git", "-C", str(ROOT), "ls-tree", "-r", "-z", "--name-only",
                 CONTENT_EQUIVALENT_B2_REVISION],
            ).decode("utf-8").split("\0") if path
        ]
        b2_release_dir = Path(tmp) / "b2-release"
        b2_release_dir.mkdir()
        with patch.multiple(
                build_release, ROOT=str(b2_root),
                source_revision=lambda: (CONTENT_EQUIVALENT_B2_REVISION, False)):
            b2_archive = build_release.build(
                "mcp", build_release.PACKAGES["mcp"], "b2-corpus-gate", str(b2_release_dir), b2_files,
            )
            assert build_release.verify_mcp_archive(b2_archive, b2_records, b2_snapshot) is None
        with zipfile.ZipFile(b2_archive) as b2_zip:
            b2_extracted = Path(tmp) / "b2-extracted"
            b2_extracted.mkdir()
            b2_zip.extractall(b2_extracted)
        assert not (b2_extracted / ".git").exists()
        assert verify_knowledge_corpus.verify(b2_extracted) == (b2_snapshot, 130)
        b2_kb_dir = b2_extracted / "out" / "_kb"
        b2_staging = b2_kb_dir / "staging" / "kb.sqlite3"
        b2_active = b2_kb_dir / "kb.sqlite3"
        with patch.multiple(
                kb, ROOT=b2_extracted, KNOWLEDGE_DIR=b2_extracted / "knowledge",
                DATA_DIR=b2_extracted / "knowledge" / "00-data", KB_DIR=b2_kb_dir,
                DB_PATH=b2_active), patch.object(kb, "_embedder", return_value=FixedVectors(2)):
            assert kb.main(["build"]) == 0
            with closing(__import__("sqlite3").connect(b2_staging)) as conn:
                b2_index_meta = dict(conn.execute("SELECT key, value FROM index_meta"))
            assert b2_index_meta["corpus_version"] == knowledge_corpus.LEGACY_VERSION
            assert b2_index_meta["source_revision"] == CONTENT_EQUIVALENT_B2_REVISION
            assert b2_index_meta["source_worktree_dirty"] == "0"
            assert publish_db.main(["publish_db.py", str(b2_staging), str(b2_active)]) == 0
            with closing(kb._open()) as conn:
                assert kb.admit_index(conn) == knowledge_corpus.LEGACY_VERSION

        print(f"PASS: {len(records)} {corpus_version} files; B2 content-equivalent release verified; {len(chinese)} UTF-8 paths")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
