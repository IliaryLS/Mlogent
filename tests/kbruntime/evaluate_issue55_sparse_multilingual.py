#!/usr/bin/env python3
"""Evaluate a pinned canonical corpus source with an isolated Sparse-only index."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import kb  # noqa: E402
import knowledge_corpus  # noqa: E402

DATASET = ROOT / "tests" / "kbruntime" / "issue55_multilingual_queries_v1.jsonl"
K = 6
CANDIDATE_LIMIT = 64


def load_samples() -> list[dict]:
    samples = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines()
               if line.strip()]
    if len(samples) != 24 or len({row["sample_id"] for row in samples}) != len(samples):
        raise ValueError("the Issue #55 multilingual sample set must contain 24 unique rows")
    for row in samples:
        if row.get("locale") not in {"en", "zh"}:
            raise ValueError(f"unsupported locale on {row.get('sample_id')}")
        if not (ROOT / row["target_path"]).is_file():
            raise ValueError(f"missing target article: {row['target_path']}")
    pairs = defaultdict(dict)
    for row in samples:
        pairs[row["pair_id"]][row["locale"]] = row["target_path"]
    if (len(pairs) != 12 or any(set(pair) != {"en", "zh"} or len(set(pair.values())) != 1
                                for pair in pairs.values())):
        raise ValueError("each of the 12 query pairs must share one target in English and Chinese")
    return samples


def _source_rows() -> list[tuple]:
    rows: list[tuple] = []
    seen: set[str] = set()
    metadata = kb._corpus_metadata()
    for path, kind in kb._corpus():
        try:
            raw = path.read_bytes()
            source_hash = hashlib.sha256(raw).hexdigest()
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
        for chunk in kb._section_chunks(text, rel, kind):
            norm = re.sub(r"\s+", "", chunk["text"])
            if len(norm) < 24 or norm in seen:
                continue
            seen.add(norm)
            rows.append((chunk["path"], chunk["start"], chunk["end"], chunk["kind"],
                         chunk["heading"], chunk["text"],
                         json.dumps(doc_meta, ensure_ascii=False), source_hash))

    for rel, summary in kb._data_summaries():
        for chunk in kb._section_chunks(summary, rel, "data"):
            norm = re.sub(r"\s+", "", chunk["text"])
            if len(norm) < 24 or norm in seen:
                continue
            seen.add(norm)
            record_text, metadata_text = kb._data_summary_index_fields(chunk)
            if not record_text.strip():
                continue
            source = kb.KNOWLEDGE_DIR / rel
            try:
                source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            except OSError:
                source_hash = ""
            data_meta = kb._metadata_for(source, "knowledge/" + rel, source_hash, metadata)
            rows.append(("knowledge/" + chunk["path"], chunk["start"], chunk["end"],
                         "data", metadata_text, record_text,
                         json.dumps(data_meta, ensure_ascii=False), source_hash))
    if not rows:
        raise ValueError("the candidate source produced no Sparse chunks")
    return rows


def build_sparse_index(database: Path) -> int:
    """Build the runtime chunk/FTS schema without embedding vectors or side effects."""
    database.parent.mkdir(parents=True, exist_ok=True)
    if database.resolve() == kb.DB_PATH.resolve():
        raise ValueError("refusing to build over the configured runtime index")
    rows = _source_rows()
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


def sparse_path_search(database: Path, query: str) -> list[dict]:
    """Apply the runtime Sparse kernel and its file/record grouping rules."""
    with closing(sqlite3.connect(database)) as conn:
        rows = conn.execute(
            "SELECT id,path,start,end,kind,heading,text,vec,meta_json,content_hash FROM chunks "
            "WHERE path LIKE 'knowledge/%' OR path LIKE '00-data/%'").fetchall()
        by_id = {row[0]: row for row in rows}
        ranked = kb._sparse(conn, query, CANDIDATE_LIMIT, allowed_ids=set(by_id))
        groups = {}
        for rank, (chunk_id, weight) in enumerate(ranked):
            row = by_id.get(chunk_id)
            if row is None:
                continue
            score = weight / (60 + rank) * kb._row_weight(row)
            path_key = row[1]
            if row[4] == "evidence":
                try:
                    document_id = json.loads(row[8]).get("document_id")
                except (TypeError, ValueError, AttributeError):
                    document_id = None
                if document_id:
                    path_key += "#" + str(document_id)
            group_key = (path_key, chunk_id if row[4] == "data" else None)
            groups.setdefault(group_key, []).append((score, row))
        ranked_groups = []
        for path_key, items in groups.items():
            items.sort(key=lambda item: -item[0])
            ranked_groups.append((items[0][0], path_key, items))
        ranked_groups.sort(key=lambda item: -item[0])
        results = []
        for score, _path_key, items in ranked_groups[:K]:
            top = [row for _score, row in items[:3]]
            results.append({
                "path": top[0][1],
                "start": min(row[2] for row in top),
                "end": max(row[3] for row in top),
                "score": round(score, 6),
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


def evaluate(corpus_version: str | None = None) -> dict:
    corpus_version = corpus_version or knowledge_corpus.source_version(ROOT)
    if corpus_version is None:
        raise ValueError("the source tree has no reviewed corpus version")
    pin = knowledge_corpus.select(corpus_version)
    pin_check_started = time.perf_counter()
    revision = knowledge_corpus.clean_revision(ROOT)
    records = kb.corpus_records(ROOT)
    corpus_sha256 = pin.validate(records)
    pin.validate_retrieval_inputs(ROOT)
    samples = load_samples()
    pin_check_seconds = time.perf_counter() - pin_check_started
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="issue55-sparse-") as temp:
        database = Path(temp) / "candidate-sparse.sqlite3"
        chunk_count = build_sparse_index(database)
        build_seconds = time.perf_counter() - started
        database_bytes = database.stat().st_size
        kb.DEDUPE_FILE = True
        kb.ASCII_BOOST = False
        kb.KNOWLEDGE_BOOST = 1.0
        by_id = {}
        measurements = {}
        search_started = time.perf_counter()
        for row in samples:
            query_started = time.perf_counter()
            results = sparse_path_search(database, row["query"])
            query_seconds = time.perf_counter() - query_started
            by_id[row["sample_id"]] = [
                {"rank": rank, "path": hit.get("path"),
                 "line_range": {"start": hit.get("start"), "end": hit.get("end")},
                 "score": hit.get("score")}
                for rank, hit in enumerate(results, 1)]
            response_bytes = len(json.dumps(
                by_id[row["sample_id"]], ensure_ascii=False,
                separators=(",", ":")).encode("utf-8"))
            measurements[row["sample_id"]] = {
                "query_utf8_bytes": len(row["query"].encode("utf-8")),
                "sparse_results_json_utf8_bytes": response_bytes,
                "query_latency_ms": round(query_seconds * 1000, 3),
            }
        search_seconds = time.perf_counter() - search_started
        by_locale = {locale: _metric([r for r in samples if r["locale"] == locale],
                                     by_id, measurements)
                     for locale in ("en", "zh")}
        pairs = defaultdict(dict)
        for row in samples:
            target = row["target_path"]
            pairs[row["pair_id"]][row["locale"]] = any(
                item["path"] == target for item in by_id[row["sample_id"]])
        paired_both_hit = sum(result.get("en", False) and result.get("zh", False)
                              for result in pairs.values())
        return {
            "schema": "issue55-sparse-multilingual-evaluation/v1",
            "corpus_version": pin.version,
            "corpus_file_count": pin.count,
            "corpus_sha256": corpus_sha256,
            "retrieval_input_sha256": pin.retrieval_sha256,
            "source_revision": revision,
            "dataset": DATASET.relative_to(ROOT).as_posix(),
            "dataset_sha256": hashlib.sha256(DATASET.read_bytes()).hexdigest(),
            "retrieval": {"engine": "Sparse", "tokenizer": "SQLite FTS5 trigram",
                          "kernel": "tools/kb.py:_fts_query + _sparse + _row_weight",
                          "controlled_alias_expansion": "disabled",
                          "ascii_identifier_boost": False, "file_deduplication": True,
                          "reranking": False, "k": K,
                          "candidate_limit": CANDIDATE_LIMIT},
            "isolated_index": {"chunk_count": chunk_count, "vector_blobs_written": False,
                               "profile": "fts-only; no index_meta or release admission"},
            "resource_budget": {"processes": 1, "queries": len(samples),
                                "parallel_queries": False,
                                "max_candidates_per_query": CANDIDATE_LIMIT,
                                "dense_model_or_network": False,
                                "index_storage": "temporary SQLite file; deleted after evaluation"},
            "size_bytes": {
                "corpus_source_files": len(records),
                "corpus_source_total": sum((ROOT / rel).stat().st_size for rel, _sha in records),
                "temporary_sqlite_index": database_bytes,
                "queries_utf8_total": sum(m["query_utf8_bytes"] for m in measurements.values()),
                "sparse_results_json_utf8_total": sum(
                    m["sparse_results_json_utf8_bytes"] for m in measurements.values()),
            },
            "timing_seconds": {"pin_and_dataset_validation": round(pin_check_seconds, 3),
                               "temporary_index_build": round(build_seconds, 3),
                               "queries_total": round(search_seconds, 3),
                               "mean_query_latency_ms": round(
                                   sum(m["query_latency_ms"] for m in measurements.values())
                                   / len(measurements), 3),
                               "p95_query_latency_ms": sorted(
                                   m["query_latency_ms"] for m in measurements.values())[
                                       max(0, (95 * len(measurements) + 99) // 100 - 1)]},
            "per_locale": by_locale,
            "paired_hit_at_6": {"pair_count": len(pairs),
                                "both_en_and_zh_hit_count": paired_both_hit,
                                "both_hit_rate": paired_both_hit / len(pairs)},
            "limitations": [
                "Path hit is an offline retrieval coverage measure, not a correctness judgment.",
                "Read-page identity and answer support were not evaluated.",
                "This FTS-only database bypasses no runtime gate; the evaluator calls the Sparse kernel directly because full canonical index admission requires the pinned dense settings.",
                "The temporary FTS database has no vectors and is not a runtime, release, or production index.",
                "Result-byte figures serialize evaluator top-K path/range rows, not an MCP response envelope or Read payload.",
                "Controlled multilingual aliases are disabled; this measures the currently integrated Sparse baseline.",
            ],
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-version",
                        help="reviewed corpus version (default: knowledge/CORPUS-VERSION)")
    parser.add_argument("--output", type=Path, help="optional JSON report path")
    args = parser.parse_args()
    report = json.dumps(evaluate(args.corpus_version), ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
    else:
        sys.stdout.write(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
