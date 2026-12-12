#!/usr/bin/env python3
"""Build the v2.1 source-based correction for the v6 C2 evidence manifest.

This correction preserves the prior v1/v2 evidence history. The prior v1
retrieval results were available before this source review, so this is not a
blind ranking experiment. B2 references remain embedded unchanged as
historical provenance, with their file and exact source-range digests.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SLICE = ROOT / "tests/kbruntime/final_answer_quality_slice_v1.jsonl"
OUTPUT = ROOT / "tests/kbruntime/final_answer_quality_slice_canonical_en_v6_evidence_v2_1.json"
B2_SOURCE_REVISION = "50fafb40beecf8caff48fe90d84fb8b8b57dd058"
CANDIDATE_SOURCE_REVISION = "5f8cbf4bc915780c3235c944a69babed0ee0d1fc"
B2_CORPUS_SHA256 = "6319a0a6bb8a73068c811074a972de7d37cb3182b7b4fa70a1b715b5aeb41e99"
CANDIDATE_CORPUS_VERSION = "canonical-en-v6"
CANDIDATE_CORPUS_SHA256 = "152d3f990c1a44fdf740398f044bccf38a2b574153ddfe87042b2f2125a933aa"
CANDIDATE_RETRIEVAL_INPUT_SHA256 = "98b8a63067bf3dccd55d79b3cd55a16ce56ad15d59e87082dcb9099f82f62153"
REVIEWER = "reviewer-01"
PRIOR_ARTIFACTS = {
    "v1": {
        "manifest_path": "tests/kbruntime/final_answer_quality_slice_canonical_en_v6_evidence.json",
        "manifest_sha256": "57c4f942e68ac30d47a73a8618af1af580c76697600b1c80deba3a770075d07b",
        "report_path": "docs/issue-55-c2-canonical-en-v6-report-v1.json",
        "report_sha256": "595991f76193f2c7018ea5e996b2c6e8e5d57141e1de7daed5b7e106e11a1642",
    },
    "v2": {
        "manifest_path": "tests/kbruntime/final_answer_quality_slice_canonical_en_v6_evidence_v2.json",
        "manifest_sha256": "ff28946594bc699e70f3a0d0fb531b4146207602b42f27a7a61269354c5adbf3",
        "report_path": "docs/issue-55-c2-canonical-en-v6-report-v2.json",
        "report_sha256": "cd2049a8c2446d92378c212ef5af469e7af2b5cc6137096c2fa9d7014a553515",
    },
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _line_bytes(raw: bytes, start: int, end: int) -> bytes:
    lines = raw.splitlines(keepends=True)
    if start < 1 or end < start or end > len(lines):
        raise ValueError(f"invalid source range {start}-{end} for {len(lines)} lines")
    return b"".join(lines[start - 1:end])


def _git_source(revision: str, path: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(ROOT), "show", f"{revision}:{path}"])


def _original_reference(reference: dict) -> dict:
    path = reference["path"]
    original_bytes = _git_source(B2_SOURCE_REVISION, path)
    result = {
        "path": path,
        "evidence_role": reference.get("evidence_role"),
        "game_version": reference.get("game_version"),
        "interpretation_index": reference.get("interpretation_index"),
        "source_revision": B2_SOURCE_REVISION,
        "file_sha256": _sha(original_bytes),
        "source_ranges": [],
    }
    for start, end in reference.get("line_ranges", []):
        result["source_ranges"].append({
            "start": start,
            "end": end,
            "content_sha256": _sha(_line_bytes(original_bytes, start, end)),
        })
    if reference.get("selector") is not None:
        result["selector"] = reference["selector"]
    return result


def _candidate_reference(*, path: str, document_id: str, line_range: tuple[int, int],
                         role: str, rationale: str,
                         baseline_ref_indexes: list[int]) -> dict:
    source = (ROOT / path).read_bytes()
    text = source.decode("utf-8")
    match = re.search(r"(?m)^id:\s*['\"]?([A-Za-z0-9._-]+)['\"]?\s*$", text)
    actual_id = match.group(1) if match else None
    if actual_id != document_id:
        raise ValueError(f"stable document ID mismatch for {path}: {actual_id!r}")
    start, end = line_range
    return {
        "document_id": document_id,
        "path": path,
        "source_file_sha256": _sha(source),
        "selector": None,
        "line_range": {"start": start, "end": end, "unit": "source_line"},
        "content_sha256": _sha(_line_bytes(source, start, end)),
        "evidence_role": role,
        "baseline_ref_indexes": baseline_ref_indexes,
        "source_range_verified_for_candidate_manifest": True,
        "adjudication_rationale": rationale,
    }


MAPPED = {
    "BENCH.0002": [
        ("knowledge/01-execution/E01-execution-model-and-budget.md", "EXEC.MODEL.001", (98, 98),
         "direct_active_kb_support", "The source-anchor table states the LogicBlock default instructionsPerTick=1.", [0]),
    ],
    "BENCH.0003": [
        ("knowledge/01-execution/E01-execution-model-and-budget.md", "EXEC.MODEL.001", (98, 98),
         "direct_active_kb_support", "The source-anchor table states maxInstructionScale=5.", [0]),
        ("knowledge/06-mlog/M01-execution-model-overview.md", "MLOG.EXEC.001", (78, 78),
         "direct_active_kb_support", "The overview independently states maxInstructionScale=5.", [1]),
    ],
    "BENCH.0004": [
        ("knowledge/01-execution/E01-execution-model-and-budget.md", "EXEC.MODEL.001", (68, 74),
         "direct_active_kb_support", "The model table gives normal/world maxInstructionsPerTick values and the adjacent note explains its setrate ceiling.", [0]),
        ("knowledge/01-execution/E01-execution-model-and-budget.md", "EXEC.MODEL.001", (98, 98),
         "direct_active_kb_support", "The source-anchor row states the normal LogicBlock default maxInstructionsPerTick=40; this is separate from the world override.", [1]),
    ],
    "BENCH.0009": [
        ("knowledge/06-mlog/M03-control-flow.md", "MLOG.FLOW.001", (89, 89),
         "direct_active_kb_support", "The stop row states that @counter is decremented before yield and the processor stops.", [0]),
    ],
    "BENCH.0010": [
        ("knowledge/01-execution/E04-timing-and-wait-precision.md", "EXEC.TIME.001", (25, 25),
         "direct_active_kb_support", "The opening statement explicitly says wait takes seconds.", [0]),
    ],
    "AMB-V1-001": [
        ("knowledge/02-world/W09-terrain.md", "WORLD.TERRAIN.001", (61, 62),
         "challenge_interpretation", "The two water-floor cases distinguish deep-water drowning from shallow-water never drowning.", [0, 1]),
    ],
    "AMB-V1-002": [
        ("knowledge/02-world/W09-terrain.md", "WORLD.TERRAIN.001", (67, 73),
         "challenge_interpretation", "The terrain class table and constructor explanation distinguish destructible props from static walls.", [0, 1]),
    ],
    "AMB-V1-003": [
        ("knowledge/02-world/W08-payloads.md", "WORLD.PAYLOAD.001", (44, 53),
         "challenge_interpretation", "This range separates block size from unit hitSize and states the 24 px conveyor threshold; both interpretations remain represented separately.", [0, 1]),
    ],
    "AMB-V1-004": [
        ("knowledge/02-world/W08-payloads.md", "WORLD.PAYLOAD.001", (74, 75),
         "challenge_interpretation", "This range gives both constructor generations and the v159.3/v160.7 large-constructor buildSpeed difference.", [0, 1]),
    ],
    "AMB-V1-005": [
        ("knowledge/02-world/W05-heat.md", "WORLD.HEAT.001", (49, 62),
         "challenge_interpretation", "The heat formula and edge-contact example show that the received amount depends on contact geometry; a single number cannot be inferred without placement details.", [0, 1]),
    ],
}

UNAVAILABLE = {
    "BENCH.0035": {
        "status": "unavailable",
        "reason": "The current M02 article documents case sensitivity, built-in lookup, and assignment, but does not define the legal identifier character set. The B2 range is not equivalent evidence.",
        "context": [("knowledge/06-mlog/M02-variables-and-scope.md", "MLOG.VAR.001", (60, 61),
                     "The current article provides related naming/scope context only.")],
    },
    "BENCH.0084": {
        "status": "no_evidence",
        "reason": "The frozen B2 sample has no evidence reference; current v6 corpus inspection found no indexed article documenting cross-team MemoryBuild read/write behavior.",
        "context": [],
    },
    "BENCH.0100": {
        "status": "unavailable",
        "reason": "M06 lists sync among unit/player instructions and E02 recommends sync for processor ordering, but neither current article establishes multiplayer replication semantics for a variable to other players. The B2 context is not equivalent.",
        "context": [("knowledge/06-mlog/M06-world-interaction.md", "MLOG.WORLD.001", (90, 90),
                     "The command list names sync but gives no replication semantics."),
                    ("knowledge/01-execution/E02-instruction-semantics-pitfalls.md", "EXEC.TRAP.001", (59, 59),
                     "The article discusses processor ordering only, not client replication.")],
    },
    "BENCH.0102": {
        "status": "unavailable",
        "reason": "M05 documents draw commands, buffer capacities, and the GraphicsType enum, but has no maxSides default; the B2 checked-context range is not answer evidence.",
        "context": [("knowledge/06-mlog/M05-drawing-and-text.md", "MLOG.DRAW.001", (108, 118),
                     "The current article's drawing capacities and source anchors are related context only." )],
    },
    "BENCH.0205": {
        "status": "unavailable",
        "reason": "W01 identifies block_attrs.json as an attribute subset but does not enumerate accepts values; tools/block_attrs.json is outside the pinned Knowledge search corpus.",
        "context": [("knowledge/02-world/W01-blocks-multiblock-anchor.md", "WORLD.BLOCKS.001", (133, 134),
                     "The current article names the subset but does not list its accepts field values.")],
    },
}


def main() -> int:
    raw_slice = SLICE.read_bytes()
    samples = [json.loads(line) for line in raw_slice.decode("utf-8").splitlines() if line.strip()]
    if len(samples) != 15 or any(sample.get("source_split") != "calibration" for sample in samples):
        raise ValueError("expected the unchanged 15-row Calibration slice")
    rows = []
    for sample in samples:
        sid = sample["sample_id"]
        original_refs = [_original_reference(ref) for ref in sample.get("evidence_refs", [])]
        candidate_refs = [
            _candidate_reference(path=path, document_id=document_id, line_range=line_range,
                                 role=role, rationale=rationale,
                                 baseline_ref_indexes=baseline_indexes)
            for path, document_id, line_range, role, rationale, baseline_indexes
            in MAPPED.get(sid, [])
        ]
        baseline_reference_dispositions = []
        for baseline_ref_index, original_reference in enumerate(original_refs):
            candidate_reference_indexes = [
                candidate_index for candidate_index, candidate_reference in enumerate(candidate_refs)
                if baseline_ref_index in candidate_reference["baseline_ref_indexes"]
            ]
            if candidate_reference_indexes:
                disposition = {
                    "baseline_ref_index": baseline_ref_index,
                    "status": "mapped",
                    "candidate_reference_indexes": candidate_reference_indexes,
                    "rationale": "Mapped to source-range-verified candidate evidence reference(s).",
                }
            else:
                disposition = {
                    "baseline_ref_index": baseline_ref_index,
                    "status": "not_equivalent",
                    "candidate_reference_indexes": [],
                    "rationale": UNAVAILABLE.get(sid, {}).get(
                        "reason", "No source-verified candidate evidence reference preserves this historical reference."),
                }
            baseline_reference_dispositions.append(disposition)
        context_refs = [
            _candidate_reference(path=path, document_id=document_id, line_range=line_range,
                                 role="related_active_kb_context_not_sufficient",
                                 rationale=rationale, baseline_ref_indexes=[])
            for path, document_id, line_range, rationale
            in UNAVAILABLE.get(sid, {}).get("context", [])
        ]
        adjudication = UNAVAILABLE.get(sid)
        if adjudication is None:
            status, reason = "mapped", "Candidate evidence ranges were checked against v6 source bytes for this source-based correction; prior v1 retrieval results were already available."
        else:
            status, reason = adjudication["status"], adjudication["reason"]
        rows.append({
            "sample_id": sid,
            "b2_knowledge_answerability": sample["knowledge_answerability"],
            "b2_expected_dispositions": sample["expected_dispositions"],
            "b2_evidence_refs": original_refs,
            "baseline_reference_dispositions": baseline_reference_dispositions,
            "candidate_adjudication": {"status": status, "reason": reason,
                                       "reviewer_id": REVIEWER},
            "candidate_evidence_refs": candidate_refs,
            "candidate_context_refs_not_scored": context_refs,
        })
    result = {
        "schema": "issue55-c2-candidate-evidence-manifest/v2",
        "manifest_version": "canonical-en-v6-c2-evidence-v2.1.0",
        "evaluation_role": "calibration",
        "validation_used": False,
        "adjudication_method": "source_based_correction_preserving_prior_v1_results",
        "single_reviewer_id": REVIEWER,
        "prior_v1_retrieval_results_available_before_source_correction": True,
        "candidate_rank_blinding_claimed": False,
        "preserved_prior_artifacts": PRIOR_ARTIFACTS,
        "baseline": {
            "slice_path": "tests/kbruntime/final_answer_quality_slice_v1.jsonl",
            "slice_sha256": _sha(raw_slice),
            "sample_count": len(samples),
            "corpus_version": "knowledge-quality-b2-v1.0.0",
            "corpus_sha256": B2_CORPUS_SHA256,
            "source_revision": B2_SOURCE_REVISION,
            "answerability_labels_unchanged": True,
        },
        "candidate": {
            "corpus_version": CANDIDATE_CORPUS_VERSION,
            "corpus_sha256": CANDIDATE_CORPUS_SHA256,
            "retrieval_input_sha256": CANDIDATE_RETRIEVAL_INPUT_SHA256,
            "source_revision": CANDIDATE_SOURCE_REVISION,
            "source_worktree_dirty_at_adjudication": False,
            "index_admission": "non_admitted_calibration_experiment",
        },
        "rows": rows,
    }
    OUTPUT.write_bytes((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(json.dumps({"path": OUTPUT.relative_to(ROOT).as_posix(),
                      "sha256": _sha(OUTPUT.read_bytes()), "rows": len(rows),
                      "mapped": sum(row["candidate_adjudication"]["status"] == "mapped" for row in rows),
                      "unavailable": sum(row["candidate_adjudication"]["status"] == "unavailable" for row in rows),
                      "no_evidence": sum(row["candidate_adjudication"]["status"] == "no_evidence" for row in rows)},
                     indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
