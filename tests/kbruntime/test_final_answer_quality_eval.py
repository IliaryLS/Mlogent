"""Integrity and metric-separation tests; answer fixtures are synthetic, not eval results."""
from __future__ import annotations

from collections import Counter
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/kbruntime"))
import build_final_answer_quality_slice as slice_builder  # noqa: E402
import final_answer_quality_eval as evaluator  # noqa: E402
from frozen_b2_source import materialize as materialize_b2_source  # noqa: E402


def _slice_bytes(rows: list[dict]) -> bytes:
    return "".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
        for row in rows
    ).encode("utf-8")


def _manifest_bytes(manifest: dict) -> bytes:
    return (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


class FinalAnswerQualityEvalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline_temp = tempfile.TemporaryDirectory(prefix="b2-content-snapshot-")
        cls.addClassCleanup(cls.baseline_temp.cleanup)
        cls.baseline_root = materialize_b2_source(Path(cls.baseline_temp.name) / "source")
        cls.samples, cls.slice_manifest = slice_builder.build_slice(root=cls.baseline_root)
        cls.canonical_slice_bytes = _slice_bytes(cls.samples)

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.temp_root = Path(self.temp_dir.name)

    def _write_case(self, rows=None, manifest=None, raw=None):
        rows = copy.deepcopy(self.samples if rows is None else rows)
        manifest = copy.deepcopy(self.slice_manifest if manifest is None else manifest)
        raw = _slice_bytes(rows) if raw is None else raw
        slice_path = self.temp_root / "slice.jsonl"
        manifest_path = self.temp_root / "slice-manifest.json"
        slice_path.write_bytes(raw)
        manifest_path.write_bytes(_manifest_bytes(manifest))
        return slice_path, manifest_path, raw, manifest

    def _run_manifest(self, manifest=None, answers=None):
        manifest = manifest or self.slice_manifest
        result = {
            "model_id": "synthetic-fixture-only",
            "model_revision": "test-only",
            "prompt_id": "synthetic-fixture-only",
            "prompt_version": "test-only",
            "prompt_sha256": hashlib.sha256(b"fixture prompt").hexdigest(),
            "dataset_version": manifest["dataset_version"],
            "slice_schema": manifest["slice_schema"],
            "slice_version": manifest["slice_version"],
            "slice_sha256": manifest["slice_sha256"],
            "sample_ids_sha256": manifest["sample_ids_sha256"],
            "fact_group_ids_sha256": manifest["fact_group_ids_sha256"],
            "parent_b2_corpus_sha256": manifest["parent_b2_corpus_sha256"],
            "generated_at_utc": "2026-12-03T00:00:00Z",
        }
        if answers is not None:
            result["answers_sha256"] = hashlib.sha256(_slice_bytes(answers)).hexdigest()
        return result

    def _write_run(self, answers, manifest):
        answers_path = self.temp_root / "answers.jsonl"
        answers_path.write_bytes(_slice_bytes(answers))
        run_path = self.temp_root / "run-manifest.json"
        run_path.write_bytes(_manifest_bytes(manifest))
        return answers_path, run_path

    def test_current_slice_verifies_and_report_binds_exact_snapshot(self):
        slice_path, manifest_path, raw, _ = self._write_case()
        report = evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)
        actual = hashlib.sha256(raw).hexdigest()
        self.assertEqual(actual, self.slice_manifest["slice_sha256"])
        self.assertEqual(report["status"], "NOT_RUN")
        self.assertEqual(report["slice_integrity"]["status"], "PASS")
        self.assertEqual(report["slice_integrity"]["actual_sha256"], actual)
        self.assertTrue(report["slice_integrity"]["hash_and_parse_same_byte_snapshot"])
        identity = report["slice_identity"]
        self.assertEqual(identity["sample_count"], 15)
        self.assertEqual(identity["class_counts"], {"answerable": 5, "unsupported": 5, "ambiguous": 5})
        self.assertEqual(identity["fact_group_count"], 15)
        self.assertEqual(identity["sample_ids_sha256"], self.slice_manifest["sample_ids_sha256"])
        corpus = report["b2_corpus_integrity"]
        self.assertEqual(corpus["status"], "PASS")
        self.assertEqual(corpus["actual_sha256"], corpus["expected_sha256"])
        self.assertEqual(corpus["input_count"], 130)
        self.assertTrue(corpus["manifest_frozen"])
        self.assertTrue(corpus["threshold_calibration_permitted"])
        self.assertTrue(corpus["all_freeze_gates_passed"])
        self.assertEqual(report["evaluator_version"], evaluator.EVALUATOR_VERSION)
        self.assertEqual(slice_path.read_bytes(), raw)

    def test_b2_freeze_flags_and_recomputed_corpus_are_required(self):
        for field, value in (("manifest_frozen", False),
                             ("threshold_calibration_permitted", False)):
            with self.subTest(field=field):
                manifest = {"manifest_frozen": True, "threshold_calibration_permitted": True,
                            "freeze_gates": {"gate": True}}
                manifest[field] = value
                with self.assertRaisesRegex(ValueError, "not fully frozen"):
                    evaluator._validate_b2_freeze_flags(manifest)
        with self.assertRaisesRegex(ValueError, "not fully frozen"):
            evaluator._validate_b2_freeze_flags({
                "manifest_frozen": True, "threshold_calibration_permitted": True,
                "freeze_gates": {"gate": False},
            })

        slice_path, manifest_path, _, _ = self._write_case()
        current = evaluator.b2.corpus_snapshot(self.baseline_root)
        current["corpus_sha256"] = "0" * 64
        with patch.object(evaluator.b2, "corpus_snapshot", return_value=current):
            with self.assertRaisesRegex(ValueError, "current knowledge corpus snapshot"):
                evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

    def test_changed_slice_bytes_with_stale_manifest_digest_fail_closed(self):
        changed = self.canonical_slice_bytes + b"\n"
        slice_path, manifest_path, _, _ = self._write_case(raw=changed)
        with self.assertRaisesRegex(ValueError, "actual slice byte digest"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

    def test_report_output_cannot_overwrite_slice_or_manifest(self):
        slice_path, manifest_path, raw, _ = self._write_case()
        for output in (slice_path, manifest_path):
            with self.subTest(output=output.name):
                with patch.object(evaluator.sys, "argv", [
                    "final_answer_quality_eval.py", "--slice", str(slice_path),
                    "--slice-manifest", str(manifest_path), "--out", str(output),
                ]):
                    with self.assertRaisesRegex(ValueError, "must not overwrite"):
                        evaluator.main()
        self.assertEqual(slice_path.read_bytes(), raw)

    def test_missing_malformed_and_incorrect_slice_digests_fail_closed(self):
        cases = (
            (None, "missing a valid"),
            ("sha256-is-not-hex", "missing a valid"),
            ("0" * 64, "actual slice byte digest"),
        )
        for value, message in cases:
            with self.subTest(value=value):
                manifest = copy.deepcopy(self.slice_manifest)
                if value is None:
                    del manifest["slice_sha256"]
                else:
                    manifest["slice_sha256"] = value
                slice_path, manifest_path, _, _ = self._write_case(manifest=manifest)
                with self.assertRaisesRegex(ValueError, message):
                    evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

    def test_sample_ids_must_be_present_and_unique(self):
        rows = copy.deepcopy(self.samples)
        rows[1]["sample_id"] = rows[0]["sample_id"]
        manifest = copy.deepcopy(self.slice_manifest)
        raw = _slice_bytes(rows)
        manifest["slice_sha256"] = hashlib.sha256(raw).hexdigest()
        slice_path, manifest_path, _, _ = self._write_case(rows, manifest, raw)
        with self.assertRaisesRegex(ValueError, "sample IDs must be unique"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

        rows = copy.deepcopy(self.samples)
        del rows[0]["sample_id"]
        raw = _slice_bytes(rows)
        manifest = copy.deepcopy(self.slice_manifest)
        manifest["slice_sha256"] = hashlib.sha256(raw).hexdigest()
        slice_path, manifest_path, _, _ = self._write_case(rows, manifest, raw)
        with self.assertRaisesRegex(ValueError, "missing required fields: sample_id"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

    def test_fact_groups_must_be_present_and_isolated(self):
        rows = copy.deepcopy(self.samples)
        rows[1]["fact_group_id"] = rows[0]["fact_group_id"]
        raw = _slice_bytes(rows)
        manifest = copy.deepcopy(self.slice_manifest)
        manifest["slice_sha256"] = hashlib.sha256(raw).hexdigest()
        slice_path, manifest_path, _, _ = self._write_case(rows, manifest, raw)
        with self.assertRaisesRegex(ValueError, "Fact Groups must be present and unique"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

        rows = copy.deepcopy(self.samples)
        rows[0]["fact_group_id"] = ""
        raw = _slice_bytes(rows)
        manifest = copy.deepcopy(self.slice_manifest)
        manifest["slice_sha256"] = hashlib.sha256(raw).hexdigest()
        slice_path, manifest_path, _, _ = self._write_case(rows, manifest, raw)
        with self.assertRaisesRegex(ValueError, "missing or invalid fact_group_id"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

    def test_slice_reviewer_provenance_must_remain_single_reviewer(self):
        rows = copy.deepcopy(self.samples)
        rows[0]["single_reviewer_id"] = "reviewer-02"
        raw = _slice_bytes(rows)
        manifest = copy.deepcopy(self.slice_manifest)
        manifest["slice_sha256"] = hashlib.sha256(raw).hexdigest()
        slice_path, manifest_path, _, _ = self._write_case(rows, manifest, raw)
        with self.assertRaisesRegex(ValueError, "single-reviewer provenance"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

    def test_sample_count_and_class_distribution_are_enforced(self):
        rows = copy.deepcopy(self.samples[:-1])
        raw = _slice_bytes(rows)
        manifest = copy.deepcopy(self.slice_manifest)
        manifest["slice_sha256"] = hashlib.sha256(raw).hexdigest()
        slice_path, manifest_path, _, _ = self._write_case(rows, manifest, raw)
        with self.assertRaisesRegex(ValueError, "actual slice row count"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

        rows = copy.deepcopy(self.samples)
        rows[0]["knowledge_answerability"] = "unsupported"
        rows[0]["expected_dispositions"] = ["abstain", "clarify"]
        raw = _slice_bytes(rows)
        manifest = copy.deepcopy(self.slice_manifest)
        manifest["slice_sha256"] = hashlib.sha256(raw).hexdigest()
        slice_path, manifest_path, _, _ = self._write_case(rows, manifest, raw)
        with self.assertRaisesRegex(ValueError, "class distribution"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

    def test_manifest_policy_and_row_schema_mismatch_fail(self):
        manifest = copy.deepcopy(self.slice_manifest)
        manifest["schema"] = "another-manifest/v9"
        slice_path, manifest_path, _, _ = self._write_case(manifest=manifest)
        with self.assertRaisesRegex(ValueError, "unsupported slice manifest schema"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

        rows = copy.deepcopy(self.samples)
        rows[0]["schema"] = "another-row/v9"
        raw = _slice_bytes(rows)
        manifest = copy.deepcopy(self.slice_manifest)
        manifest["slice_sha256"] = hashlib.sha256(raw).hexdigest()
        slice_path, manifest_path, _, _ = self._write_case(rows, manifest, raw)
        with self.assertRaisesRegex(ValueError, "schema/version mismatch"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

        manifest = copy.deepcopy(self.slice_manifest)
        manifest["integrity_contract"]["sample_count"] = 14
        slice_path, manifest_path, _, _ = self._write_case(manifest=manifest)
        with self.assertRaisesRegex(ValueError, "integrity contract"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

    def test_frozen_source_hash_and_parent_corpus_provenance_are_checked(self):
        manifest = copy.deepcopy(self.slice_manifest)
        source = next(iter(manifest["source_files"]))
        manifest["source_files"][source]["sha256"] = "0" * 64
        slice_path, manifest_path, _, _ = self._write_case(manifest=manifest)
        with self.assertRaisesRegex(ValueError, "source file digest mismatch"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

        manifest = copy.deepcopy(self.slice_manifest)
        manifest["parent_b2_corpus_sha256"] = "0" * 64
        slice_path, manifest_path, _, _ = self._write_case(manifest=manifest)
        with self.assertRaisesRegex(ValueError, "parent B2 corpus digest"):
            evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

    def test_run_manifest_must_bind_actual_slice_and_fact_group_digests(self):
        sample = self.samples[0]
        answer = {
            "sample_id": sample["sample_id"], "final_answer": "Synthetic fixture answer.",
            "disposition": "answer", "citations": [], "claims": [],
        }
        slice_path, manifest_path, _, manifest = self._write_case()
        for field in ("slice_sha256", "sample_ids_sha256", "fact_group_ids_sha256"):
            with self.subTest(field=field):
                run_manifest = self._run_manifest(manifest, [answer])
                run_manifest[field] = "0" * 64
                answers_path, run_path = self._write_run([answer], run_manifest)
                with self.assertRaisesRegex(ValueError, field + " does not match"):
                    evaluator.evaluate_files(slice_path, manifest_path, answers_path, run_path, root=self.baseline_root)

    def test_manifest_sample_id_and_fact_group_digests_are_recomputed(self):
        for field in ("sample_ids_sha256", "fact_group_ids_sha256"):
            with self.subTest(field=field):
                manifest = copy.deepcopy(self.slice_manifest)
                manifest[field] = "0" * 64
                slice_path, manifest_path, _, _ = self._write_case(manifest=manifest)
                with self.assertRaisesRegex(ValueError, "digest is missing, malformed, or mismatched"):
                    evaluator.evaluate_files(slice_path, manifest_path, root=self.baseline_root)

    def test_correctness_citations_and_unsupported_claims_stay_separate(self):
        sample = next(row for row in self.samples if row["knowledge_answerability"] == "answerable")
        ref = sample["evidence_refs"][0]
        start, end = ref["line_ranges"][0]
        # This synthetic fixture checks plumbing only and is never recorded as an eval result.
        answer = {
            "sample_id": sample["sample_id"],
            "final_answer": "Synthetic fixture answer.",
            "disposition": "answer",
            "citations": [{
                "path": ref["path"], "line_start": start, "line_end": end,
                "game_version": ref["game_version"],
            }],
            "claims": [{
                "text": "Synthetic claim: 19.2°C on v159.3_src.",
                "citation_indices": [0], "support_status": "unsupported",
            }],
            "manual_review": {
                "answer_correctness": "incorrect", "reviewer_id": "reviewer-01",
                "reviewed_at": "2026-12-03T00:00:00Z",
            },
        }
        slice_path, manifest_path, _, manifest = self._write_case()
        answers_path, run_path = self._write_run([answer], self._run_manifest(manifest, [answer]))
        report = evaluator.evaluate_files(slice_path, manifest_path, answers_path, run_path, root=self.baseline_root)
        metrics = report["metrics"]
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual(report["slice_sha256"], manifest["slice_sha256"])
        self.assertEqual(report["slice_integrity"]["actual_sha256"], manifest["slice_sha256"])
        self.assertEqual(
            report["slice_identity"]["fact_group_ids_sha256"], manifest["fact_group_ids_sha256"]
        )
        self.assertEqual(report["slice_identity"]["class_counts"], manifest["class_counts"])
        answers_sha256 = hashlib.sha256(answers_path.read_bytes()).hexdigest()
        self.assertEqual(report["answers_sha256"], answers_sha256)
        self.assertEqual(report["answer_output_integrity"]["actual_sha256"], answers_sha256)
        self.assertEqual(report["run_manifest"]["answers_sha256"], answers_sha256)
        self.assertTrue(report["answer_output_integrity"]["hash_and_parse_same_byte_snapshot"])
        self.assertEqual(metrics["answer_correctness"]["incorrect"], 1)
        self.assertEqual(metrics["citation_path_range_and_anchor"]["path_and_line_range_valid_count"], 1)
        self.assertEqual(
            metrics["citation_path_range_and_anchor"]["frozen_evidence_anchor_and_version_match_count"], 1
        )
        self.assertEqual(metrics["faithfulness_unsupported_claims"]["unsupported"], 1)
        self.assertTrue(report["items"][0]["claims"][0]["numeric_or_version_claim"])

    def test_changed_or_unbound_answer_bytes_fail_closed(self):
        sample = self.samples[0]
        answer = {
            "sample_id": sample["sample_id"], "final_answer": "Synthetic fixture answer.",
            "disposition": "answer", "citations": [], "claims": [],
        }
        slice_path, manifest_path, _, manifest = self._write_case()
        answers_path, run_path = self._write_run(
            [answer], self._run_manifest(manifest, [answer])
        )
        changed_answer = dict(answer, final_answer="Changed fixture answer.")
        answers_path.write_bytes(_slice_bytes([changed_answer]))
        with self.assertRaisesRegex(ValueError, "answers_sha256 does not match"):
            evaluator.evaluate_files(slice_path, manifest_path, answers_path, run_path, root=self.baseline_root)

        run_manifest = self._run_manifest(manifest, [answer])
        del run_manifest["answers_sha256"]
        answers_path, run_path = self._write_run([answer], run_manifest)
        with self.assertRaisesRegex(ValueError, "missing required fields: answers_sha256"):
            evaluator.evaluate_files(slice_path, manifest_path, answers_path, run_path, root=self.baseline_root)

    def test_single_reviewer_policy_and_credentials_are_enforced(self):
        samples = [row for row in self.samples if row["knowledge_answerability"] == "answerable"][:2]
        answers = []
        for index, (sample, reviewer) in enumerate(zip(samples, ("reviewer-01", "reviewer-02"))):
            answers.append({
                "sample_id": sample["sample_id"], "final_answer": "fixture",
                "disposition": "answer", "citations": [], "claims": [],
                "manual_review": {
                    "answer_correctness": "correct_complete", "reviewer_id": reviewer,
                    "reviewed_at": f"2026-12-03T00:00:0{index}Z",
                },
            })
        slice_path, manifest_path, _, manifest = self._write_case()
        run_manifest = self._run_manifest(manifest, answers)
        answers_path, run_path = self._write_run(answers, run_manifest)
        with self.assertRaisesRegex(ValueError, "single-reviewer policy"):
            evaluator.evaluate_files(slice_path, manifest_path, answers_path, run_path, root=self.baseline_root)

        run_manifest["api_key"] = "never-store"
        answers_path, run_path = self._write_run(answers[:1], run_manifest)
        with self.assertRaisesRegex(ValueError, "credential-like"):
            evaluator.evaluate_files(slice_path, manifest_path, answers_path, run_path, root=self.baseline_root)


if __name__ == "__main__":
    unittest.main()
