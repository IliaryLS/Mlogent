#!/usr/bin/env python3
"""Compare controlled Chinese-English aliases on frozen B2 Calibration only."""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests" / "kbruntime"))

import cjken  # noqa: E402
import kb  # noqa: E402
import evaluate_knowledge  # noqa: E402
import run_mcp_remote_acceptance as remote  # noqa: E402
import run_knowledge_quality_b2 as b2  # noqa: E402


_RETRIEVAL_STRATEGIES = (
    "baseline_no_reviewed_aliases",
    "controlled_aliases_only",
    "aliases_with_bm25_boost",
)


def _set_retrieval_strategy(strategy: str, terms, conjunctions) -> None:
    if strategy not in _RETRIEVAL_STRATEGIES:
        raise ValueError("unknown Sparse evaluation strategy")
    cjken._CONTROLLED_TERMS = () if strategy == _RETRIEVAL_STRATEGIES[0] else terms
    cjken._CONTROLLED_CONJUNCTIONS = (
        conjunctions if strategy == "aliases_with_bm25_boost" else ())


def _index_metadata(database: Path) -> dict[str, str]:
    uri = database.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        return dict(conn.execute("SELECT key, value FROM index_meta"))


def _metrics(rows: list[dict]) -> tuple[dict, list[dict]]:
    details = []
    for row in rows:
        hits = kb._search_unlocked(row["query"], k=6, scope="knowledge", mode="sparse")
        paths = [hit.get("path") for hit in hits if isinstance(hit.get("path"), str)]
        targets = set(row.get("evidence_paths") or [])
        rank = next((index + 1 for index, path in enumerate(paths) if path in targets), None)
        details.append({"id": row["id"], "label": row["label"], "paths": paths,
                        "targets": targets, "rank": rank})

    target_rows = [row for row in details if row["targets"]]
    result = {"row_count": len(details), "target_row_count": len(target_rows),
              "no_target_row_count": len(details) - len(target_rows)}
    for k in (1, 3, 6):
        result[f"hit_at_{k}"] = (
            sum(bool(set(row["paths"][:k]) & row["targets"]) for row in target_rows)
            / len(target_rows) if target_rows else None)
        result[f"precision_at_{k}"] = (
            sum(len(set(row["paths"][:k]) & row["targets"]) / k for row in target_rows)
            / len(target_rows) if target_rows else None)
        result[f"recall_at_{k}"] = (
            sum(len(set(row["paths"][:k]) & row["targets"]) / len(row["targets"])
                for row in target_rows) / len(target_rows) if target_rows else None)
    result["mrr"] = (
        sum(1 / row["rank"] if row["rank"] else 0 for row in target_rows)
        / len(target_rows) if target_rows else None)
    result["retrieved_path_candidates_at_6"] = sum(len(row["paths"][:6]) for row in details)
    result["unmatched_path_candidates_at_6"] = sum(
        sum(path not in row["targets"] for path in row["paths"][:6]) for row in details)
    candidate_count = result["retrieved_path_candidates_at_6"]
    result["unmatched_candidate_rate_at_6"] = (
        result["unmatched_path_candidates_at_6"] / candidate_count if candidate_count else None)
    result["no_target_rows_with_hits"] = [
        row["id"] for row in details if not row["targets"] and row["paths"]]
    result["per_label"] = {}
    for label in ("answerable", "unsupported", "ambiguous"):
        group = [row for row in target_rows if row["label"] == label]
        result["per_label"][label] = {
            "target_row_count": len(group),
            "hit_at_6": (sum(bool(set(row["paths"][:6]) & row["targets"])
                              for row in group) / len(group) if group else None),
            "recall_at_6": (sum(len(set(row["paths"][:6]) & row["targets"])
                                / len(row["targets"]) for row in group) / len(group)
                            if group else None),
        }
    return result, details


def _calibration_only(database: Path, rows: list[dict], strategy: str) -> tuple[dict, list[dict]]:
    old_terms = cjken._CONTROLLED_TERMS
    old_conjunctions = cjken._CONTROLLED_CONJUNCTIONS
    try:
        _set_retrieval_strategy(strategy, old_terms, old_conjunctions)
        cjken.table(force=True)
        kb.cjken = cjken
        kb.DB_PATH = database.resolve()
        kb.ONLY_KNOWLEDGE = True
        return _metrics(rows)
    finally:
        cjken._CONTROLLED_TERMS = old_terms
        cjken._CONTROLLED_CONJUNCTIONS = old_conjunctions
        cjken.table(force=True)


def _top_candidates(hits: list[dict]) -> list[dict]:
    return [{"rank": rank, "path": hit.get("path"),
             "line_range": {"start": hit.get("start"), "end": hit.get("end")},
             "score": hit.get("score")}
            for rank, hit in enumerate(hits, 1)]


def _candidate_union_matches(hits: list[dict], reference: dict) -> bool:
    candidates = [{"path": hit.get("path"),
                   "line_range": {"start": hit.get("start"), "end": hit.get("end"),
                                  "unit": "source_line"},
                   "text": hit.get("text", "")}
                  for hit in hits]
    return remote._read_union_matches_expected_reference(candidates, reference)


def _slice_check(database: Path, strategy: str) -> dict:
    samples, _raw = remote.load_samples(remote.DEFAULT_SLICE, remote.FROZEN_SAMPLE_COUNT)
    kb.DB_PATH = database.resolve()
    kb.ONLY_KNOWLEDGE = True
    old_terms = cjken._CONTROLLED_TERMS
    old_conjunctions = cjken._CONTROLLED_CONJUNCTIONS
    try:
        _set_retrieval_strategy(strategy, old_terms, old_conjunctions)
        cjken.table(force=True)
        kb.cjken = cjken
        covered_ids, missing_ids = [], []
        no_evidence = []
        candidates_by_sample = []
        for sample in samples:
            refs = remote._expected_evidence_references(sample)
            hits = kb._search_unlocked(sample["query"], k=3, scope="knowledge", mode="sparse")
            matched = any(_candidate_union_matches(hits, reference) for reference in refs)
            if refs:
                (covered_ids if matched else missing_ids).append(sample["sample_id"])
            elif remote._expected_no_evidence(sample, refs):
                no_evidence.append({"sample_id": sample["sample_id"],
                                    "status": "unadjudicated_hit" if hits else "expected_no_hit",
                                    "hit_count": len(hits)})
            expanded, matched_terms = cjken.expand(sample["query"])
            candidates_by_sample.append({
                "sample_id": sample["sample_id"],
                "expanded_terms": [{"term": term, "aliases": aliases}
                                   for term, aliases in matched_terms],
                "expanded_query": expanded,
                "top3": _top_candidates(hits),
            })
        return {
            "retrieval_strategy": strategy,
            "slice_sha256": remote._sha256(remote.DEFAULT_SLICE.read_bytes()),
            "sample_count": len(samples),
            "expected_evidence_sample_count": len([sample for sample in samples
                                                    if remote._expected_evidence_references(sample)]),
            "search_path_range_covered_count": len(covered_ids),
            "search_path_range_covered_ids": covered_ids,
            "search_path_range_missing_ids": missing_ids,
            "expected_no_evidence": no_evidence,
            "top3_candidates_by_sample": candidates_by_sample,
            "read_integrity": "NOT_RUN; local index search only",
        }
    finally:
        cjken._CONTROLLED_TERMS = old_terms
        cjken._CONTROLLED_CONJUNCTIONS = old_conjunctions
        cjken.table(force=True)


def _reviewed_target_candidates(database: Path) -> dict:
    """Keep path, physical range, rank and score for the three focused misses."""
    samples, _raw = remote.load_samples(remote.DEFAULT_SLICE, remote.FROZEN_SAMPLE_COUNT)
    target_ids = {"BENCH.0010", "BENCH.0100", "AMB-V1-002"}
    selected = [sample for sample in samples if sample["sample_id"] in target_ids]
    if {sample["sample_id"] for sample in selected} != target_ids:
        raise ValueError("frozen C2 slice is missing one of the three reviewed target samples")
    kb.DB_PATH = database.resolve()
    kb.ONLY_KNOWLEDGE = True
    old_terms = cjken._CONTROLLED_TERMS
    old_conjunctions = cjken._CONTROLLED_CONJUNCTIONS
    reports = {}
    try:
        for strategy in _RETRIEVAL_STRATEGIES:
            _set_retrieval_strategy(strategy, old_terms, old_conjunctions)
            cjken.table(force=True)
            kb.cjken = cjken
            mode_rows = []
            for sample in selected:
                expanded, matched = cjken.expand(sample["query"])
                hits = kb._search_unlocked(sample["query"], k=3,
                                           scope="knowledge", mode="sparse")
                mode_rows.append({
                    "sample_id": sample["sample_id"], "query": sample["query"],
                    "expanded_query": expanded,
                    "matched_terms": [{"term": term, "aliases": aliases}
                                      for term, aliases in matched],
                    "top3": _top_candidates(hits),
                    "target_match_at_3": any(
                        _candidate_union_matches(hits, reference)
                        for reference in remote._expected_evidence_references(sample)),
                })
            reports[strategy] = mode_rows
    finally:
        cjken._CONTROLLED_TERMS = old_terms
        cjken._CONTROLLED_CONJUNCTIONS = old_conjunctions
        cjken.table(force=True)
    return reports


def _golden_metrics(database: Path, strategy: str) -> dict:
    old_terms = cjken._CONTROLLED_TERMS
    old_conjunctions = cjken._CONTROLLED_CONJUNCTIONS
    try:
        _set_retrieval_strategy(strategy, old_terms, old_conjunctions)
        cjken.table(force=True)
        kb.cjken = cjken
        kb.DB_PATH = database.resolve()
        return evaluate_knowledge.evaluate(database, modes=("sparse",))["modes"]["sparse"]
    finally:
        cjken._CONTROLLED_TERMS = old_terms
        cjken._CONTROLLED_CONJUNCTIONS = old_conjunctions
        cjken.table(force=True)


def evaluate(database: Path) -> dict:
    metadata = _index_metadata(database)
    b2_manifest_path = ROOT / "tests" / "kbruntime" / "knowledge_quality_b2_manifest.json"
    b2_manifest = json.loads(b2_manifest_path.read_text(encoding="utf-8"))
    expected_corpus = b2_manifest.get("knowledge_snapshot", {}).get("corpus_sha256")
    if metadata.get("corpus_manifest_sha256") != expected_corpus:
        raise ValueError("database corpus hash does not match the frozen B2 snapshot")
    if metadata.get("source_worktree_dirty") != "0":
        raise ValueError("database source revision was not built from a clean worktree")
    if re.fullmatch(r"[0-9a-f]{40}", metadata.get("source_revision", "")) is None:
        raise ValueError("database does not identify a full Git source revision")

    all_samples = b2.load_samples()
    calibration = [row for row in all_samples
                   if row["role"] == "calibration" and row["metric_eligible"]]
    raw_calibration_count = sum(row["role"] == "calibration" for row in all_samples)
    calibration_runs = {strategy: _calibration_only(database, calibration, strategy)
                        for strategy in _RETRIEVAL_STRATEGIES}
    baseline_rows = calibration_runs[_RETRIEVAL_STRATEGIES[0]][1]
    alias_rows = calibration_runs[_RETRIEVAL_STRATEGIES[1]][1]
    combined_rows = calibration_runs[_RETRIEVAL_STRATEGIES[2]][1]

    def changed_candidates(before_rows: list[dict], after_rows: list[dict]) -> list[dict]:
        changes = []
        for before, after in zip(before_rows, after_rows):
            if before["paths"] != after["paths"]:
                changes.append({
                    "sample_id": before["id"], "label": before["label"],
                    "target_hit_before": bool(set(before["paths"]) & before["targets"]),
                    "target_hit_after": bool(set(after["paths"]) & after["targets"]),
                    "added_paths": [path for path in after["paths"] if path not in before["paths"]],
                    "dropped_paths": [path for path in before["paths"] if path not in after["paths"]],
                })
        return changes

    golden_runs = {strategy: _golden_metrics(database, strategy)
                   for strategy in _RETRIEVAL_STRATEGIES}
    return {
        "schema": "mlogent-sparse-calibration-recall-evaluation/v2",
        "database_metadata": {key: metadata.get(key) for key in (
            "source_revision", "source_worktree_dirty", "corpus_manifest_sha256",
            "embedding_model", "embedding_dimensions", "schema_version")},
        "scope": {"evaluation_split": "calibration", "validation_evaluated": False,
                  "calibration_raw_count": raw_calibration_count,
                  "calibration_metric_eligible_count": len(calibration)},
        "calibration_sparse_path_metrics": {
            "baseline_no_reviewed_aliases": calibration_runs[_RETRIEVAL_STRATEGIES[0]][0],
            "controlled_aliases_only": calibration_runs[_RETRIEVAL_STRATEGIES[1]][0],
            "aliases_with_bm25_boost": calibration_runs[_RETRIEVAL_STRATEGIES[2]][0],
            "changed_rows_after_alias_expansion": changed_candidates(baseline_rows, alias_rows),
            "changed_rows_after_bm25_boost": changed_candidates(alias_rows, combined_rows),
        },
        "existing_golden_benchmark_sparse_metrics": {
            "baseline_no_reviewed_aliases": golden_runs[_RETRIEVAL_STRATEGIES[0]],
            "controlled_aliases_only": golden_runs[_RETRIEVAL_STRATEGIES[1]],
            "aliases_with_bm25_boost": golden_runs[_RETRIEVAL_STRATEGIES[2]],
        },
        "reviewed_target_top3_candidates": _reviewed_target_candidates(database),
        "frozen_c2_slice_offline_search_check": {
            strategy: _slice_check(database, strategy)
            for strategy in _RETRIEVAL_STRATEGIES
        },
        "limitations": [
            "Path overlap is a retrieval coverage measure, not an answerability judgment.",
            "Unmatched paths are unadjudicated candidates, not confirmed semantic false positives.",
            "The local slice check does not call remote MCP or validate Read integrity.",
            "No production database, index, configuration, or service is changed.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    report = json.dumps(evaluate(args.database), ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
    else:
        sys.stdout.write(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
