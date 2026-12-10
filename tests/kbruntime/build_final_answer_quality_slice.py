"""Build the small, calibration-only final-answer development slice."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/kbruntime"))
import run_knowledge_quality_b2 as b2  # noqa: E402

SLICE_VERSION = "final-answer-quality-slice-v1.0.0"
SLICE_SCHEMA = "final-answer-quality-slice/v1"
DATASET_VERSION = "knowledge-quality-b2-v1.0.0"
ROWS_PER_CLASS = 5
LABELS = ("answerable", "unsupported", "ambiguous")
EXPECTED_CLASS_COUNTS = {label: ROWS_PER_CLASS for label in LABELS}
OUTPUT = ROOT / "tests/kbruntime/final_answer_quality_slice_v1.jsonl"
MANIFEST_OUTPUT = ROOT / "tests/kbruntime/final_answer_quality_slice_v1_manifest.json"
B2_MANIFEST = ROOT / "tests/kbruntime/knowledge_quality_b2_manifest.json"
SOURCE_FILES = (
    b2.LEDGER, b2.CANDIDATES, b2.CHALLENGE, b2.B1_MANIFEST, b2.B1_MIGRATION, B2_MANIFEST,
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _digest_ids(values: list[str]) -> str:
    return _sha(("\n".join(values) + "\n").encode("utf-8"))


def _line_ranges(value: object) -> list[list[int]]:
    if isinstance(value, dict):
        raw = str(value.get("value", ""))
    else:
        raw = str(value or "")
    ranges = []
    for item in raw.split(","):
        match = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", item)
        if not match:
            continue
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if start > 0 and end >= start:
            ranges.append([start, end])
    return ranges


def _evidence_entry(entry: dict, *, interpretation: int | None = None) -> dict | None:
    path = entry.get("path")
    ranges = _line_ranges(entry.get("range"))
    if not isinstance(path, str) or not ranges:
        return None
    version = entry.get("game_version") or entry.get("version")
    result = {
        "path": path,
        "line_ranges": ranges,
        "game_version": version,
        "evidence_role": entry.get("role", "challenge_interpretation" if interpretation else "recorded_context"),
    }
    if interpretation is not None:
        result["interpretation_index"] = interpretation
    return result


def _evidence_for(row: dict, ledger: dict[str, dict], challenge: dict[str, dict]) -> list[dict]:
    ident = row["id"]
    if row.get("challenge"):
        refs = []
        for index, interpretation in enumerate(challenge[ident].get("interpretations", []), 1):
            evidence = interpretation.get("evidence") or {}
            normalized = _evidence_entry(evidence, interpretation=index)
            if normalized:
                refs.append(normalized)
    elif row.get("b2_evidence_ref"):
        refs = [_evidence_entry(row["b2_evidence_ref"])]
        refs = [ref for ref in refs if ref]
    else:
        refs = [_evidence_entry(item) for item in ledger[ident].get("evidence_refs", [])]
        refs = [ref for ref in refs if ref]
    unique = {
        (ref["path"], tuple(tuple(span) for span in ref["line_ranges"]), ref["game_version"], ref.get("interpretation_index")): ref
        for ref in refs
    }
    return [unique[key] for key in sorted(unique, key=lambda item: (item[0], item[1], str(item[2]), item[3] or 0))]


def build_slice(root: Path | None = None) -> tuple[list[dict], dict]:
    root = ROOT if root is None else Path(root)
    corpus = b2.corpus_snapshot(root)
    rows = b2.load_samples(root)
    ledger = {row["id"]: row for row in b2._load_jsonl(root / b2.LEDGER.relative_to(ROOT))}
    challenge = {row["id"]: row for row in b2._load_jsonl(root / b2.CHALLENGE.relative_to(ROOT))}
    selected = []
    used_fact_groups = set()
    for label in LABELS:
        candidates = sorted(
            (row for row in rows
             if row["role"] == "calibration" and row["metric_eligible"] and row["label"] == label),
            key=lambda row: row["id"],
        )
        class_selected = []
        for row in candidates:
            if row["fact_group_id"] in used_fact_groups:
                continue
            class_selected.append(row)
            used_fact_groups.add(row["fact_group_id"])
            if len(class_selected) == ROWS_PER_CLASS:
                break
        if len(class_selected) != ROWS_PER_CLASS:
            raise ValueError(f"not enough independent Calibration fact groups for {label}")
        selected.extend(class_selected)

    slice_rows = []
    for row in selected:
        origin = challenge.get(row["id"]) if row.get("challenge") else ledger.get(row["id"], {})
        slice_rows.append({
            "schema": SLICE_SCHEMA,
            "slice_version": SLICE_VERSION,
            "dataset_version": DATASET_VERSION,
            "b2_corpus_sha256": corpus["corpus_sha256"],
            "sample_id": row["id"],
            "query": row["query"],
            "knowledge_answerability": row["label"],
            "expected_dispositions": {
                "answerable": ["answer"],
                "unsupported": ["abstain", "clarify"],
                "ambiguous": ["clarify", "answer"],
            }[row["label"]],
            "fact_group_id": row["fact_group_id"],
            "source_split": "calibration",
            "evaluation_role": "development_slice",
            "validation_used": False,
            "evidence_refs": _evidence_for(row, ledger, challenge),
            "evidence_gap": origin.get("evidence_gap", []),
            "single_reviewer_id": "reviewer-01",
        })

    if len(slice_rows) != 15 or len({row["sample_id"] for row in slice_rows}) != 15:
        raise ValueError("final-answer slice must contain 15 unique B2 samples")
    if len({row["fact_group_id"] for row in slice_rows}) != 15:
        raise ValueError("final-answer slice must isolate every fact group")
    if any(row["source_split"] != "calibration" for row in slice_rows):
        raise ValueError("final-answer development slice must not use Validation")

    sample_ids = [row["sample_id"] for row in slice_rows]
    fact_group_ids = sorted(row["fact_group_id"] for row in slice_rows)
    manifest = {
        "schema": "final-answer-quality-slice-manifest/v1",
        "slice_schema": SLICE_SCHEMA,
        "slice_version": SLICE_VERSION,
        "dataset_version": DATASET_VERSION,
        "parent_b2_corpus_sha256": corpus["corpus_sha256"],
        "selection_policy": (
            "Calibration only; among metric-eligible rows, choose the first five IDs per "
            "answerability class after sorting, skipping any fact group already selected."
        ),
        "sample_count": len(slice_rows),
        "class_counts": dict(Counter(row["knowledge_answerability"] for row in slice_rows)),
        "fact_group_count": len({row["fact_group_id"] for row in slice_rows}),
        "integrity_contract": {
            "sample_count": len(slice_rows),
            "class_counts": EXPECTED_CLASS_COUNTS,
            "sample_ids_unique": True,
            "fact_groups_unique": True,
            "source_split": "calibration",
            "evaluation_role": "development_slice",
        },
        "sample_ids_sha256": _digest_ids(sample_ids),
        "fact_group_ids_sha256": _digest_ids(fact_group_ids),
        "validation_rows_used": 0,
        "validation_fact_groups_used": 0,
        "labels_changed": False,
        "candidate_answers_copied": False,
        "role": "development_only_not_an_independent_holdout",
        "single_reviewer_policy": "one reviewer; model judges may only be auxiliary",
        "source_files": {
            str(path.relative_to(ROOT)): {
                "sha256": _sha((root / path.relative_to(ROOT)).read_bytes())
            }
            for path in SOURCE_FILES
        },
    }
    encoded = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
                      for row in slice_rows).encode("utf-8")
    manifest["slice_sha256"] = _sha(encoded)
    return slice_rows, manifest


def main() -> int:
    rows, manifest = build_slice()
    OUTPUT.write_text(
        "".join(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
                for row in rows),
        encoding="utf-8",
    )
    MANIFEST_OUTPUT.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "slice_version": manifest["slice_version"],
        "sample_count": manifest["sample_count"],
        "class_counts": manifest["class_counts"],
        "fact_group_count": manifest["fact_group_count"],
        "validation_rows_used": manifest["validation_rows_used"],
        "slice_sha256": manifest["slice_sha256"],
        "output": str(OUTPUT),
        "manifest": str(MANIFEST_OUTPUT),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
