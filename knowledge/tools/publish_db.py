#!/usr/bin/env python3
"""Validate and publish a staged Knowledge DB while retaining a rollback copy.

The active target is updated through SQLite's Backup API so readers holding a
connection do not require unlink/rename. A validated copy of the current target
is retained beside it before publication begins.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path


def _connect(path: Path, *, readonly: bool = False):
    if readonly:
        return sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
    return sqlite3.connect(str(path))


def _validate_fts_index(path: Path) -> None:
    """Run FTS5's external-content consistency check against an isolated copy.

    FTS5 exposes integrity-check as an INSERT control command, which a read-only
    connection rejects. A SQLite backup gives the check a consistent snapshot
    without opening the candidate database for writes.
    """
    with tempfile.TemporaryDirectory(prefix="mlogent-fts-check-") as directory:
        copy = Path(directory) / "candidate.sqlite3"
        with closing(_connect(path, readonly=True)) as source, closing(_connect(copy)) as target:
            source.backup(target)
            target.commit()
        try:
            with closing(_connect(copy)) as check:
                check.execute("INSERT INTO fts(fts, rank) VALUES('integrity-check', 1)")
                check.commit()
        except sqlite3.Error as exc:
            raise ValueError(f"FTS5 integrity_check failed: {exc}") from exc


def _expected_chunker_version(corpus_version: str | None) -> str:
    """Return the chunker pinned for a reviewed corpus generation."""
    if corpus_version is None:
        # Older runtime indexes predate corpus_version metadata and used v3.
        return "kb-chunker-v3"
    tools = str(Path(__file__).resolve().parents[2] / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import knowledge_corpus

    pin = knowledge_corpus.select(corpus_version)
    settings = dict(pin.index_settings)
    if pin.version == knowledge_corpus.LEGACY_VERSION:
        # B2 freezes corpus inputs; the reviewed #25 runtime re-review uses v4.
        return "kb-chunker-v4"
    try:
        return settings["chunker_version"]
    except KeyError as exc:
        raise ValueError(
            f"reviewed corpus {corpus_version!r} has no pinned chunker_version"
        ) from exc


def validate(path: Path, *, require_runtime_schema: bool = True,
             expected_corpus_version: str | None = None) -> dict:
    if not path.is_file():
        raise ValueError(f"database does not exist: {path}")
    with closing(_connect(path, readonly=True)) as cx:
        tables = {row[0] for row in cx.execute("select name from sqlite_master where type='table'")}
        if not {"chunks", "fts"} <= tables:
            raise ValueError("database is missing chunks or FTS table")
        check = cx.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise ValueError(f"SQLite integrity_check failed: {check}")
        chunks = cx.execute("select count(*) from chunks").fetchone()[0]
        fts = cx.execute("select count(*) from fts").fetchone()[0]
        if chunks != fts:
            raise ValueError(f"FTS row count differs from chunks: {fts} != {chunks}")
    _validate_fts_index(path)
    with closing(_connect(path, readonly=True)) as cx:
        tables = {row[0] for row in cx.execute("select name from sqlite_master where type='table'")}
        columns = {row[1] for row in cx.execute("pragma table_info(chunks)")}
        if require_runtime_schema:
            if not {"vec", "meta_json", "content_hash"} <= columns or "index_meta" not in tables:
                raise ValueError("staged database is missing Knowledge Runtime metadata schema")
            meta = dict(cx.execute("select key,value from index_meta"))
            for key in ("schema_version", "chunker_version", "embedding_model",
                        "embedding_dimensions", "corpus_manifest_sha256", "source_revision",
                        "source_worktree_dirty", "data_record_text_version"):
                if not meta.get(key):
                    raise ValueError(f"index provenance is missing {key}")
            corpus_version = expected_corpus_version or meta.get("corpus_version")
            expected_chunker = _expected_chunker_version(corpus_version)
            if meta["chunker_version"] != expected_chunker:
                corpus = corpus_version or "legacy"
                raise ValueError(
                    f"staged database chunker_version must be '{expected_chunker}' "
                    f"for corpus '{corpus}'"
                )
            if meta["data_record_text_version"] != "record-content-v2":
                raise ValueError(
                    "staged database data_record_text_version must be 'record-content-v2'"
                )
            if meta["source_worktree_dirty"] != "0":
                raise ValueError("refusing to publish an index built from a dirty source worktree")
            try:
                dimensions = int(meta["embedding_dimensions"])
            except (TypeError, ValueError) as exc:
                raise ValueError("embedding_dimensions must be a positive integer") from exc
            if dimensions <= 0:
                raise ValueError("embedding_dimensions must be positive; sparse-only staging is not publishable")
            bad_vectors = cx.execute(
                "select count(*) from chunks "
                "where vec is null or typeof(vec) != 'blob' or length(vec) != ?",
                (dimensions * 4,),
            ).fetchone()[0]
            if bad_vectors:
                raise ValueError(
                    f"{bad_vectors} chunk vectors do not match embedding_dimensions={dimensions}"
                )
            code = cx.execute("select count(*) from chunks where kind='code'").fetchone()[0]
            if code:
                raise ValueError(f"knowledge index contains {code} repository-code chunks")
        else:
            meta = {}
    return {"chunks": chunks, "fts": fts, "schema_version": meta.get("schema_version", "legacy"),
            "provenance": meta}


def _backup(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with closing(_connect(src, readonly=True)) as source, closing(_connect(dst)) as target:
        source.backup(target)
        target.commit()


def _copy_into_open_target(src: Path, dst: Path) -> None:
    with closing(_connect(src, readonly=True)) as source, closing(_connect(dst)) as target:
        source.backup(target)
        target.commit()


def publish(src: Path, dst: Path, *, corpus_version: str | None = None) -> dict:
    tools = str(Path(__file__).resolve().parents[2] / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import kb
    import knowledge_corpus

    version = corpus_version or knowledge_corpus.source_version(kb.ROOT) or knowledge_corpus.LEGACY_VERSION
    pin = knowledge_corpus.select(version)
    revision = kb.validate_corpus_source(pin)
    # Validate a private copy so the exact inspected generation is activated.
    with tempfile.TemporaryDirectory(prefix="mlogent-publish-") as directory:
        prepared = Path(directory) / "staged.sqlite3"
        if src.resolve() == dst.resolve() or not src.is_file():
            raise ValueError("source must be an existing staging database distinct from active")
        _backup(src.resolve(), prepared)
        staged = validate(prepared, expected_corpus_version=version)
        pin.validate_index(staged["provenance"], revision)
        if kb.validate_corpus_source(pin) != revision:
            raise ValueError("source generation changed during publication preparation")
        return _publish_verified(prepared, dst, staged)


def _publish_verified(src: Path, dst: Path, staged: dict) -> dict:
    src, dst = src.resolve(), dst.resolve()
    if src == dst:
        raise ValueError("source staging database and active database must be different paths")
    dst.parent.mkdir(parents=True, exist_ok=True)
    rollback = None
    if dst.exists():
        validate(dst, require_runtime_schema=False)
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        rollback = dst.with_name(f"{dst.name}.rollback-{stamp}-{os.getpid()}.sqlite3")
        _backup(dst, rollback)
        validate(rollback, require_runtime_schema=False)
    try:
        if dst.exists():
            _copy_into_open_target(src, dst)
        else:
            # First installation is built beside the target and renamed only
            # after the copy has passed all validation checks.
            first = dst.with_name(dst.name + ".publishing")
            first.unlink(missing_ok=True)
            _backup(src, first)
            if validate(first) != staged:
                raise ValueError("prepared database provenance changed before installation")
            os.replace(first, dst)
        published = validate(dst)
        if published != staged:
            raise ValueError(f"published database summary differs: {published} != {staged}")
    except BaseException:
        if rollback is not None and rollback.is_file():
            _copy_into_open_target(rollback, dst)
        raise
    return {**published, "rollback": str(rollback) if rollback else None}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("staging", type=Path)
    parser.add_argument("active", type=Path)
    parser.add_argument("--corpus-version", help="explicit reviewed source corpus selection")
    args = parser.parse_args(argv[1:])
    try:
        result = publish(args.staging, args.active, corpus_version=args.corpus_version)
    except Exception as exc:
        print(f"publish failed: {exc}", file=sys.stderr)
        return 1
    print("published %d chunks / %d FTS rows; schema=%s; rollback=%s" %
          (result["chunks"], result["fts"], result["schema_version"], result["rollback"] or "none"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
