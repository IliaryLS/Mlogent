"""Run the versioned B2 evaluation on the frozen 274-row Knowledge dataset.

Threshold fitting uses Calibration only. Validation is held to the frozen B1
fact-group split; corpus-change regressions are reported separately. The
script does not alter MCP or runtime policy.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
REPOSITORY_ROOT = ROOT
sys.path.insert(0, str(ROOT / "tools"))
sys.path.append(str(ROOT / "knowledge" / "tools"))
import kb  # noqa: E402
import publish_db  # noqa: E402

LEDGER = ROOT / "tests/kbruntime/knowledge_quality_review_ledger.jsonl"
CANDIDATES = ROOT / "tests/kbruntime/knowledge_quality_candidate_pool.jsonl"
CHALLENGE = ROOT / "tests/kbruntime/knowledge_quality_ambiguity_challenge_v1.jsonl"
B1_MANIFEST = ROOT / "tests/kbruntime/knowledge_quality_manifest.json"
B1_MIGRATION = ROOT / "tests/kbruntime/knowledge_quality_snapshot_migration.json"
LABELS = {"answerable", "unsupported", "ambiguous"}
ROUTES = {"answerable": "answer", "unsupported": "abstain", "ambiguous": "clarify"}
FACT_GROUP_OVERRIDES = {
    "BENCH.0015": "B2-FACT-COUNTER-WRITABILITY",
    "BENCH.0023": "B2-FACT-COUNTER-WRITABILITY",
    "BENCH.0026": "B2-FACT-COUNTER-WRITABILITY",
    "BENCH.0050": "B2-FACT-COUNTER-WRITABILITY",
    "BENCH.0049": "B2-FACT-PROCESSOR-COORDINATES",
}
HOLDOUT_IDS = set(FACT_GROUP_OVERRIDES)
B2_LABEL_OVERRIDES = {"BENCH.0049": "answerable"}
B2_EVIDENCE_OVERRIDES = {
    "BENCH.0026": {"path": "knowledge/06-mlog/M02-变量与作用域.md", "range": "93", "version": "v159.3_src"},
    "BENCH.0049": {"path": "knowledge/06-mlog/M02-变量与作用域.md", "range": "65", "version": "v159.3_src"},
    "BENCH.0050": {"path": "knowledge/06-mlog/M02-变量与作用域.md", "range": "65-71", "version": "v159.3_src"},
}
EXPECTED_RAW_COUNTS = {
    "calibration": {"answerable": 81, "unsupported": 31, "ambiguous": 20},
    "validation": {"answerable": 100, "unsupported": 22, "ambiguous": 20},
}
MINIMUM_PER_CLASS = 20
FEATURES = ("top1_raw_score", "score_margin", "top1_cosine", "candidate_term_coverage")
LOCAL_ACCEPTANCE_URL = (
    "https://github.com/IliaryLS/Mlogent/issues/3#issuecomment-7371634414"
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _normal_query(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    return "".join(ch for ch in value if ch.isalnum() or "\u3400" <= ch <= "\u9fff")


def _evidence_paths(row: dict, *, challenge: bool) -> list[str]:
    paths = set()
    if challenge:
        for interpretation in row.get("interpretations", []):
            evidence = interpretation.get("evidence") or {}
            if evidence.get("path"):
                paths.add(evidence["path"])
    else:
        for evidence in row.get("evidence_refs", []):
            if evidence.get("path"):
                paths.add(evidence["path"])
    return sorted(paths)


def load_samples(root: Path | None = None) -> list[dict]:
    root = ROOT if root is None else Path(root)
    ledger = root / LEDGER.relative_to(REPOSITORY_ROOT)
    candidates = root / CANDIDATES.relative_to(REPOSITORY_ROOT)
    challenge = root / CHALLENGE.relative_to(REPOSITORY_ROOT)
    ledger_rows = _load_jsonl(ledger)
    candidate_by_id = {row["id"]: row for row in _load_jsonl(candidates)}
    challenge_rows = _load_jsonl(challenge)
    samples = []
    for row in ledger_rows:
        label = row.get("knowledge_answerability")
        if label not in LABELS:
            continue
        split = row.get("split_candidate")
        source = candidate_by_id.get(row["id"], {})
        query = row.get("query") or source.get("query")
        if not query:
            raise ValueError("scored row lacks query text in ledger and candidate pool: " + row["id"])
        samples.append({
            "id": row["id"], "query": query, "label": label,
            "split": split, "b1_split": split,
            "fact_group_id": row.get("fact_group_id"),
            "evidence_paths": _evidence_paths(row, challenge=False),
            "challenge": False,
        })
    for row in challenge_rows:
        label = row.get("knowledge_answerability")
        split = row.get("split_candidate")
        if label not in LABELS:
            raise ValueError("challenge rows must be adjudicated: " + str(row.get("id")))
        samples.append({
            "id": row["id"], "query": row["query"], "label": label,
            "split": split, "b1_split": split,
            "fact_group_id": row.get("fact_group_id"),
            "evidence_paths": _evidence_paths(row, challenge=True),
            "challenge": True,
        })

    ids = [row["id"] for row in samples]
    if len(samples) != 274 or len(ids) != len(set(ids)):
        raise ValueError(f"expected 274 unique frozen scores; got {len(samples)} rows")
    if any(row["split"] not in EXPECTED_RAW_COUNTS for row in samples):
        raise ValueError("B1 scores contain an unknown split")
    for row in samples:
        if not row["fact_group_id"]:
            raise ValueError("scored row is missing a fact group: " + row["id"])
        if row["label"] == "answerable" and not row["evidence_paths"]:
            raise ValueError("answerable row is missing direct evidence: " + row["id"])
        row["b1_label"] = row["label"]
        if row["id"] in B2_LABEL_OVERRIDES:
            row["label"] = B2_LABEL_OVERRIDES[row["id"]]
        if row["id"] in B2_EVIDENCE_OVERRIDES:
            row["evidence_paths"] = ["knowledge/06-mlog/M02-变量与作用域.md"]
            row["b2_evidence_ref"] = B2_EVIDENCE_OVERRIDES[row["id"]]
        row["original_fact_group_id"] = row["fact_group_id"]
        row["metric_eligible"] = True
        if row["id"] in FACT_GROUP_OVERRIDES:
            row["fact_group_id"] = FACT_GROUP_OVERRIDES[row["id"]]
            row["role"] = "corpus_change_holdout"
            row["metric_eligible"] = False
            row["exclusion_reason"] = "validation evidence group touched by the corpus correction"
        else:
            row["role"] = row["split"]

    raw_counts = defaultdict(Counter)
    normalized = defaultdict(list)
    group_roles = defaultdict(set)
    for row in samples:
        raw_counts[row["split"]][row["b1_label"]] += 1
        normalized[_normal_query(row["query"])].append(row["id"])
        group_roles[row["fact_group_id"]].add(row["role"])
    observed = {split: dict(raw_counts[split]) for split in EXPECTED_RAW_COUNTS}
    if observed != EXPECTED_RAW_COUNTS:
        raise ValueError("B1 frozen split counts differ: " + json.dumps(observed, sort_keys=True))
    by_id = {row["id"]: row for row in samples}
    for norm, values in normalized.items():
        if not norm or len(values) <= 1:
            continue
        duplicate_rows = [by_id[ident] for ident in values]
        if (len({row["role"] for row in duplicate_rows}) != 1 or
                len({row["fact_group_id"] for row in duplicate_rows}) != 1 or
                len({row["label"] for row in duplicate_rows}) != 1):
            raise ValueError("duplicate query crosses fact group, label, or split: " + json.dumps(values))
        canonical = min(values)
        for ident in values:
            if ident == canonical:
                continue
            by_id[ident]["metric_eligible"] = False
            by_id[ident]["exclusion_reason"] = "exact normalized duplicate of " + canonical
            by_id[ident]["dedup_canonical_id"] = canonical
    leaks = {group: sorted(roles) for group, roles in group_roles.items() if len(roles) > 1}
    if leaks:
        raise ValueError("B2 fact groups cross evaluation roles: " + json.dumps(leaks))
    return samples


def corpus_snapshot(root: Path | None = None) -> dict:
    root = ROOT if root is None else Path(root)
    declared = kb.knowledge_corpus.source_version(root)
    if declared not in (None, kb.knowledge_corpus.LEGACY_VERSION):
        raise ValueError(f"frozen B2 evaluator refuses source corpus version {declared!r}")
    source_records = kb.corpus_records(root)
    digest = kb.knowledge_corpus.select(kb.knowledge_corpus.LEGACY_VERSION).validate(source_records)
    return {"input_count": len(source_records), "corpus_sha256": digest,
            "source_sha256": dict(source_records)}


def _logical_index(database: Path) -> tuple[dict, dict[str, list], dict]:
    by_path = defaultdict(list)
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("PRAGMA query_only=ON")
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        meta = dict(conn.execute("SELECT key,value FROM index_meta"))
        fts_count = conn.execute("SELECT count(*) FROM fts").fetchone()[0]
        rows = conn.execute(
            "SELECT path,start,end,kind,heading,text,meta_json FROM chunks "
            "ORDER BY path,start,end,kind,heading,text"
        )
        for path, start, end, kind, heading, text, encoded in rows:
            metadata = json.loads(encoded) if encoded else {}
            metadata.pop("content_hash", None)
            by_path[path].append([start, end, kind, heading, text, metadata])
        chunk_count = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
    return meta, dict(by_path), {"integrity": integrity, "chunks": chunk_count, "fts": fts_count}


def _vector_metadata_note(metadata: dict) -> str:
    model = metadata.get("embedding_model") or "unknown"
    dimensions = metadata.get("embedding_dimensions") or "unknown"
    return (
        "Logical-content comparison excludes vectors. Baseline index metadata reports "
        f"embedding_model={model}, embedding_dimensions={dimensions}; this comparison "
        "does not validate vector authenticity or Dense/Hybrid behavior."
    )


def _reported_local_acceptance() -> dict:
    """External local acceptance evidence; this checkout did not verify its files."""
    return {
        "status": "PASS_REPORTED",
        "verified_by_current_process": False,
        "evidence_url": LOCAL_ACCEPTANCE_URL,
        "source": "Issue #3 local acceptance comment; local-only files were not available in this checkout",
        "model_probe": {
            "status": "PASS_REPORTED",
            "model": "BAAI/bge-small-zh-v1.5",
            "dimensions": 512,
            "onnx_weights_verified": True,
        },
        "original_active_index": {
            "status": "PASS_REPORTED",
            "readonly_integrity_check": "PASS_REPORTED",
            "sha256_unchanged_before_after": True,
        },
        "active_to_b1_replay": {
            "status": "PASS_REPORTED",
            "query_count": 318,
            "modes": ["sparse", "dense", "hybrid"],
            "ranking_changes": 0,
            "top1_path_changes": 0,
        },
        "b1_to_b2_replay": {
            "status": "PASS_REPORTED",
            "query_count": 318,
            "modes": ["sparse", "dense", "hybrid"],
            "bounded_corpus_changes": 3,
        },
        "b2_router_validation": {
            "status": "RUN_REPORTED",
            "sample_count": 137,
            "metrics_are_router_metrics_not_answer_correctness": True,
            "modes": {
                "sparse": {"macro_f1": 0.385, "ambiguous_recall": 0.20},
                "dense": {"macro_f1": 0.311, "ambiguous_recall": 0.10},
                "hybrid": {"macro_f1": 0.306, "ambiguous_recall": 0.15},
            },
        },
        "publisher_validation": "PASS_REPORTED",
        "production_publish": "NOT_RUN",
        "final_answer_quality": "NOT_RUN",
    }


def logical_content_diff(baseline: Path, staging: Path) -> dict:
    old_meta, old_paths, old_stats = _logical_index(baseline)
    new_meta, new_paths, new_stats = _logical_index(staging)
    changed = []
    for path in sorted(set(old_paths) | set(new_paths)):
        if old_paths.get(path) != new_paths.get(path):
            changed.append({"path": path, "old_chunks": len(old_paths.get(path, [])),
                            "new_chunks": len(new_paths.get(path, []))})
    old_rows = [(path, row) for path in sorted(old_paths) for row in old_paths[path]]
    new_rows = [(path, row) for path in sorted(new_paths) for row in new_paths[path]]
    return {
        "status": "PASS" if old_stats["integrity"] == new_stats["integrity"] == "ok"
                  and old_stats["chunks"] == old_stats["fts"]
                  and new_stats["chunks"] == new_stats["fts"] else "FAIL",
        "comparison": "logical chunk content, metadata and anchors; ignores SQLite row ids, raw source hashes and vectors",
        "baseline_vector_note": _vector_metadata_note(old_meta),
        "baseline_metadata": {key: old_meta.get(key) for key in (
            "source_revision", "corpus_manifest_sha256", "chunker_version", "embedding_model", "embedding_dimensions")},
        "staging_metadata": {key: new_meta.get(key) for key in (
            "source_revision", "corpus_manifest_sha256", "chunker_version", "embedding_model", "embedding_dimensions")},
        "baseline_integrity": old_stats, "staging_integrity": new_stats,
        "baseline_logical_content_sha256": _sha(json.dumps(old_rows, ensure_ascii=False,
            sort_keys=True, separators=(",", ":")).encode()),
        "staging_logical_content_sha256": _sha(json.dumps(new_rows, ensure_ascii=False,
            sort_keys=True, separators=(",", ":")).encode()),
        "unchanged_input_paths": len(set(old_paths) & set(new_paths)) - len(changed),
        "changed_paths": changed,
    }


def replay_sparse_baseline(baseline: Path, staging: Path, *, k: int = 6) -> dict:
    controls = ["初始化 DSH", "处理器执行模型 accumulator", "机械钻的耗水增益倍率是多少？"]
    records = [
        {"id": row["id"], "query": row["query"], "source": "candidate_pool"}
        for row in _load_jsonl(CANDIDATES)
    ]
    records.extend({"id": row["id"], "query": row["query"], "source": "ambiguity_challenge"}
                   for row in _load_jsonl(CHALLENGE))
    records.extend({"id": f"DSH-CONTROL-{index:03d}", "query": query, "source": "dsh_control"}
                   for index, query in enumerate(controls, 1))
    if len(records) != 318:
        raise ValueError(f"expected the frozen 318-query replay set; got {len(records)}")
    old_path = kb.DB_PATH
    results_by_database = []
    try:
        for database in (baseline, staging):
            kb.DB_PATH = database.resolve()
            results = {}
            for record in records:
                hits = kb._search_unlocked(record["query"], k=k, scope="knowledge", mode="sparse")
                results[record["id"]] = [
                    {"path": hit.get("path"), "start": hit.get("start"),
                     "end": hit.get("end"), "score": hit.get("score")}
                    for hit in hits
                ]
            results_by_database.append(results)
    finally:
        kb.DB_PATH = old_path

    old_results, new_results = results_by_database
    changes = []
    top1_changes = 0
    for record in records:
        old_hits, new_hits = old_results[record["id"]], new_results[record["id"]]
        old_order = [(hit["path"], hit["start"], hit["end"]) for hit in old_hits]
        new_order = [(hit["path"], hit["start"], hit["end"]) for hit in new_hits]
        top1_changed = ((old_hits[0]["path"] if old_hits else None) !=
                        (new_hits[0]["path"] if new_hits else None))
        top1_changes += int(top1_changed)
        if old_order != new_order:
            changes.append({"id": record["id"], "source": record["source"],
                            "query": record["query"], "baseline_top_paths": [h["path"] for h in old_hits],
                            "staging_top_paths": [h["path"] for h in new_hits]})
    old_meta = _read_meta(baseline)
    return {
        "status": "PASS", "mode": "sparse", "k": k, "query_count": len(records),
        "baseline_type": "prior B1 formal logical-only staging; not the original active database",
        "baseline_source_revision": old_meta.get("source_revision"),
        "baseline_corpus_sha256": old_meta.get("corpus_manifest_sha256"),
        "changed_ranked_results": len(changes), "top1_path_changes": top1_changes,
        "no_hit_baseline": sum(not old_results[row["id"]] for row in records),
        "no_hit_staging": sum(not new_results[row["id"]] for row in records),
        "changed_queries": changes,
    }


def baseline_comparison_reports(baseline: Path | None, staging: Path) -> tuple[dict, dict]:
    if baseline is None:
        return (
            {"status": "SKIP", "reason": "No prior logical staging database was supplied."},
            {"status": "SKIP", "reason": "No prior logical staging database was supplied."},
        )
    return replay_sparse_baseline(baseline, staging), logical_content_diff(baseline, staging)


def _signal_snapshot(query: str, hits: list[dict], mode: str) -> dict:
    first = hits[0] if hits else {}
    second = hits[1] if len(hits) > 1 else {}
    score1 = first.get("score")
    score2 = second.get("score")
    terms = [term.strip('"') for term in kb._fts_query(query).split(" OR ") if term]
    body = str(first.get("text") or "").casefold()
    covered = sum(1 for term in terms if term.casefold() in body)
    return {
        "top1_raw_score": score1,
        "top2_raw_score": score2,
        "score_margin": round(score1 - score2, 8) if score1 is not None and score2 is not None else None,
        "top1_cosine": first.get("sim") if mode in ("dense", "hybrid") else None,
        "candidate_term_coverage": covered / len(terms) if terms else 0.0,
        "candidate_terms": len(terms),
        "covered_candidate_terms": covered,
    }


def _route(value: float, low: float, high: float) -> str:
    if value >= high:
        return "answerable"
    if value <= low:
        return "unsupported"
    return "ambiguous"


def _metrics(rows: list[dict], feature: str, low: float, high: float) -> dict:
    classes = ("answerable", "unsupported", "ambiguous")
    matrix = {label: {pred: 0 for pred in classes} for label in classes}
    for row in rows:
        value = row["signals"].get(feature)
        value = float(value) if isinstance(value, (int, float)) else 0.0
        matrix[row["label"]][_route(value, low, high)] += 1
    per_class = {}
    recalls = []
    f1s = []
    correct = sum(matrix[label][label] for label in classes)
    for label in classes:
        tp = matrix[label][label]
        actual = sum(matrix[label].values())
        predicted = sum(matrix[other][label] for other in classes)
        precision = tp / predicted if predicted else 0.0
        recall = tp / actual if actual else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[label] = {"support": actual, "precision": precision, "recall": recall, "f1": f1}
        recalls.append(recall)
        f1s.append(f1)
    n = len(rows)
    return {
        "sample_count": n,
        "accuracy": correct / n if n else None,
        "macro_f1": sum(f1s) / len(f1s),
        "balanced_accuracy": sum(recalls) / len(recalls),
        "per_class": per_class,
        "confusion_matrix_true_by_predicted": matrix,
        "route_counts": dict(Counter(ROUTES[_route(
            float(row["signals"].get(feature) or 0.0), low, high)] for row in rows)),
    }


def _fit_thresholds(rows: list[dict], feature: str) -> dict:
    raw = [row["signals"].get(feature) for row in rows]
    values = sorted({float(v) for v in raw if isinstance(v, (int, float))})
    if not values:
        raise ValueError("feature has no calibration values: " + feature)
    candidates = sorted({0.0, 1.0, *values})
    best = None
    for low in candidates:
        for high in candidates:
            if low > high:
                continue
            result = _metrics(rows, feature, low, high)
            ambiguous_recall = result["per_class"]["ambiguous"]["recall"]
            objective = (result["macro_f1"], result["balanced_accuracy"], ambiguous_recall,
                         high - low, -high, low)
            if best is None or objective > best[0]:
                best = (objective, low, high, result)
    assert best is not None
    return {"feature": feature, "low_threshold_abstain": best[1],
            "high_threshold_answer": best[2], "calibration": best[3],
            "objective": "macro_f1, then balanced_accuracy, ambiguous_recall, clarify_band_width"}


def _read_meta(database: Path) -> dict:
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.execute("PRAGMA query_only=ON")
        if conn.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("staging SQLite integrity check failed")
        meta = dict(conn.execute("SELECT key,value FROM index_meta"))
        return meta


def evaluate(database: Path, *, mode: str = "sparse", baseline: Path | None = None) -> dict:
    if mode not in {"sparse", "dense", "hybrid"}:
        raise ValueError("mode must be sparse, dense, or hybrid")
    meta = _read_meta(database)
    snapshot = corpus_snapshot()
    source_revision = kb.knowledge_corpus.clean_revision(ROOT)
    kb.knowledge_corpus.select(kb.knowledge_corpus.LEGACY_VERSION).validate_index(meta, source_revision)
    frozen = json.loads((ROOT / "tests/kbruntime/knowledge_quality_b2_manifest.json")
                        .read_text(encoding="utf-8"))
    for rel, expected in frozen["input_files"].items():
        kb.knowledge_corpus.validate_path(rel)
        if _sha((ROOT / rel).read_bytes()) != expected["sha256"]:
            raise ValueError(f"frozen B2 evaluator input changed: {rel}")
    samples = load_samples()
    dimensions = int(meta.get("embedding_dimensions", "0"))
    if mode != "sparse" and dimensions <= 0:
        raise ValueError("Dense/Hybrid evaluation requires real nonzero-dimensional embeddings")

    old_db = kb.DB_PATH
    kb.DB_PATH = database.resolve()
    kb.ONLY_KNOWLEDGE = True
    details = []
    try:
        for row in samples:
            hits = kb._search_unlocked(row["query"], k=6, scope="knowledge", mode=mode)
            signals = _signal_snapshot(row["query"], hits, mode)
            paths = [hit.get("path") for hit in hits]
            evidence = set(row["evidence_paths"])
            details.append({
                **row,
                "signals": signals,
                "top_paths": paths,
                "top_scores": [hit.get("score") for hit in hits],
                "evidence_hit_at_1": bool(paths[:1] and set(paths[:1]) & evidence),
                "evidence_hit_at_3": bool(set(paths[:3]) & evidence),
                "evidence_hit_at_6": bool(set(paths[:6]) & evidence),
                "predicted_route": None,
            })
    finally:
        kb.DB_PATH = old_db

    calibration = [row for row in details if row["role"] == "calibration" and row["metric_eligible"]]
    validation = [row for row in details if row["role"] == "validation" and row["metric_eligible"]]
    holdout = [row for row in details if row["role"] == "corpus_change_holdout"]
    available_features = [
        feature for feature in FEATURES
        if sum(isinstance(row["signals"].get(feature), (int, float)) for row in calibration)
        >= MINIMUM_PER_CLASS * 3
    ]
    scans = {}
    for feature in available_features:
        fit = _fit_thresholds(calibration, feature)
        low, high = fit["low_threshold_abstain"], fit["high_threshold_answer"]
        fit["validation"] = _metrics(validation, feature, low, high)
        fit["holdout_regression"] = _metrics(holdout, feature, low, high)
        for row in details:
            value = row["signals"].get(feature)
            row["predicted_route"] = ROUTES[_route(
                float(value) if isinstance(value, (int, float)) else 0.0, low, high)]
        scans[feature] = fit

    if not scans:
        raise ValueError("no B2 signal has complete calibration coverage")
    selected_feature = max(scans, key=lambda feature: (
        scans[feature]["calibration"]["macro_f1"],
        scans[feature]["calibration"]["balanced_accuracy"],
        scans[feature]["calibration"]["per_class"]["ambiguous"]["recall"],
        feature,
    ))
    selected = scans[selected_feature]
    for row in details:
        value = row["signals"].get(selected_feature)
        row["predicted_route"] = ROUTES[_route(
            float(value) if isinstance(value, (int, float)) else 0.0,
            selected["low_threshold_abstain"], selected["high_threshold_answer"])]

    b1 = json.loads(B1_MANIFEST.read_text(encoding="utf-8"))
    current_source_lookup = snapshot["source_sha256"]
    base_manifest = json.loads(B1_MIGRATION.read_text(encoding="utf-8"))
    changed_files = []
    # B1's formal Git-Blob inputs were individually captured in its migration record.
    old_path_hashes = {
        source.get("path"): source.get("formal_sha256")
        for source in base_manifest.get("sources", [])
    }
    for path, new_hash in sorted(current_source_lookup.items()):
        old_hash = old_path_hashes.get(path)
        if old_hash and old_hash != new_hash:
            changed_files.append({"path": path, "old_sha256": old_hash, "new_sha256": new_hash})

    answerable = [row for row in details if row["label"] == "answerable" and row["metric_eligible"]]
    retrieval = {
        "answerable_support_path_hit_at_1": sum(row["evidence_hit_at_1"] for row in answerable),
        "answerable_support_path_hit_at_3": sum(row["evidence_hit_at_3"] for row in answerable),
        "answerable_support_path_hit_at_6": sum(row["evidence_hit_at_6"] for row in answerable),
        "answerable_count": len(answerable),
        "evidence_paths_are_file_level_targets": True,
    }
    manifest = {
        "dataset_version": "knowledge-quality-b2-v1.0.0",
        "parent_dataset_version": b1.get("dataset_version"),
        "sample_count": len(details),
        "source_revision": meta.get("source_revision"),
        "source_worktree_dirty": meta.get("source_worktree_dirty") == "1",
        "knowledge_snapshot": {
            "scope": "knowledge", "input_count": snapshot["input_count"],
            "corpus_sha256": snapshot["corpus_sha256"],
        },
        "input_files": {
            str(LEDGER.relative_to(ROOT)): {"rows": len(_load_jsonl(LEDGER)), "sha256": _sha(LEDGER.read_bytes())},
            str(CANDIDATES.relative_to(ROOT)): {"rows": len(_load_jsonl(CANDIDATES)), "sha256": _sha(CANDIDATES.read_bytes())},
            str(CHALLENGE.relative_to(ROOT)): {"rows": len(_load_jsonl(CHALLENGE)), "sha256": _sha(CHALLENGE.read_bytes())},
            str(B1_MANIFEST.relative_to(ROOT)): {"sha256": _sha(B1_MANIFEST.read_bytes())},
            str(B1_MIGRATION.relative_to(ROOT)): {"sha256": _sha(B1_MIGRATION.read_bytes())},
        },
        "review_governance": {
            "method": "single_reviewer_evidence_adjudication",
            "reviewer_count": 1, "reviewer_id": "reviewer-01",
            "timestamp_status": "recorded_for_B2_impact_review",
            "historical_B1_timestamps_rewritten": False,
        },
        "raw_b1_split_label_counts": EXPECTED_RAW_COUNTS,
        "b2_evaluation_roles": {
            role: {label: sum(row["role"] == role and
                              (row["metric_eligible"] or role == "corpus_change_holdout") and
                              row["label"] == label for row in details)
                   for label in sorted(LABELS)}
            for role in ("calibration", "validation", "corpus_change_holdout")
        },
        "loaded_role_counts": dict(Counter(row["role"] for row in details)),
        "metric_eligible_count": sum(row["metric_eligible"] for row in details),
        "holdout_ids": sorted(HOLDOUT_IDS),
        "exact_duplicate_exclusions": [
            {"excluded_id": row["id"], "canonical_id": row["dedup_canonical_id"],
             "role": row["role"], "fact_group_id": row["fact_group_id"]}
            for row in details if row.get("dedup_canonical_id")
        ],
        "fact_group_overrides": FACT_GROUP_OVERRIDES,
        "b2_label_overrides": B2_LABEL_OVERRIDES,
        "b2_evidence_overrides": B2_EVIDENCE_OVERRIDES,
        "b2_rechecked_evidence": {
            "BENCH.0026": {"b1_label": "answerable", "b2_label": "answerable", "note": "Read-only built-in count corrected from 34 to 33; the answerability class is unchanged."},
            "BENCH.0049": {"b1_label": "unsupported", "b2_label": "answerable", "evidence": "knowledge/06-mlog/M02-变量与作用域.md:65", "note": "The corrected B2 corpus directly states that @thisx/@thisy are processor-center tile coordinates."},
            "BENCH.0050": {"b1_label": "answerable", "b2_label": "answerable", "note": "The @counter writable-variable statement is now internally consistent with the corrected read-only list."},
        },
        "changed_corpus_inputs_vs_b1_formal": changed_files,
        "minimum_split_size": 100,
        "minimum_per_class": MINIMUM_PER_CLASS,
        "maximum_single_class_share": 0.8,
    }

    groups = defaultdict(set)
    for row in details:
        groups[row["fact_group_id"]].add(row["role"])
    b2_roles = manifest["b2_evaluation_roles"]
    validation_counts = b2_roles["validation"]
    calibration_counts = b2_roles["calibration"]
    def class_gates(counts):
        n = sum(counts.values())
        return n >= 100 and all(counts.get(label, 0) >= MINIMUM_PER_CLASS for label in LABELS) and (
            max(counts.values(), default=0) / n <= 0.8 if n else False)
    gates = {
        "274_formal_scores_loaded": len(details) == 274,
        "all_B1_and_challenge_split_counts_match": True,
        "all_fact_groups_are_isolated_by_role": all(len(roles) == 1 for roles in groups.values()),
        "exact_query_deduplication": True,
        "calibration_class_and_size_gates": class_gates(calibration_counts),
        "validation_class_and_size_gates_after_holdout": class_gates(validation_counts),
        "single_reviewer_history_preserved": manifest["review_governance"]["historical_B1_timestamps_rewritten"] is False,
        "one_clean_corpus_snapshot": meta.get("source_worktree_dirty") == "0" and meta.get("corpus_manifest_sha256") == snapshot["corpus_sha256"],
    }
    manifest["dedup_and_leakage_audit"] = {
        "reviewed_candidate_count": b1.get("curator_review_ledger_count"),
        "single_reviewer_disposition_counts": b1.get("curator_review_disposition_counts"),
        "semantic_overlap_exclusions_source": "frozen B1 single-reviewer disposition ledger",
        "b1_cross_split_semantic_review": {
            "candidate_pairs_compared": 16758,
            "high_similarity_pairs_manually_reviewed": 92,
            "text_similarity_screen_threshold": 0.44,
            "additional_cross_split_overlaps_found_after_review": 0,
            "audit_source": "docs/Phase2.3-B-B1人工审核登记与裁决状态.md",
        },
        "b2_exact_normalized_duplicate_exclusions": len(manifest["exact_duplicate_exclusions"]),
        "b2_exact_normalized_duplicate_ids": manifest["exact_duplicate_exclusions"],
        "fact_group_count": len(groups),
        "fact_group_role_leak_count": sum(len(roles) > 1 for roles in groups.values()),
        "fact_group_role_leak_gate": gates["all_fact_groups_are_isolated_by_role"],
    }
    ledger_rows = _load_jsonl(LEDGER)
    legacy_unknown_rows = [
        row for row in ledger_rows
        if any(entry.get("timestamp_status") == "historical_review_time_not_recorded"
               for entry in row.get("adjudication_history", []))
    ]
    scored_ids = {row["id"] for row in details}
    manifest["historical_timestamp_audit"] = {
        "ledger_row_count": len(ledger_rows),
        "rows_with_preserved_historical_unknown_time": len(legacy_unknown_rows),
        "scored_rows_with_preserved_historical_unknown_time": sum(
            row["id"] in scored_ids for row in legacy_unknown_rows
        ),
        "unknown_legacy_timestamps_remain_null": all(
            entry.get("recorded_at") is None
            for row in legacy_unknown_rows
            for entry in row.get("adjudication_history", [])
            if entry.get("timestamp_status") == "historical_review_time_not_recorded"
        ),
        "historical_b1_timestamps_rewritten": False,
        "current_b2_impact_review_timestamp_status": "recorded separately in report generated_at",
    }
    gates["all_300_B1_ledger_rows_have_explicit_dispositions"] = (
        b1.get("curator_review_ledger_count") == 300
        and b1.get("curator_review_explicit_disposition_count") == 300
    )
    gates["legacy_unknown_review_timestamps_preserved"] = (
        manifest["historical_timestamp_audit"]["unknown_legacy_timestamps_remain_null"]
        and manifest["historical_timestamp_audit"]["historical_b1_timestamps_rewritten"] is False
    )
    manifest["freeze_gates"] = gates
    manifest["manifest_frozen"] = all(gates.values())
    manifest["threshold_calibration_permitted"] = manifest["manifest_frozen"]

    try:
        publish_db.validate(database)
        publication = {"status": "PASS", "publishable": True}
    except Exception as exc:
        publication = {"status": "BLOCKED", "publishable": False, "reason": str(exc)}

    replay, chunk_diff = baseline_comparison_reports(baseline, database)
    active_index = ROOT / "out/_kb/kb.sqlite3"
    local_acceptance = _reported_local_acceptance()

    return {
        "schema": "knowledge-quality-b2-evaluation/v1",
        "generated_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "manifest": manifest,
        "evaluation": {
            "mode": mode,
            "threshold_scope": "offline B2; Calibration fit only; no runtime/MCP policy changes",
            "answerability_scope": "Knowledge answerability only; System answerability has 0 adjudicated rows and is not claimed",
            "selected_feature": selected_feature,
            "selected_thresholds": {key: selected[key] for key in ("feature", "low_threshold_abstain", "high_threshold_answer", "objective")},
            "selected_feature_calibration": selected["calibration"],
            "selected_feature_validation": selected["validation"],
            "selected_feature_holdout_regression": selected["holdout_regression"],
            "feature_scans": scans,
            "retrieval": retrieval,
            "dense_status": ("RUN" if mode in {"dense", "hybrid"} else "NOT_RUN") if dimensions > 0 else "NOT_RUN_IN_THIS_CHECKOUT",
            "hybrid_status": ("RUN" if mode == "hybrid" else "NOT_RUN") if dimensions > 0 else "NOT_RUN_IN_THIS_CHECKOUT",
            "dense_hybrid_checkout_note": (
                "This staging has zero-dimensional vectors; Dense/Hybrid were not run by this checkout."
                if dimensions == 0 else "Dense/Hybrid status reflects the selected mode for this report."
            ),
            "original_active_sqlite_available_in_checkout": active_index.is_file(),
            "original_active_compare_status_in_checkout": (
                "NOT_RUN_BY_B2_EVALUATOR" if active_index.is_file() else "NOT_RUN_IN_THIS_CHECKOUT"
            ),
            "reported_local_acceptance": local_acceptance,
            "publisher_gate": publication,
            "logical_content_diff": chunk_diff,
            "sparse_replay_318": replay,
        },
        "sample_scores": details,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--manifest-out", type=Path,
                        help="write the frozen B2 scoring manifest separately")
    parser.add_argument("--baseline-database", type=Path)
    parser.add_argument("--mode", choices=("sparse", "dense", "hybrid"), default="sparse")
    args = parser.parse_args()
    report = evaluate(args.database, mode=args.mode, baseline=args.baseline_database)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.manifest_out:
        args.manifest_out.parent.mkdir(parents=True, exist_ok=True)
        args.manifest_out.write_text(
            json.dumps(report["manifest"], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(json.dumps({
        "dataset_version": report["manifest"]["dataset_version"],
        "sample_count": report["manifest"]["sample_count"],
        "manifest_frozen": report["manifest"]["manifest_frozen"],
        "validation_counts": report["manifest"]["b2_evaluation_roles"]["validation"],
        "holdout_ids": report["manifest"]["holdout_ids"],
        "mode": report["evaluation"]["mode"],
        "feature": report["evaluation"]["selected_feature"],
        "validation": report["evaluation"]["selected_feature_validation"],
        "publication": report["evaluation"]["publisher_gate"],
        "logical_changed_paths": report["evaluation"]["logical_content_diff"].get("changed_paths"),
        "sparse_replay_318": {key: report["evaluation"]["sparse_replay_318"].get(key)
                              for key in ("status", "query_count", "changed_ranked_results", "top1_path_changes")},
        "out": str(args.out),
    }, ensure_ascii=False, indent=2))
    return 0 if report["manifest"]["manifest_frozen"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
