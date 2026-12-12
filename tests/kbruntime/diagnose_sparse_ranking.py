#!/usr/bin/env python3
"""Run fixed-pool Sparse ranking cells against a hash-pinned local index."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import cjken  # noqa: E402
import kb  # noqa: E402
import official_terms  # noqa: E402
from sparse_ranking_experiment import rank_candidates  # noqa: E402


POLICIES = ("baseline", "numeric", "bundle", "numeric_bundle")
QUERY_COUNT = 24
CANDIDATE_LIMIT = 40
PAIRED_ABLATION_K = 6


def _normalized_sha256(path: Path) -> str:
    normalized = b"\n".join(path.read_bytes().splitlines()) + b"\n"
    return hashlib.sha256(normalized).hexdigest()


def _load_queries(path: Path, expected_sha256: str) -> list[dict]:
    actual_sha256 = _normalized_sha256(path)
    if actual_sha256 != expected_sha256:
        raise ValueError(f"query-set SHA-256 mismatch: expected {expected_sha256}, got {actual_sha256}")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    if len(rows) != QUERY_COUNT:
        raise ValueError(f"expected {QUERY_COUNT} paired queries, got {len(rows)}")
    if any(not isinstance(row.get("query"), str) or not row["query"].strip() for row in rows):
        raise ValueError("every query row must include non-empty query text")
    return rows


def _expand_query(query: str) -> dict:
    include_turrets = any(term in query for term in ("炮台", "炮塔"))
    terms = official_terms.lookup(query, include_turrets=include_turrets)
    extra_ids = [row["id"] for row in terms
                 if row.get("id") and (row["id"] in query or row.get("zh_CN") in query)]
    expanded, aliases = cjken.expand(" ".join([query, *extra_ids]))
    return {"official_terms": terms, "official_identifier_expansions": extra_ids,
            "cjken_expanded_query": expanded, "cjken_alias_matches": aliases}


def _fixed_candidate_pool(database: Path, query: str) -> tuple[list[dict], dict]:
    query_details = _expand_query(query)
    effective_query = query_details["cjken_expanded_query"]
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        index_metadata = dict(conn.execute("SELECT key,value FROM index_meta"))
        columns = {row[1] for row in conn.execute("PRAGMA table_info(chunks)")}
        required = {"id", "path", "start", "end", "kind", "heading", "text",
                    "meta_json", "content_hash"}
        if not required <= columns:
            raise ValueError("the pinned index lacks required Search metadata columns")
        where, args = kb._scope_clause(None, "knowledge")
        rows = conn.execute(
            "SELECT id,path,start,end,kind,heading,text,vec,meta_json,content_hash "
            "FROM chunks" + where, args).fetchall()
        allowed_ids = {int(row[0]) for row in rows
                       if row[1].startswith(("knowledge/", "00-data/"))}
        sparse = kb._sparse(conn, effective_query, CANDIDATE_LIMIT,
                            allowed_ids=allowed_ids, with_scores=True)

    by_id = {int(row[0]): row for row in rows}
    source_snapshot = "|".join(index_metadata.get(key, "") for key in (
        "source_revision", "corpus_manifest_sha256", "schema_version"))
    candidates = []
    for rank, (candidate_id, weight, bm25_score, effective_score) in enumerate(sparse, 1):
        row = by_id[int(candidate_id)]
        metadata = kb._result_metadata(row)
        candidates.append({
            "candidate_id": int(candidate_id), "document_id": metadata.get("document_id"),
            "path": row[1], "start": int(row[2]), "end": int(row[3]),
            "kind": row[4], "heading": row[5], "text": row[6],
            "content_sha256": metadata.get("content_hash"),
            "game_version": metadata.get("game_version"), "domain": metadata.get("domain"),
            "source_snapshot": source_snapshot, "sparse_rank": rank,
            "sparse_weight": float(weight), "bm25_score": float(bm25_score),
            "bm25_effective_score": float(effective_score),
            "base_score": float(weight) / (60 + rank) * kb._row_weight(row),
        })
    return candidates, {**query_details, "effective_query": effective_query,
                        "fts_query": kb._fts_query(effective_query),
                        "candidate_count": len(candidates)}


def _metrics(details: list[dict]) -> dict:
    result = {}
    for locale in ("en", "zh"):
        rows = [row for row in details if row.get("locale") == locale]
        result[locale] = {
            "query_count": len(rows),
            "hit_at_1": (sum(row["target_rank"] == 1 for row in rows) / len(rows)
                         if rows else None),
            "hit_at_3": (sum(row["target_rank"] is not None and row["target_rank"] <= 3
                             for row in rows) / len(rows) if rows else None),
            "hit_at_6": (sum(row["target_rank"] is not None and row["target_rank"] <= 6
                             for row in rows) / len(rows) if rows else None),
            "mrr": (sum(1 / row["target_rank"] if row["target_rank"] else 0
                        for row in rows) / len(rows) if rows else None),
        }
    return result


def evaluate(database: Path, query_file: Path, *, expected_source_revision: str,
             expected_corpus_sha256: str, expected_index_sha256: str,
             expected_query_sha256: str) -> dict:
    if hashlib.sha256(database.read_bytes()).hexdigest() != expected_index_sha256:
        raise ValueError("index file SHA-256 does not match the expected pinned artifact")
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        metadata = dict(conn.execute("SELECT key,value FROM index_meta"))
        chunk_count = int(conn.execute("SELECT count(*) FROM chunks").fetchone()[0])
        fts_count = int(conn.execute("SELECT count(*) FROM fts").fetchone()[0])
    if metadata.get("source_revision") != expected_source_revision:
        raise ValueError("index source revision differs from the expected pinned revision")
    if metadata.get("corpus_manifest_sha256") != expected_corpus_sha256:
        raise ValueError("index corpus hash differs from the expected canonical-en-v6 corpus")
    if chunk_count != fts_count:
        raise ValueError("chunk and FTS row counts differ")

    query_rows = _load_queries(query_file, expected_query_sha256)
    original_database, original_knowledge_only = kb.DB_PATH, kb.ONLY_KNOWLEDGE
    kb.DB_PATH = database.resolve()
    kb.ONLY_KNOWLEDGE = True
    try:
        cell_rows = {policy: [] for policy in POLICIES}
        timing = {policy: 0.0 for policy in POLICIES}
        response_bytes = {policy: 0 for policy in POLICIES}
        candidate_retrieval_seconds = 0.0
        diagnostics = []
        for query_row in query_rows:
            retrieval_started = time.perf_counter()
            candidates, query_details = _fixed_candidate_pool(database, query_row["query"])
            candidate_retrieval_seconds += time.perf_counter() - retrieval_started
            traces = {}
            for policy in POLICIES:
                started = time.perf_counter()
                selected, trace = rank_candidates(
                    query_details["effective_query"], candidates,
                    k=PAIRED_ABLATION_K, policy=policy)
                timing[policy] += time.perf_counter() - started
                traces[policy] = trace
                target_path = query_row.get("target_path")
                target_rank = next((rank for rank, hit in enumerate(selected, 1)
                                    if target_path and hit.get("path") == target_path), None)
                compact = [{"candidate_id": hit["candidate_id"], "path": hit["path"],
                            "start": hit["start"], "end": hit["end"]} for hit in selected]
                response = [{key: hit.get(key) for key in (
                    "candidate_id", "path", "start", "end", "kind", "heading", "text",
                    "base_score", "content_sha256", "document_id", "game_version", "domain")}
                    for hit in selected]
                response_bytes[policy] += len(
                    json.dumps(response, ensure_ascii=False).encode("utf-8"))
                cell_rows[policy].append({
                    "query_id": query_row.get("sample_id", query_row.get("id")),
                    "pair_id": query_row.get("pair_id"), "locale": query_row.get("locale"),
                    "target_path": target_path, "target_rank": target_rank,
                    "top_k_before": trace["baseline_top_k"],
                    "top_k_after": trace["final_top_k"], "selected": compact,
                    "candidate_diagnostics": trace["candidates"],
                })
            diagnostics.append({
                "query_id": query_row.get("sample_id", query_row.get("id")),
                "pair_id": query_row.get("pair_id"), "locale": query_row.get("locale"),
                "query": query_row["query"], "target_path": query_row.get("target_path"),
                **query_details,
                "candidate_pool": traces["baseline"]["candidates"],
                "top_k_by_policy": {policy: traces[policy]["final_top_k"]
                                    for policy in POLICIES},
            })
    finally:
        kb.DB_PATH = original_database
        kb.ONLY_KNOWLEDGE = original_knowledge_only

    cells = {}
    for policy in POLICIES:
        cells[policy] = {
            "metrics_by_locale": _metrics(cell_rows[policy]),
            "ranking_latency_seconds": round(timing[policy], 6),
            "shared_candidate_retrieval_seconds": round(candidate_retrieval_seconds, 6),
            "estimated_total_latency_seconds": round(
                timing[policy] + candidate_retrieval_seconds, 6),
            "runtime_hit_payload_bytes": response_bytes[policy],
            "details": cell_rows[policy],
        }
    return {
        "schema": "issue75-sparse-ranking-diagnostic/v1",
        "status": "offline_ranking_experiment",
        "pins": {
            "source_revision": expected_source_revision,
            "corpus_sha256": expected_corpus_sha256,
            "index_sha256": expected_index_sha256,
            "query_set_sha256": expected_query_sha256,
            "candidate_limit": CANDIDATE_LIMIT, "paired_ablation_k": PAIRED_ABLATION_K,
            "formal_c2_k": 3, "chunk_count": chunk_count, "fts_row_count": fts_count,
        },
        "remote_mcp_calls": 0,
        "formal_c2_status": "NOT_RUN; this diagnostic does not perform MCP Search or Read",
        "cells": cells, "query_diagnostics": diagnostics,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--queries", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--expected-source-revision", required=True)
    parser.add_argument("--expected-corpus-sha256", required=True)
    parser.add_argument("--expected-index-sha256", required=True)
    parser.add_argument("--expected-query-sha256", required=True)
    args = parser.parse_args(argv)
    report = evaluate(
        args.database, args.queries,
        expected_source_revision=args.expected_source_revision,
        expected_corpus_sha256=args.expected_corpus_sha256,
        expected_index_sha256=args.expected_index_sha256,
        expected_query_sha256=args.expected_query_sha256)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
