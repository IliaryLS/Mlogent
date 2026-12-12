"""Auditable final-answer evaluation harness; it never calls a generation model."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/kbruntime"))
from build_final_answer_quality_slice import (  # noqa: E402
    MANIFEST_OUTPUT,
    OUTPUT as SLICE_OUTPUT,
    B2_MANIFEST,
    DATASET_VERSION,
    EXPECTED_CLASS_COUNTS,
    SLICE_SCHEMA,
    SLICE_VERSION,
    SOURCE_FILES,
)
import run_knowledge_quality_b2 as b2  # noqa: E402

REPORT_OUTPUT = ROOT / "tests/kbruntime/final_answer_quality_eval_report.json"
EVALUATOR_VERSION = "final-answer-quality-eval-v1.2.0"
MANIFEST_SCHEMA = "final-answer-quality-slice-manifest/v1"
CORRECTNESS_LABELS = {"correct_complete", "correct_incomplete", "incorrect"}
CLAIM_SUPPORT_LABELS = {"supported", "unsupported", "uncertain"}
DISPOSITIONS = {"answer", "abstain", "clarify"}
EXPECTED_DISPOSITIONS = {
    "answerable": ["answer"],
    "unsupported": ["abstain", "clarify"],
    "ambiguous": ["clarify", "answer"],
}
INTEGRITY_CONTRACT = {
    "sample_count": sum(EXPECTED_CLASS_COUNTS.values()),
    "class_counts": EXPECTED_CLASS_COUNTS,
    "sample_ids_unique": True,
    "fact_groups_unique": True,
    "source_split": "calibration",
    "evaluation_role": "development_slice",
}
ROW_REQUIRED_FIELDS = {
    "schema", "slice_version", "dataset_version", "b2_corpus_sha256", "sample_id", "query",
    "knowledge_answerability", "expected_dispositions", "fact_group_id", "source_split",
    "evaluation_role", "validation_used", "evidence_refs", "evidence_gap", "single_reviewer_id",
}
SENSITIVE_KEYS = {
    "api_key", "apikey", "access_token", "refreshtoken", "refresh_token", "token",
    "secret", "password", "authorization", "credential",
}
HIGH_RISK_PATTERN = re.compile(
    r"(?:\d+(?:\.\d+)?\s*(?:%|ms|s|tick|ticks|\u00b0c|\u00b0f)?\b|"
    r"v\d+(?:\.\d+)+(?:_[a-z0-9]+)?)",
    re.IGNORECASE,
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _digest_ids(values: list[str]) -> str:
    return _sha(("\n".join(values) + "\n").encode("utf-8"))


def _parse_jsonl_bytes(data: bytes, *, label: str) -> list[dict]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{label} must be UTF-8") from exc
    lines = text.splitlines()
    if not lines or any(not line.strip() for line in lines):
        raise ValueError(f"{label} must contain one non-empty JSON object per line")
    rows = []
    for line_number, line in enumerate(lines, 1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{label} contains invalid JSON on line {line_number}") from exc
        if not isinstance(row, dict):
            raise ValueError(f"{label} line {line_number} must be a JSON object")
        rows.append(row)
    return rows


def _sha_field(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _validate_b2_freeze_flags(b2_manifest: dict) -> dict:
    gates = b2_manifest.get("freeze_gates")
    if (b2_manifest.get("manifest_frozen") is not True
            or b2_manifest.get("threshold_calibration_permitted") is not True
            or not isinstance(gates, dict) or not gates
            or any(value is not True for value in gates.values())):
        raise ValueError("B2 manifest is not fully frozen with every freeze gate passing")
    return {
        "manifest_frozen": True,
        "threshold_calibration_permitted": True,
        "all_freeze_gates_passed": True,
        "freeze_gate_count": len(gates),
    }


def _validate_source_provenance(manifest: dict, root: Path) -> dict:
    declared = manifest.get("source_files")
    expected_paths = {str(path.relative_to(ROOT)) for path in SOURCE_FILES}
    if not isinstance(declared, dict) or set(declared) != expected_paths:
        raise ValueError("slice manifest source_files do not match the required frozen B2 inputs")

    snapshots = {}
    base = root.resolve()
    for relative, metadata in declared.items():
        rel_path = Path(relative)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise ValueError("slice manifest source path escapes the repository")
        source_path = (base / rel_path).resolve()
        try:
            source_path.relative_to(base)
        except ValueError as exc:
            raise ValueError("slice manifest source path resolves outside the repository") from exc
        if not isinstance(metadata, dict) or not _sha_field(metadata.get("sha256")):
            raise ValueError("slice manifest has a missing or malformed source file digest: " + relative)
        try:
            content = source_path.read_bytes()
        except OSError as exc:
            raise ValueError("required slice source file is unavailable: " + relative) from exc
        if _sha(content) != metadata["sha256"]:
            raise ValueError("slice source file digest mismatch: " + relative)
        snapshots[relative] = content

    b2_relative = str(B2_MANIFEST.relative_to(ROOT))
    try:
        b2_manifest = json.loads(snapshots[b2_relative].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("frozen B2 manifest source is invalid JSON UTF-8") from exc
    if not isinstance(b2_manifest, dict):
        raise ValueError("frozen B2 manifest must be a JSON object")
    b2_snapshot = b2_manifest.get("knowledge_snapshot", {})
    if not isinstance(b2_snapshot, dict):
        raise ValueError("frozen B2 knowledge_snapshot must be a JSON object")
    freeze_status = _validate_b2_freeze_flags(b2_manifest)
    if (manifest.get("dataset_version") != DATASET_VERSION
            or b2_manifest.get("dataset_version") != DATASET_VERSION):
        raise ValueError("slice dataset_version does not match the frozen B2 dataset")
    if (not _sha_field(manifest.get("parent_b2_corpus_sha256"))
            or manifest.get("parent_b2_corpus_sha256") != b2_snapshot.get("corpus_sha256")):
        raise ValueError("slice parent B2 corpus digest does not match the frozen B2 manifest")
    expected_input_count = b2_snapshot.get("input_count")
    if type(expected_input_count) is not int or expected_input_count <= 0:
        raise ValueError("frozen B2 manifest has an invalid knowledge corpus input_count")
    try:
        current_corpus = b2.corpus_snapshot(root)
    except (Exception, SystemExit) as exc:
        raise ValueError("current knowledge corpus snapshot could not be recomputed") from exc
    if not isinstance(current_corpus, dict):
        raise ValueError("current knowledge corpus snapshot is malformed")
    actual_corpus_sha256 = current_corpus.get("corpus_sha256")
    actual_input_count = current_corpus.get("input_count")
    if (not _sha_field(actual_corpus_sha256)
            or actual_corpus_sha256 != manifest["parent_b2_corpus_sha256"]):
        raise ValueError("current knowledge corpus snapshot does not match the frozen B2 corpus")
    if type(actual_input_count) is not int or actual_input_count != expected_input_count:
        raise ValueError("current knowledge corpus input count does not match the frozen B2 manifest")
    return {
        "status": "PASS",
        "algorithm": "SHA-256",
        "expected_sha256": manifest["parent_b2_corpus_sha256"],
        "actual_sha256": actual_corpus_sha256,
        "input_count": actual_input_count,
        **freeze_status,
    }


def verify_slice_snapshot(slice_bytes: bytes, manifest_bytes: bytes, *, root: Path = ROOT) -> dict:
    """Hash and parse one immutable byte snapshot, then validate its frozen contract."""
    actual_sha256 = _sha(slice_bytes)
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("slice manifest must be valid UTF-8 JSON") from exc
    if not isinstance(manifest, dict):
        raise ValueError("slice manifest must be a JSON object")
    expected_sha256 = manifest.get("slice_sha256")
    if not _sha_field(expected_sha256):
        raise ValueError("slice manifest is missing a valid lowercase SHA-256 digest")
    if actual_sha256 != expected_sha256:
        raise ValueError("actual slice byte digest does not match slice manifest")

    try:
        samples = _parse_jsonl_bytes(slice_bytes, label="slice JSONL")
    except ValueError as exc:
        raise ValueError("slice JSONL is invalid: " + str(exc)) from exc

    if manifest.get("schema") != MANIFEST_SCHEMA:
        raise ValueError("unsupported slice manifest schema")
    if manifest.get("slice_schema") != SLICE_SCHEMA or manifest.get("slice_version") != SLICE_VERSION:
        raise ValueError("unsupported slice schema or version")
    if manifest.get("role") != "development_only_not_an_independent_holdout":
        raise ValueError("slice manifest role must remain a Calibration development slice")
    contract = manifest.get("integrity_contract")
    if contract != INTEGRITY_CONTRACT:
        raise ValueError("slice manifest integrity contract does not match this evaluator version")
    if manifest.get("class_counts") != EXPECTED_CLASS_COUNTS:
        raise ValueError("slice manifest class_counts differ from the versioned slice policy")
    if manifest.get("sample_count") != INTEGRITY_CONTRACT["sample_count"]:
        raise ValueError("slice manifest sample_count differs from the versioned slice policy")
    if manifest.get("fact_group_count") != INTEGRITY_CONTRACT["sample_count"]:
        raise ValueError("slice manifest fact_group_count differs from the isolated-group policy")
    if manifest.get("validation_rows_used") != 0 or manifest.get("validation_fact_groups_used") != 0:
        raise ValueError("the development slice must not contain Validation samples or groups")
    if manifest.get("labels_changed") is not False or manifest.get("candidate_answers_copied") is not False:
        raise ValueError("slice manifest must preserve labels and exclude candidate answers")

    corpus_integrity = _validate_source_provenance(manifest, root)
    if len(samples) != manifest["sample_count"]:
        raise ValueError("actual slice row count does not match declared sample_count")

    required_ids = []
    group_ids = []
    slice_reviewers = set()
    class_counts = Counter()
    for row_number, row in enumerate(samples, 1):
        missing = ROW_REQUIRED_FIELDS - set(row)
        if missing:
            raise ValueError(f"slice row {row_number} is missing required fields: {', '.join(sorted(missing))}")
        if row["schema"] != SLICE_SCHEMA or row["slice_version"] != SLICE_VERSION:
            raise ValueError(f"slice row {row_number} has a schema/version mismatch")
        if row["dataset_version"] != DATASET_VERSION:
            raise ValueError(f"slice row {row_number} has a dataset_version mismatch")
        if row["b2_corpus_sha256"] != manifest["parent_b2_corpus_sha256"]:
            raise ValueError(f"slice row {row_number} has a B2 corpus digest mismatch")
        sample_id = row["sample_id"]
        fact_group_id = row["fact_group_id"]
        if not isinstance(sample_id, str) or not sample_id.strip():
            raise ValueError(f"slice row {row_number} has a missing or invalid sample_id")
        if not isinstance(fact_group_id, str) or not fact_group_id.strip():
            raise ValueError(f"slice row {row_number} has a missing or invalid fact_group_id")
        if not isinstance(row["query"], str) or not row["query"].strip():
            raise ValueError(f"slice row {row_number} has a missing or invalid query")
        if row["knowledge_answerability"] not in EXPECTED_CLASS_COUNTS:
            raise ValueError(f"slice row {row_number} has an unknown answerability class")
        if row["expected_dispositions"] != EXPECTED_DISPOSITIONS[row["knowledge_answerability"]]:
            raise ValueError(f"slice row {row_number} has invalid expected dispositions")
        if (row["source_split"] != "calibration" or row["evaluation_role"] != "development_slice"
                or row["validation_used"] is not False):
            raise ValueError(f"slice row {row_number} violates the Calibration-only development role")
        if not isinstance(row["single_reviewer_id"], str) or not row["single_reviewer_id"].strip():
            raise ValueError(f"slice row {row_number} has a missing single_reviewer_id")
        slice_reviewers.add(row["single_reviewer_id"])
        if not isinstance(row["evidence_refs"], list) or not isinstance(row["evidence_gap"], list):
            raise ValueError(f"slice row {row_number} evidence fields must be arrays")
        for evidence in row["evidence_refs"]:
            evidence_path = Path(evidence.get("path", "")) if isinstance(evidence, dict) else Path("")
            if (not isinstance(evidence, dict) or not isinstance(evidence.get("path"), str)
                    or not evidence["path"].startswith("knowledge/")
                    or evidence_path.is_absolute() or ".." in evidence_path.parts
                    or not isinstance(evidence.get("game_version"), str)
                    or not isinstance(evidence.get("line_ranges"), list)
                    or not evidence["line_ranges"]):
                raise ValueError(f"slice row {row_number} has an invalid evidence reference")
            for line_range in evidence["line_ranges"]:
                if (not isinstance(line_range, list) or len(line_range) != 2
                        or any(type(value) is not int for value in line_range)
                        or line_range[0] < 1 or line_range[1] < line_range[0]):
                    raise ValueError(f"slice row {row_number} has an invalid evidence line range")
        required_ids.append(sample_id)
        group_ids.append(fact_group_id)
        class_counts[row["knowledge_answerability"]] += 1

    if len(set(required_ids)) != len(required_ids):
        raise ValueError("slice sample IDs must be unique")
    if len(set(group_ids)) != len(group_ids):
        raise ValueError("slice Fact Groups must be present and unique")
    if len(slice_reviewers) != 1:
        raise ValueError("slice must preserve its single-reviewer provenance")
    actual_class_counts = {label: class_counts[label] for label in EXPECTED_CLASS_COUNTS}
    if actual_class_counts != EXPECTED_CLASS_COUNTS or actual_class_counts != manifest["class_counts"]:
        raise ValueError("actual slice class distribution differs from the declared 5-per-class policy")
    if len(set(group_ids)) != manifest["fact_group_count"]:
        raise ValueError("actual Fact Group count does not match slice manifest")

    sample_ids_sha256 = _digest_ids(required_ids)
    fact_group_ids_sha256 = _digest_ids(sorted(group_ids))
    if not _sha_field(manifest.get("sample_ids_sha256")) or manifest["sample_ids_sha256"] != sample_ids_sha256:
        raise ValueError("slice sample ID digest is missing, malformed, or mismatched")
    if (not _sha_field(manifest.get("fact_group_ids_sha256"))
            or manifest["fact_group_ids_sha256"] != fact_group_ids_sha256):
        raise ValueError("slice Fact Group digest is missing, malformed, or mismatched")

    return {
        "samples": samples,
        "manifest": manifest,
        "slice_sha256": actual_sha256,
        "sample_ids_sha256": sample_ids_sha256,
        "fact_group_ids_sha256": fact_group_ids_sha256,
        "class_counts": actual_class_counts,
        "fact_group_count": len(set(group_ids)),
        "b2_corpus_integrity": corpus_integrity,
    }


def _has_sensitive_key(value: object) -> bool:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).casefold().replace("-", "_")
            if (normalized in SENSITIVE_KEYS
                    or any(normalized.endswith("_" + part) for part in SENSITIVE_KEYS)
                    or _has_sensitive_key(child)):
                return True
    elif isinstance(value, list):
        return any(_has_sensitive_key(child) for child in value)
    return False


def _version_tokens(value: object) -> set[str]:
    if not isinstance(value, str):
        return set()
    return {part.strip() for part in value.split("+") if part.strip()}


def _ranges_overlap(start: int, end: int, ranges: list[list[int]]) -> bool:
    return any(start <= ref_end and end >= ref_start for ref_start, ref_end in ranges)


def _safe_document_path(value: object, root: Path) -> tuple[Path | None, str | None]:
    if not isinstance(value, str) or not value.startswith("knowledge/"):
        return None, "citation path must be a repository-relative knowledge/ path"
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts:
        return None, "citation path escapes the repository"
    base = root.resolve()
    target = (base / relative).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None, "citation path resolves outside the repository"
    if not target.is_file():
        return None, "citation file does not exist"
    return target, None


def _validate_citation(citation: dict, sample: dict, root: Path) -> dict:
    path = citation.get("path")
    target, path_error = _safe_document_path(path, root)
    start, end = citation.get("line_start"), citation.get("line_end")
    if type(start) is not int or type(end) is not int or start < 1 or end < start:
        range_valid = False
        range_error = "line_start/line_end must be positive ordered integers"
    elif target is None:
        range_valid = False
        range_error = path_error
    else:
        try:
            line_count = len(target.read_text(encoding="utf-8").splitlines())
            range_valid = end <= line_count
            range_error = None if range_valid else f"line_end exceeds document line count ({line_count})"
        except (OSError, UnicodeError) as exc:
            range_valid = False
            range_error = f"document could not be read as UTF-8: {type(exc).__name__}"

    version = citation.get("game_version")
    version_present = isinstance(version, str) and bool(version.strip())
    evidence_refs = [ref for ref in sample.get("evidence_refs", []) if ref.get("path") == path]
    overlapping = [ref for ref in evidence_refs if _ranges_overlap(
        start if type(start) is int else -1,
        end if type(end) is int else -1,
        ref.get("line_ranges", []),
    )]
    version_tokens = _version_tokens(version)
    version_match = any(version_tokens & _version_tokens(ref.get("game_version")) for ref in overlapping)
    if not evidence_refs:
        reference_status = "NOT_IN_SLICE_EVIDENCE"
    elif not overlapping:
        reference_status = "ANCHOR_NOT_IN_SLICE_EVIDENCE"
    elif not version_present or not version_match:
        reference_status = "VERSION_MISMATCH"
    else:
        reference_status = "MATCH"
    return {
        "path": path,
        "line_start": start,
        "line_end": end,
        "game_version": version,
        "path_exists": target is not None,
        "line_range_valid": range_valid,
        "path_range_error": path_error or range_error,
        "reference_status": reference_status,
        "anchor_overlaps_frozen_evidence": bool(overlapping),
        "version_matches_frozen_evidence": bool(version_match),
    }


def _validate_run_manifest(manifest: dict, snapshot: dict, answers_sha256: str) -> None:
    if _has_sensitive_key(manifest):
        raise ValueError("run manifest contains a credential-like field; store no credentials here")
    required = (
        "model_id", "model_revision", "prompt_id", "prompt_version", "prompt_sha256",
        "dataset_version", "slice_schema", "slice_version", "slice_sha256", "sample_ids_sha256",
        "fact_group_ids_sha256", "parent_b2_corpus_sha256", "answers_sha256", "generated_at_utc",
    )
    missing = [key for key in required if not manifest.get(key)]
    if missing:
        raise ValueError("run manifest is missing required fields: " + ", ".join(missing))
    expected = snapshot["manifest"]
    for field in ("slice_schema", "slice_version", "dataset_version", "parent_b2_corpus_sha256"):
        if manifest[field] != expected.get(field):
            raise ValueError(f"run manifest {field} does not match the verified slice")
    for field in ("slice_sha256", "sample_ids_sha256", "fact_group_ids_sha256"):
        if not _sha_field(manifest[field]) or manifest[field] != snapshot[field]:
            raise ValueError(f"run manifest {field} does not match the actual slice snapshot")
    if not _sha_field(manifest["answers_sha256"]) or manifest["answers_sha256"] != answers_sha256:
        raise ValueError("run manifest answers_sha256 does not match the actual answer output bytes")
    if not re.fullmatch(r"[0-9a-f]{64}", str(manifest["prompt_sha256"])):
        raise ValueError("prompt_sha256 must be a lowercase SHA-256 hex digest")


def _slice_run_binding(snapshot: dict) -> dict:
    manifest = snapshot["manifest"]
    return {
        "slice_integrity": {
            "status": "PASS",
            "algorithm": "SHA-256",
            "expected_sha256": manifest["slice_sha256"],
            "actual_sha256": snapshot["slice_sha256"],
            "hash_and_parse_same_byte_snapshot": True,
        },
        "slice_identity": {
            "slice_schema": manifest["slice_schema"],
            "slice_version": manifest["slice_version"],
            "dataset_version": manifest["dataset_version"],
            "parent_b2_corpus_sha256": manifest["parent_b2_corpus_sha256"],
            "sample_count": len(snapshot["samples"]),
            "sample_ids_sha256": snapshot["sample_ids_sha256"],
            "class_counts": snapshot["class_counts"],
            "fact_group_count": snapshot["fact_group_count"],
            "fact_group_ids_sha256": snapshot["fact_group_ids_sha256"],
            "validation_rows_used": manifest["validation_rows_used"],
        },
        "b2_corpus_integrity": snapshot["b2_corpus_integrity"],
        "evaluator_version": EVALUATOR_VERSION,
    }


def _evaluate_verified_snapshot(
    snapshot: dict,
    answers: list[dict] | None,
    run_manifest: dict | None,
    *,
    answers_sha256: str | None = None,
    root: Path = ROOT,
) -> dict:
    samples = snapshot["samples"]
    slice_manifest = snapshot["manifest"]
    sample_by_id = {row["sample_id"]: row for row in samples}
    if answers is None:
        if run_manifest is not None:
            raise ValueError("a run manifest without actual answer outputs cannot be evaluated")
        return {
            "schema": "final-answer-quality-evaluation/v1",
            "status": "NOT_RUN",
            **_slice_run_binding(snapshot),
            "slice_version": slice_manifest.get("slice_version"),
            "slice_sha256": snapshot["slice_sha256"],
            "parent_b2_corpus_sha256": slice_manifest.get("parent_b2_corpus_sha256"),
            "sample_count": len(samples),
            "answer_count": 0,
            "reason": "No real final-answer generation outputs were supplied; no outputs were simulated.",
            "metrics": {
                "route_compliance": {"status": "NOT_RUN"},
                "answer_correctness": {"status": "NOT_RUN"},
                "citation_path_range_and_anchor": {"status": "NOT_RUN"},
                "faithfulness_unsupported_claims": {"status": "NOT_RUN"},
            },
            "model_judge": "not used; human evidence review is required",
            "items": [],
        }
    if run_manifest is None:
        raise ValueError("run_manifest is required when real answer outputs are supplied")
    if not _sha_field(answers_sha256):
        raise ValueError("actual answer output byte digest is missing or invalid")
    _validate_run_manifest(run_manifest, snapshot, answers_sha256)

    answer_by_id = {}
    for answer in answers:
        sample_id = answer.get("sample_id")
        if sample_id not in sample_by_id:
            raise ValueError("answer output references a sample outside this slice: " + str(sample_id))
        if sample_id in answer_by_id:
            raise ValueError("answer outputs contain a duplicate sample_id: " + str(sample_id))
        if answer.get("disposition") not in DISPOSITIONS:
            raise ValueError("answer disposition must be answer, abstain, or clarify")
        if not isinstance(answer.get("final_answer"), str):
            raise ValueError("answer output must contain final_answer text")
        if not isinstance(answer.get("citations", []), list) or not isinstance(answer.get("claims", []), list):
            raise ValueError("citations and claims must be arrays")
        answer_by_id[sample_id] = answer

    items = []
    reviewers = set()
    correctness_counts = Counter()
    route_counts = Counter()
    citation_count = 0
    valid_path_range_count = 0
    aligned_count = 0
    claim_counts = Counter()
    reviewed_claim_count = 0
    for sample_id, answer in answer_by_id.items():
        sample = sample_by_id[sample_id]
        disposition = answer["disposition"]
        expected = sample.get("expected_dispositions", [])
        route_match = disposition in expected
        route_counts["matched" if route_match else "mismatched"] += 1
        citations = [_validate_citation(item, sample, root) for item in answer.get("citations", [])]
        citation_count += len(citations)
        valid_path_range_count += sum(item["path_exists"] and item["line_range_valid"] for item in citations)
        aligned_count += sum(item["reference_status"] == "MATCH" for item in citations)

        review = answer.get("manual_review") or {}
        correctness = review.get("answer_correctness", "unreviewed")
        if correctness not in CORRECTNESS_LABELS | {"unreviewed"}:
            raise ValueError("answer_correctness must be correct_complete, correct_incomplete, incorrect, or unreviewed")
        raw_claims = answer.get("claims", [])
        has_reviewed_claim = any(
            claim.get("support_status", "unreviewed") in CLAIM_SUPPORT_LABELS for claim in raw_claims
        )
        if correctness in CORRECTNESS_LABELS or has_reviewed_claim:
            reviewer_id = review.get("reviewer_id")
            reviewed_at = review.get("reviewed_at")
            if not reviewer_id or not reviewed_at:
                raise ValueError("completed manual review requires reviewer_id and reviewed_at")
            reviewers.add(reviewer_id)
        if correctness in CORRECTNESS_LABELS:
            correctness_counts[correctness] += 1

        claims = []
        for claim in raw_claims:
            indices = claim.get("citation_indices", [])
            if not isinstance(indices, list) or any(type(index) is not int or index < 0 or index >= len(citations)
                                                    for index in indices):
                raise ValueError("claim citation_indices must refer to citations in the same answer")
            support = claim.get("support_status", "unreviewed")
            if support not in CLAIM_SUPPORT_LABELS | {"unreviewed"}:
                raise ValueError("claim support_status must be supported, unsupported, uncertain, or unreviewed")
            if support in CLAIM_SUPPORT_LABELS:
                claim_counts[support] += 1
                reviewed_claim_count += 1
            claim_text = str(claim.get("text", ""))
            claims.append({
                "text": claim_text,
                "citation_indices": indices,
                "has_citation": bool(indices),
                "numeric_or_version_claim": bool(HIGH_RISK_PATTERN.search(claim_text)),
                "support_status": support,
            })

        items.append({
            "sample_id": sample_id,
            "route_compliance": "PASS" if route_match else "FAIL",
            "expected_dispositions": expected,
            "actual_disposition": disposition,
            "answer_correctness": correctness,
            "citations": citations,
            "claims": claims,
        })

    if len(reviewers) > 1:
        raise ValueError("single-reviewer policy violation: answer outputs contain multiple reviewers")
    missing_ids = sorted(set(sample_by_id) - set(answer_by_id))
    answer_count = len(answer_by_id)
    correctness_total = sum(correctness_counts.values())
    citation_rate = lambda count: count / citation_count if citation_count else None
    return {
        "schema": "final-answer-quality-evaluation/v1",
        "status": "RUN" if not missing_ids else "INCOMPLETE",
        **_slice_run_binding(snapshot),
        "slice_version": slice_manifest.get("slice_version"),
        "slice_sha256": snapshot["slice_sha256"],
        "parent_b2_corpus_sha256": slice_manifest.get("parent_b2_corpus_sha256"),
        "answers_sha256": answers_sha256,
        "answer_output_integrity": {
            "status": "PASS",
            "algorithm": "SHA-256",
            "expected_sha256": run_manifest["answers_sha256"],
            "actual_sha256": answers_sha256,
            "hash_and_parse_same_byte_snapshot": True,
        },
        "sample_count": len(samples),
        "answer_count": answer_count,
        "missing_sample_ids": missing_ids,
        "run_manifest": {
            key: run_manifest.get(key) for key in (
                "model_id", "model_revision", "prompt_id", "prompt_version", "prompt_sha256",
                "generated_at_utc", "dataset_version", "slice_schema", "slice_version",
                "parent_b2_corpus_sha256", "slice_sha256", "sample_ids_sha256",
                "fact_group_ids_sha256", "answers_sha256",
            )
        },
        "metrics": {
            "route_compliance": {
                "status": "RUN" if answer_count else "NOT_RUN",
                "evaluated_count": answer_count,
                "matched": route_counts["matched"],
                "mismatched": route_counts["mismatched"],
                "accuracy": route_counts["matched"] / answer_count if answer_count else None,
            },
            "answer_correctness": {
                "status": "RUN" if correctness_total else "NOT_REVIEWED",
                "reviewed_count": correctness_total,
                "correct_complete": correctness_counts["correct_complete"],
                "correct_incomplete": correctness_counts["correct_incomplete"],
                "incorrect": correctness_counts["incorrect"],
            },
            "citation_path_range_and_anchor": {
                "status": "RUN" if citation_count else "NO_CITATIONS",
                "citation_count": citation_count,
                "path_and_line_range_valid_count": valid_path_range_count,
                "path_and_line_range_valid_rate": citation_rate(valid_path_range_count),
                "frozen_evidence_anchor_and_version_match_count": aligned_count,
                "frozen_evidence_anchor_and_version_match_rate": citation_rate(aligned_count),
                "semantic_claim_support": "requires manual single-reviewer assessment",
            },
            "faithfulness_unsupported_claims": {
                "status": "RUN" if reviewed_claim_count else "NOT_REVIEWED",
                "reviewed_claim_count": reviewed_claim_count,
                "supported": claim_counts["supported"],
                "unsupported": claim_counts["unsupported"],
                "uncertain": claim_counts["uncertain"],
                "numeric_or_version_claims_require_evidence_review": True,
            },
        },
        "manual_reviewer_count": len(reviewers),
        "model_judge": "not used; it cannot replace evidence or the single human reviewer",
        "items": items,
    }


def evaluate_files(
    slice_path: Path = SLICE_OUTPUT,
    slice_manifest_path: Path = MANIFEST_OUTPUT,
    answers_path: Path | None = None,
    run_manifest_path: Path | None = None,
    *,
    root: Path = ROOT,
) -> dict:
    # Read the slice once. Its digest and parsed rows are both derived from this byte snapshot.
    snapshot = verify_slice_snapshot(slice_path.read_bytes(), slice_manifest_path.read_bytes(), root=root)
    if answers_path is None:
        if run_manifest_path is not None:
            raise ValueError("--run-manifest requires --answers")
        answers = None
        answers_sha256 = None
        run_manifest = None
    else:
        answers_bytes = answers_path.read_bytes()
        answers_sha256 = _sha(answers_bytes)
        answers = _parse_jsonl_bytes(answers_bytes, label="answer JSONL")
        if run_manifest_path:
            try:
                run_manifest = json.loads(run_manifest_path.read_bytes().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("run manifest must be valid UTF-8 JSON") from exc
            if not isinstance(run_manifest, dict):
                raise ValueError("run manifest must be a JSON object")
        else:
            run_manifest = None
    return _evaluate_verified_snapshot(
        snapshot, answers, run_manifest, answers_sha256=answers_sha256, root=root
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slice", type=Path, default=SLICE_OUTPUT)
    parser.add_argument("--slice-manifest", type=Path, default=MANIFEST_OUTPUT)
    parser.add_argument("--answers", type=Path)
    parser.add_argument("--run-manifest", type=Path)
    parser.add_argument("--out", type=Path, default=REPORT_OUTPUT)
    args = parser.parse_args()
    protected_paths = [args.slice, args.slice_manifest, args.answers, args.run_manifest]
    if any(path is not None and args.out.resolve() == path.resolve() for path in protected_paths):
        raise ValueError("report output path must not overwrite a slice or evaluation input")
    report = evaluate_files(args.slice, args.slice_manifest, args.answers, args.run_manifest)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "status": report["status"],
        "slice_version": report["slice_version"],
        "sample_count": report["sample_count"],
        "answer_count": report["answer_count"],
        "out": str(args.out),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
