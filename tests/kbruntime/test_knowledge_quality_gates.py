"""Targeted checks for B1 single-reviewer and class-distribution gates."""
from __future__ import annotations

import sys
import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "kbruntime"))

from analyze_quality_thresholds import analyze
from build_quality_manifest import (build, knowledge_snapshot_blockers,
                                   validate_historical_evidence)


def sample(label: str, value: float) -> dict:
    return {
        "knowledge_answerability": label,
        "split": "calibration",
        "signals": {
            "top1_raw_score": value,
            "score_margin": value,
            "top1_cosine": value,
            "top2_cosine": value,
            "candidate_term_coverage": value,
        },
    }


class QualityGateTests(unittest.TestCase):
    def test_threshold_scan_keeps_ambiguous_and_out_of_scope_separate(self):
        samples = ([sample("answerable", 0.9) for _ in range(20)] +
                   [sample("unsupported", 0.2) for _ in range(20)] +
                   [sample("ambiguous", 0.5) for _ in range(20)] +
                   [sample("out_of_scope", 0.1) for _ in range(20)])
        result = analyze({"details": {"hybrid": samples}}, mode="hybrid",
                         manifest={"dataset_version": "test", "manifest_frozen": True,
                                   "threshold_calibration_permitted": True})

        self.assertEqual(result["status"], "scanned_no_policy_selected")
        self.assertEqual(result["unsupported"], 20)
        self.assertEqual(result["ambiguous_excluded"], 20)
        self.assertEqual(result["out_of_scope_excluded"], 20)
        self.assertIn("ambiguous and out_of_scope remain separate", result["evaluation_scope"])

    def test_threshold_scan_requires_ambiguous_minimum_without_merging_it(self):
        samples = ([sample("answerable", 0.9) for _ in range(20)] +
                   [sample("unsupported", 0.2) for _ in range(20)] +
                   [sample("ambiguous", 0.5) for _ in range(19)])
        result = analyze({"details": {"hybrid": samples}}, mode="hybrid",
                         manifest={"dataset_version": "test", "manifest_frozen": True,
                                   "threshold_calibration_permitted": True})

        self.assertEqual(result["status"], "insufficient_labels")
        self.assertEqual(result["ambiguous_excluded"], 19)
        self.assertEqual(result["unsupported"], 20)

    def test_threshold_scan_is_blocked_by_current_manifest(self):
        result = analyze({"details": {"hybrid": []}}, mode="hybrid", manifest=build())
        self.assertEqual(result["status"], "calibration_not_permitted")
        self.assertFalse(result["manifest_frozen"])

    def test_manifest_counts_benchmark_and_challenge_separately(self):
        result = build()

        self.assertFalse(result["manifest_frozen"])
        self.assertTrue(result["target_split_sizes_met"])
        self.assertEqual(result["review_governance"]["inter_rater_reliability"], "not_applicable")
        self.assertEqual(result["curator_review_split_label_counts"]["calibration"], {
            "ambiguous": 14, "answerable": 81, "unsupported": 31,
        })
        self.assertEqual(result["curator_review_split_label_counts"]["validation"], {
            "ambiguous": 11, "answerable": 100, "unsupported": 22,
        })
        self.assertEqual(result["curator_review_ledger_count"], 300)
        self.assertEqual(result["curator_review_knowledge_labels_assigned"], 259)
        self.assertEqual(result["review_candidate_split_counts"], {
            "calibration": 151, "validation": 149,
        })
        self.assertEqual(result["review_candidate_topic_group_count"], 96)
        self.assertIn("ambiguous", result["split_quality_requirements"]["minimum_per_label"])
        self.assertFalse(any("timestamps" in blocker for blocker in result["manifest_freeze_blockers"]))
        self.assertEqual(result["ambiguity_challenge"]["split_label_counts"], {
            "calibration": {"ambiguous": 6}, "validation": {"ambiguous": 9},
        })
        self.assertEqual(result["combined_split_label_counts"]["calibration"]["ambiguous"], 20)
        self.assertEqual(result["combined_split_label_counts"]["validation"]["ambiguous"], 20)
        self.assertFalse(any("mixed Knowledge snapshots" in blocker for blocker in result["manifest_freeze_blockers"]))
        self.assertEqual(result["unreviewed_candidate_count"], 0)

    def test_scored_rows_require_one_complete_clean_snapshot(self):
        now = "2026-12-03T00:00:00Z"
        snapshot = {"scope": "knowledge", "source_revision": "a" * 40,
                    "corpus_sha256": "b" * 64, "source_worktree_dirty": False}
        item = {"knowledge_answerability": "answerable",
                "review_governance": {"reviewed_at": now},
                "knowledge_corpus_snapshot": snapshot}
        alternate = dict(snapshot, corpus_sha256="c" * 64)
        rechecked = dict(item, adjudication_history=[
            {"superseded_by_reviewed_at": now, "readjudication_corpus": alternate},
        ])
        self.assertEqual(knowledge_snapshot_blockers([item, item]), [])
        self.assertEqual(knowledge_snapshot_blockers([rechecked, rechecked]), [])
        with self.subTest("mixed after evidence recheck"):
            self.assertRegex(knowledge_snapshot_blockers([item, rechecked])[0], "mixed")
        with self.subTest("same digest with different source revision"):
            other = dict(item, knowledge_corpus_snapshot=dict(snapshot, source_revision="f" * 40))
            self.assertRegex(knowledge_snapshot_blockers([item, other])[0], "mixed")
        with self.subTest("missing or dirty provenance"):
            dirty = dict(item, knowledge_corpus_snapshot=dict(snapshot, source_worktree_dirty=True))
            missing = dict(item, knowledge_corpus_snapshot=None)
            self.assertRegex(knowledge_snapshot_blockers([dirty, missing])[0], "2 scored")

    def test_historical_evidence_keeps_pinned_paths_and_marks_unpinned_paths_stale(self):
        b2_revision = "28e85027b639d4ec5f689521d6389bce012ebbe3"
        reviewed_revision = "a" * 40
        with TemporaryDirectory() as temporary:
            active_root = Path(temporary) / "active"
            (active_root / "knowledge").mkdir(parents=True)
            (active_root / "knowledge/current.md").write_text("current bytes\n", encoding="utf-8")

            def materialize(destination, revision):
                root = Path(destination)
                (root / "knowledge").mkdir(parents=True)
                name = "b2.md" if revision == b2_revision else "reviewed.md"
                (root / "knowledge" / name).write_text("historical bytes\n", encoding="utf-8")
                return root

            labels = [{
                "id": "KGR-TEST",
                "evidence": [{"path": "knowledge/b2.md",
                              "range": {"type": "line", "value": "1"}}],
            }]
            ledger = [
                {"id": "BENCH-PINNED",
                 "knowledge_corpus_snapshot": {"source_revision": reviewed_revision},
                 "evidence_refs": [{"path": "knowledge/reviewed.md",
                                    "range": {"type": "line", "value": "1"}}]},
                {"id": "BENCH-UNPINNED",
                 "knowledge_corpus_snapshot": None,
                 "evidence_refs": [{"path": "knowledge/current.md",
                                    "range": {"type": "line", "value": "1"}}]},
            ]
            with patch("build_quality_manifest.ROOT", active_root), \
                    patch("build_quality_manifest.materialize_frozen_b2",
                          side_effect=materialize):
                stale_ids, challenge_counts = validate_historical_evidence(
                    labels, ledger, [], [], None)

        self.assertEqual(stale_ids, ["BENCH-UNPINNED"])
        self.assertEqual(challenge_counts, {})

    def test_manifest_freeze_flag_refuses_missing_challenge(self):
        with patch("build_quality_manifest.CHALLENGE_LEDGER", ROOT / "missing-challenge.jsonl"):
            with self.assertRaisesRegex(ValueError, "class minimums"):
                build(freeze=True)


if __name__ == "__main__":
    unittest.main()
