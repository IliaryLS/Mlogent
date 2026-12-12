#!/usr/bin/env python3
"""Run isolated, paired Sparse retrieval ablations for Issue #55 multilingual queries.

The default paired matrix keeps the runtime kernel fixed and changes one axis
at a time: v5/v6 corpora with chunker v3, then v6 with chunker v4. All cells
return independent chunks as the live Search path does. Nothing is admitted to
the runtime index or release corpus.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from contextlib import closing, contextmanager
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import kb  # noqa: E402
import knowledge_corpus  # noqa: E402

DATASET = ROOT / "tests" / "kbruntime" / "issue55_multilingual_queries_v1.jsonl"
V5_SOURCE_REVISION = "56d2c72f2cac8015f741df236303113e1bbf7fe5"
K = 6
CANDIDATE_LIMIT = kb.CANDIDATES
CHUNKERS = ("kb-chunker-v3", "kb-chunker-v4")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _git(*args: str) -> str:
    return subprocess.check_output(["git", "-C", str(ROOT), *args]).decode("utf-8").strip()


def load_samples(source_root: Path = ROOT) -> list[dict]:
    samples = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines()
               if line.strip()]
    if len(samples) != 24 or len({row["sample_id"] for row in samples}) != 24:
        raise ValueError("the Issue #55 multilingual sample set must contain 24 unique rows")
    for row in samples:
        if row.get("locale") not in {"en", "zh"}:
            raise ValueError(f"unsupported locale on {row.get('sample_id')}")
        if not (source_root / row["target_path"]).is_file():
            raise ValueError(f"missing target article in selected corpus: {row['target_path']}")
    pairs = defaultdict(dict)
    for row in samples:
        pairs[row["pair_id"]][row["locale"]] = row["target_path"]
    if (len(pairs) != 12 or any(set(pair) != {"en", "zh"} or len(set(pair.values())) != 1
                                for pair in pairs.values())):
        raise ValueError("each of the 12 query pairs must share one target in English and Chinese")
    return samples


@contextmanager
def _using_source_root(source_root: Path):
    names = ("ROOT", "KNOWLEDGE_DIR", "DATA_DIR", "KNOWLEDGE_TOOLS_DIR",
             "_CORPUS_META_CACHE")
    previous = {name: getattr(kb, name) for name in names}
    kb.ROOT = source_root
    kb.KNOWLEDGE_DIR = source_root / "knowledge"
    kb.DATA_DIR = kb.KNOWLEDGE_DIR / "00-data"
    kb.KNOWLEDGE_TOOLS_DIR = kb.KNOWLEDGE_DIR / "tools"
    kb._CORPUS_META_CACHE = None
    try:
        yield
    finally:
        for name, value in previous.items():
            setattr(kb, name, value)


def _archive_revision(revision: str, destination: Path) -> Path:
    """Materialize only the reviewed corpus inputs from an immutable Git revision."""
    tree_paths = set(_git("ls-tree", "-r", "--name-only", revision).splitlines())
    corpus_docs = [path for path in kb.DOC_FILES if path in tree_paths]
    archive_paths = ["knowledge"]
    if any(path.startswith("data/game/") for path in tree_paths):
        archive_paths.append("data/game")
    if "RELEASE-METADATA.json" in tree_paths:
        archive_paths.append("RELEASE-METADATA.json")
    archive_paths.extend(path for path in corpus_docs if not path.startswith("knowledge/"))
    archive = subprocess.check_output(
        ["git", "-C", str(ROOT), "archive", "--format=tar", revision, *archive_paths])
    destination.mkdir(parents=True, exist_ok=True)
    root_resolved = destination.resolve()
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as bundle:
        for member in bundle.getmembers():
            target = (destination / member.name).resolve()
            if target != root_resolved and root_resolved not in target.parents:
                raise ValueError("Git archive contained an unsafe path")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = bundle.extractfile(member)
            if source is None:
                raise ValueError("Git archive omitted a corpus file")
            with target.open("wb") as output:
                output.write(source.read())
    return destination


def _source_rows(chunker_version: str) -> list[tuple]:
    rows: list[tuple] = []
    seen: set[str] = set()
    metadata = kb._corpus_metadata()
    for path, kind in kb._corpus():
        try:
            raw = path.read_bytes()
            source_hash = _sha(raw)
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            continue
        rel = kb._rel(path)
        doc_meta = kb._metadata_for(path, rel, source_hash, metadata)
        if path.suffix.lower() == ".jsonl":
            for line_no, line in enumerate(text.splitlines(), 1):
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict) or record.get("verdict") in ("❌", "excluded"):
                    continue
                claim_text = "\n".join(str(record.get(key, "")) for key in
                                        ("claim", "expect", "how", "evidence") if record.get(key))
                if len(re.sub(r"\s+", "", claim_text)) < 24:
                    continue
                row_meta = dict(doc_meta)
                row_meta.update({"document_id": record.get("id"),
                                 "domain": record.get("area", "evidence"),
                                 "status": "validated" if str(record.get("verdict", "")).startswith("✅")
                                 else "unverified",
                                 "confidence": record.get("conf", "U"),
                                 "game_version": record.get("ver", []),
                                 "source": record.get("src", []),
                                 "verdict": record.get("verdict")})
                rows.append((rel, line_no, line_no, "evidence", record.get("id", ""),
                             claim_text, json.dumps(row_meta, ensure_ascii=False), source_hash))
            continue
        for chunk in kb._section_chunks(text, rel, kind,
                                       chunker_version=chunker_version):
            norm = re.sub(r"\s+", "", chunk["text"])
            if len(norm) < 24 or norm in seen:
                continue
            seen.add(norm)
            rows.append((chunk["path"], chunk["start"], chunk["end"], chunk["kind"],
                         chunk["heading"], chunk["text"],
                         json.dumps(doc_meta, ensure_ascii=False), source_hash))

    for rel, summary in kb._data_summaries():
        for chunk in kb._section_chunks(summary, rel, "data",
                                       chunker_version=chunker_version):
            norm = re.sub(r"\s+", "", chunk["text"])
            if len(norm) < 24 or norm in seen:
                continue
            seen.add(norm)
            record_text, metadata_text = kb._data_summary_index_fields(chunk)
            if not record_text.strip():
                continue
            source = kb.KNOWLEDGE_DIR / rel
            try:
                source_hash = _sha(source.read_bytes())
            except OSError:
                source_hash = ""
            data_meta = kb._metadata_for(source, "knowledge/" + rel, source_hash, metadata)
            rows.append(("knowledge/" + chunk["path"], chunk["start"], chunk["end"],
                         "data", metadata_text, record_text,
                         json.dumps(data_meta, ensure_ascii=False), source_hash))
    if not rows:
        raise ValueError("the candidate source produced no Sparse chunks")
    return rows


def build_sparse_index(database: Path, chunker_version: str) -> int:
    """Build the runtime chunk/FTS schema without embedding vectors or side effects."""
    database.parent.mkdir(parents=True, exist_ok=True)
    if database.resolve() == kb.DB_PATH.resolve():
        raise ValueError("refusing to build over the configured runtime index")
    rows = _source_rows(chunker_version)
    with closing(sqlite3.connect(database)) as conn:
        conn.executescript(
            """CREATE TABLE chunks(
                   id INTEGER PRIMARY KEY, path TEXT, start INTEGER, end INTEGER,
                   kind TEXT, heading TEXT, text TEXT, vec BLOB,
                   meta_json TEXT NOT NULL DEFAULT '{}', content_hash TEXT NOT NULL);
               CREATE VIRTUAL TABLE fts USING fts5(
                   text, heading, path, content='chunks', content_rowid='id',
                   tokenize='trigram');""")
        conn.executemany(
            "INSERT INTO chunks(path,start,end,kind,heading,text,vec,meta_json,content_hash) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            [(row[0], row[1], row[2], row[3], row[4], row[5], None, row[6], row[7])
             for row in rows])
        conn.execute("INSERT INTO fts(rowid,text,heading,path) "
                     "SELECT id,text,heading,path FROM chunks")
        conn.commit()
        return conn.execute("SELECT count(*) FROM chunks").fetchone()[0]


def _record_selector(row) -> str | None:
    match = re.search(r"(?<![A-Za-z0-9_.-])(id|name)=([A-Za-z0-9_.-]{1,128})",
                      str(row[5]) + "\n" + str(row[6]))
    return f"{match.group(1)}={match.group(2)}" if match else None


def sparse_path_search(database: Path, query: str, *, group_mode: str = "independent_chunks") -> list[dict]:
    """Run the live Sparse query/rank kernel and return independent chunks by default."""
    if group_mode not in {"independent_chunks", "per_file_diagnostic"}:
        raise ValueError("unsupported group mode")
    expanded_query = query
    boost_queries = []
    if kb.cjken is not None:
        boost_queries = [terms for _phrase, terms in kb.cjken.conjunctive_matches(query)]
        expanded_query = kb.cjken.expand(query)[0]
    with closing(sqlite3.connect(database)) as conn:
        rows = conn.execute(
            "SELECT id,path,start,end,kind,heading,text,vec,meta_json,content_hash FROM chunks "
            "WHERE path LIKE 'knowledge/%' OR path LIKE '00-data/%'").fetchall()
        by_id = {row[0]: row for row in rows}
        ranked = kb._sparse(conn, expanded_query, CANDIDATE_LIMIT,
                            allowed_ids=set(by_id), boost_queries=boost_queries)
        scored = []
        for rank0, (chunk_id, weight) in enumerate(ranked):
            row = by_id.get(chunk_id)
            if row is None:
                continue
            score = weight / (60 + rank0) * kb._row_weight(row)
            scored.append((score, rank0, row))
        scored.sort(key=lambda item: -item[0])
        if group_mode == "per_file_diagnostic":
            grouped = {}
            for score, rank0, row in scored:
                path_key = row[1]
                if row[4] == "evidence":
                    try:
                        doc_id = json.loads(row[8]).get("document_id")
                    except (TypeError, ValueError, AttributeError):
                        doc_id = None
                    if doc_id:
                        path_key += "#" + str(doc_id)
                key = (path_key, row[0] if row[4] == "data" else None)
                grouped.setdefault(key, []).append((score, rank0, row))
            scored = [max(items, key=lambda item: item[0]) for items in grouped.values()]
            scored.sort(key=lambda item: -item[0])
        results = []
        for rank, (score, rank0, row) in enumerate(scored[:K], 1):
            try:
                metadata = json.loads(row[8])
            except (TypeError, ValueError):
                metadata = {}
            results.append({
                "rank": rank,
                "sparse_rank": rank0 + 1,
                "path": row[1],
                "line_range": {"start": row[2], "end": row[3], "unit": "source_line"},
                "selector": _record_selector(row),
                "document_id": metadata.get("document_id"),
                "content_sha256": row[9],
                "score": round(score, 8),
            })
        return results


def _metric(samples: list[dict], by_id: dict[str, list[dict]],
            measurements: dict[str, dict]) -> dict:
    ranks = []
    details = []
    for row in samples:
        candidates = by_id[row["sample_id"]]
        rank = next((i + 1 for i, item in enumerate(candidates)
                     if item["path"] == row["target_path"]), None)
        ranks.append(rank)
        details.append({"sample_id": row["sample_id"], "pair_id": row["pair_id"],
                        "locale": row["locale"], "target_path": row["target_path"],
                        "target_rank_at_6": rank, "hit_at_1": rank == 1,
                        "hit_at_3": rank is not None and rank <= 3,
                        "hit_at_6": rank is not None,
                        "top6": candidates,
                        **measurements[row["sample_id"]]})
    n = len(samples)
    return {"sample_count": n,
            "hit_at_1": sum(rank == 1 for rank in ranks) / n,
            "hit_at_3": sum(rank is not None and rank <= 3 for rank in ranks) / n,
            "hit_at_6": sum(rank is not None for rank in ranks) / n,
            "mrr": sum(1 / rank if rank else 0.0 for rank in ranks) / n,
            "details": details}


def _evaluate_source(*, source_root: Path, source_revision: str,
                     source_worktree_dirty: bool, corpus_version: str,
                     chunker_version: str, group_mode: str) -> dict:
    pin = knowledge_corpus.select(corpus_version)
    started_pin = time.perf_counter()
    with _using_source_root(source_root):
        if knowledge_corpus.source_version(source_root) != corpus_version:
            raise ValueError("selected source tree marker does not match the requested corpus version")
        records = kb.corpus_records(source_root)
        corpus_sha256 = pin.validate(records)
        pin.validate_retrieval_inputs(source_root)
        samples = load_samples(source_root)
        pin_seconds = time.perf_counter() - started_pin
        started_build = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="issue55-sparse-") as temp:
            database = Path(temp) / "candidate-sparse.sqlite3"
            chunk_count = build_sparse_index(database, chunker_version)
            build_seconds = time.perf_counter() - started_build
            database_bytes = database.stat().st_size
            database_sha256 = _sha(database.read_bytes())
            by_id: dict[str, list[dict]] = {}
            measurements = {}
            search_started = time.perf_counter()
            for row in samples:
                query_started = time.perf_counter()
                results = sparse_path_search(database, row["query"], group_mode=group_mode)
                query_seconds = time.perf_counter() - query_started
                by_id[row["sample_id"]] = results
                response_bytes = len(json.dumps(results, ensure_ascii=False,
                                                separators=(",", ":")).encode("utf-8"))
                measurements[row["sample_id"]] = {
                    "query_utf8_bytes": len(row["query"].encode("utf-8")),
                    "sparse_results_json_utf8_bytes": response_bytes,
                    "query_latency_ms": round(query_seconds * 1000, 3),
                }
            search_seconds = time.perf_counter() - search_started
            by_locale = {locale: _metric([row for row in samples if row["locale"] == locale],
                                         by_id, measurements)
                         for locale in ("en", "zh")}
            pairs = defaultdict(dict)
            for row in samples:
                path = row["target_path"]
                pairs[row["pair_id"]][row["locale"]] = any(
                    hit["path"] == path for hit in by_id[row["sample_id"]])
            paired_both_hit = sum(pair.get("en", False) and pair.get("zh", False)
                                  for pair in pairs.values())
            return {
                "corpus_version": pin.version,
                "corpus_file_count": pin.count,
                "corpus_sha256": corpus_sha256,
                "retrieval_input_sha256": pin.retrieval_sha256,
                "source_revision": source_revision,
                "source_worktree_dirty": source_worktree_dirty,
                "chunker_version": chunker_version,
                "index_admission": "non_admitted_isolated_experiment",
                "dataset": DATASET.relative_to(ROOT).as_posix(),
                "dataset_sha256": _sha(DATASET.read_bytes()),
                "runtime_kernel": {
                    "implementation": "tools/kb.py:_fts_query + _sparse + _row_weight",
                    "retrieval_mode": "Sparse",
                    "tokenizer": "SQLite FTS5 trigram",
                    "query_expansion": "cjken.expand and conjunctive_matches as enabled in the runtime",
                    "ascii_identifier_boost": kb.ASCII_BOOST,
                    "knowledge_path_weight": kb.KNOWLEDGE_BOOST,
                    "candidate_limit": CANDIDATE_LIMIT,
                    "reranking": False,
                    "result_group_mode": group_mode,
                    "k": K,
                },
                "isolated_index": {"chunk_count": chunk_count,
                                   "vector_blobs_written": False,
                                   "sha256": database_sha256,
                                   "size_bytes": database_bytes,
                                   "profile": "temporary FTS-only; no index_meta or release admission"},
                "resource_budget": {"processes": 1, "queries": len(samples),
                                    "parallel_queries": False,
                                    "max_candidates_per_query": CANDIDATE_LIMIT,
                                    "dense_model_or_network": False,
                                    "index_storage": "temporary SQLite file; deleted after cell"},
                "source_sizes": {"corpus_source_file_count": len(records),
                                 "corpus_source_bytes": sum((source_root / path).stat().st_size
                                                             for path, _digest in records)},
                "timing_seconds": {"pin_and_dataset_validation": round(pin_seconds, 3),
                                   "temporary_index_build": round(build_seconds, 3),
                                   "queries_total": round(search_seconds, 3),
                                   "mean_query_latency_ms": round(
                                       sum(item["query_latency_ms"] for item in measurements.values())
                                       / len(measurements), 3),
                                   "p95_query_latency_ms": sorted(
                                       item["query_latency_ms"] for item in measurements.values())[
                                           max(0, (95 * len(measurements) + 99) // 100 - 1)]},
                "per_locale": by_locale,
                "paired_hit_at_6": {"pair_count": len(pairs),
                                    "both_en_and_zh_hit_count": paired_both_hit,
                                    "both_hit_rate": paired_both_hit / len(pairs)},
            }


def _source_revision_for_root(source_root: Path) -> tuple[str, bool]:
    revision = _git("rev-parse", "HEAD")
    dirty = bool(_git("status", "--porcelain"))
    return revision, dirty


def _run_cell(*, corpus_version: str, source_revision: str | None,
              chunker_version: str, group_mode: str) -> dict:
    if source_revision is None:
        root = ROOT
        actual_revision, dirty = _source_revision_for_root(root)
    else:
        actual_revision, dirty = source_revision, False
        with tempfile.TemporaryDirectory(prefix="issue55-corpus-revision-") as temp:
            root = _archive_revision(source_revision, Path(temp) / "source")
            return _evaluate_source(source_root=root, source_revision=actual_revision,
                                    source_worktree_dirty=dirty, corpus_version=corpus_version,
                                    chunker_version=chunker_version, group_mode=group_mode)
    return _evaluate_source(source_root=root, source_revision=actual_revision,
                            source_worktree_dirty=dirty, corpus_version=corpus_version,
                            chunker_version=chunker_version, group_mode=group_mode)


def _delta(before: dict, after: dict) -> dict:
    metrics = ("hit_at_1", "hit_at_3", "hit_at_6", "mrr")
    return {locale: {key: round(after["per_locale"][locale][key]
                               - before["per_locale"][locale][key], 6)
                     for key in metrics}
            for locale in ("en", "zh")}


def evaluate_paired_ablation() -> dict:
    """Matched cells: v5/v6 under v3 isolate corpus delta; v6 v3/v4 isolates chunker delta."""
    settings = {"result_group_mode": "independent_chunks",
                "runtime_kernel_revision": _git("rev-parse", "HEAD"),
                "runtime_worktree_dirty": bool(_git("status", "--porcelain")),
                "query_set_sha256": _sha(DATASET.read_bytes()),
                "search_k": K, "candidate_limit": CANDIDATE_LIMIT,
                "ascii_identifier_boost": kb.ASCII_BOOST,
                "knowledge_path_weight": kb.KNOWLEDGE_BOOST,
                "reranking": False,
                "cjk_expansion": kb.cjken is not None}
    cells = [
        _run_cell(corpus_version="canonical-en-v5", source_revision=V5_SOURCE_REVISION,
                  chunker_version="kb-chunker-v3", group_mode="independent_chunks"),
        _run_cell(corpus_version="canonical-en-v6", source_revision=None,
                  chunker_version="kb-chunker-v3", group_mode="independent_chunks"),
        _run_cell(corpus_version="canonical-en-v6", source_revision=None,
                  chunker_version="kb-chunker-v4", group_mode="independent_chunks"),
    ]
    by_key = {(cell["corpus_version"], cell["chunker_version"]): cell for cell in cells}
    v5_v3 = by_key[("canonical-en-v5", "kb-chunker-v3")]
    v6_v3 = by_key[("canonical-en-v6", "kb-chunker-v3")]
    v6_v4 = by_key[("canonical-en-v6", "kb-chunker-v4")]
    return {
        "schema": "issue55-sparse-multilingual-paired-ablation/v2",
        "experiment_role": "non_admitted_development_evaluation",
        "evaluation_role": "Calibration_only",
        "validation_used": False,
        "source_first_manifest_not_applicable": True,
        "paired_settings": settings,
        "cells": cells,
        "matched_deltas": {
            "corpus_version_delta_at_chunker_v3": {
                "comparison": "canonical-en-v6 / kb-chunker-v3 minus canonical-en-v5 / kb-chunker-v3",
                "by_locale": _delta(v5_v3, v6_v3),
                "interpretation": "The corpus versions differ in translation and reviewed technical corrections; this is a corpus-version delta, not a translation-only causal effect.",
            },
            "chunker_delta_on_canonical_en_v6": {
                "comparison": "canonical-en-v6 / kb-chunker-v4 minus canonical-en-v6 / kb-chunker-v3",
                "by_locale": _delta(v6_v3, v6_v4),
                "interpretation": "Only chunker version changes; runtime kernel and result grouping are fixed.",
            },
        },
        "limitations": [
            "Path hit measures retrieval coverage only, not answer correctness or semantic entailment.",
            "The isolated FTS-only indexes do not test vector completeness, MCP Read, or final-answer quality.",
            "The v5/v6 comparison does not separate translation from the reviewed content corrections in v6.",
            "All cells are non-admitted temporary indexes and do not modify production or release infrastructure.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paired-ablation", action="store_true",
                        help="run the matched v5/v6 and v6 chunker matrix")
    parser.add_argument("--corpus-version",
                        help="single-cell reviewed corpus version (defaults to current source marker)")
    parser.add_argument("--source-revision",
                        help="materialize a historical source revision for a single-cell run")
    parser.add_argument("--chunker-version", choices=CHUNKERS,
                        help="explicit chunker pin for a single-cell experiment")
    parser.add_argument("--group-mode", choices=("independent_chunks", "per_file_diagnostic"),
                        default="independent_chunks")
    parser.add_argument("--output", type=Path, help="optional sanitized JSON report path")
    args = parser.parse_args()
    if args.paired_ablation and (args.corpus_version or args.source_revision or args.chunker_version):
        parser.error("--paired-ablation owns its three corpus/chunker cells")
    if args.paired_ablation:
        report = evaluate_paired_ablation()
    else:
        version = args.corpus_version or knowledge_corpus.source_version(ROOT)
        if not version:
            parser.error("the current source tree has no reviewed corpus version")
        chunker = args.chunker_version or dict(knowledge_corpus.select(version).index_settings).get(
            "chunker_version")
        if chunker not in CHUNKERS:
            parser.error("single-cell experiments require an explicit reviewed chunker version")
        source_revision = args.source_revision
        if version == "canonical-en-v5" and source_revision is None:
            source_revision = V5_SOURCE_REVISION
        report = _run_cell(corpus_version=version, source_revision=source_revision,
                           chunker_version=chunker, group_mode=args.group_mode)
    if "schema" not in report:
        report = {"schema": "issue55-sparse-multilingual-cell/v2",
                  "experiment_role": "non_admitted_development_evaluation",
                  "evaluation_role": "Calibration_only", "validation_used": False,
                  "paired_settings": report["runtime_kernel"], "cells": [report],
                  "limitations": ["Path hit measures retrieval coverage only.",
                                  "The isolated FTS-only index does not test vector completeness, MCP Read, or final-answer quality.",
                                  "The index is non-admitted and not used by production."]}
    report["command"] = ["python", "tests/kbruntime/evaluate_issue55_sparse_multilingual.py",
                         *(sys.argv[1:])]
    output = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
