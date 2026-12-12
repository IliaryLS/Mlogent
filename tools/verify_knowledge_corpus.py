#!/usr/bin/env python3
"""Verify the frozen source files in an extracted Mlogent MCP release."""
from __future__ import annotations

import argparse
import re
import sqlite3
from contextlib import closing
import json
from pathlib import Path

import kb
from knowledge_corpus import LEGACY_VERSION, select, source_version


def verify(root: Path, corpus_version: str | None = None, *, index: Path | None = None) -> tuple[str, int]:
    root = root.resolve()
    corpus_version = corpus_version or source_version(root) or LEGACY_VERSION
    pin = select(corpus_version)
    try:
        records = kb.corpus_records(root)
    except SystemExit as exc:
        raise ValueError(str(exc)) from exc
    snapshot = pin.validate(records)
    pin.validate_retrieval_inputs(root)
    binding = (f"frozen_b2_sha256 {snapshot}" if corpus_version == LEGACY_VERSION
               else f"corpus_version {corpus_version}")
    expected = [f"corpus_sha256 {snapshot}", f"file_count {pin.count}", binding, ""]
    expected.extend(f"{digest}  {path}" for path, digest in records)
    manifest = root / "KNOWLEDGE-CORPUS.sha256"
    if manifest.read_text(encoding="utf-8").splitlines() != expected:
        raise ValueError("release corpus manifest does not match the reviewed source corpus")
    metadata = json.loads((root / "RELEASE-METADATA.json").read_text(encoding="utf-8"))
    revision = metadata.get("source_revision")
    if (metadata.get("schema") != "mlogent-release-metadata/v1"
            or not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision)
            or metadata.get("knowledge_corpus_version", LEGACY_VERSION) != corpus_version
            or metadata.get("source_worktree_dirty") is not False
            or metadata.get("knowledge_corpus_sha256") != snapshot):
        raise ValueError("release provenance is missing, dirty, or not bound to the reviewed corpus")
    if index is not None:
        with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            if conn.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("SQLite index integrity check failed")
            pin.validate_index(dict(conn.execute("SELECT key,value FROM index_meta")), revision)
    return snapshot, len(records)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1],
                        help="extracted release directory")
    parser.add_argument("--corpus-version", help="reviewed source or release corpus version")
    parser.add_argument("--index", type=Path, help="verify the paired SQLite index generation")
    args = parser.parse_args()
    try:
        digest, count = verify(args.root, args.corpus_version, index=args.index)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(f"PASS: {count} knowledge files match {args.corpus_version} {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
