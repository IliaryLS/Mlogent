from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "kbruntime"))
import run_mcp_remote_acceptance as remote


class RemoteAcceptanceHelpersTest(unittest.TestCase):
    def test_versioned_corpus_pin_keeps_c2_labels_bound_to_frozen_b2(self):
        samples, _raw = remote.load_samples(remote.DEFAULT_SLICE, 15)
        class Pin:
            def __init__(self, version, sha256):
                self.version, self.sha256 = version, sha256

        pins = {
            "b2-v1": Pin("b2-v1", remote.FROZEN_B2_CORPUS_SHA256),
            "canonical-en-v5": Pin("canonical-en-v5", "5" * 64),
        }

        class Registry:
            LEGACY_VERSION = "b2-v1"

            @staticmethod
            def select(version):
                if version not in pins:
                    raise ValueError("unknown corpus version: {}".format(version))
                return pins[version]

            @staticmethod
            def clean_revision(_root):
                return "c" * 40

        with patch.object(remote, "knowledge_corpus", Registry):
            version, candidate_sha, registry_revision = remote._expected_corpus_pin(
                samples, "canonical-en-v5")
            with self.assertRaisesRegex(ValueError, "unknown corpus version"):
                remote._expected_corpus_pin(samples, "0" * 64)
        self.assertEqual(version, "canonical-en-v5")
        self.assertEqual(candidate_sha, "5" * 64)
        self.assertEqual(registry_revision, "c" * 40)
        self.assertEqual(samples[0]["b2_corpus_sha256"], remote.FROZEN_B2_CORPUS_SHA256)

    def test_candidate_v6_v21_manifest_is_source_verified_and_separate_from_b2_labels(self):
        samples, raw = remote.load_samples(remote.DEFAULT_SLICE, 15)
        enriched, manifest, manifest_bytes = remote.load_candidate_evidence_manifest(
            remote.CANDIDATE_EVIDENCE_PATH, samples, raw)
        self.assertEqual(len(enriched), 15)
        self.assertEqual(manifest["candidate"]["corpus_version"], "canonical-en-v6")
        self.assertEqual(enriched[0]["knowledge_answerability"], "answerable")
        self.assertEqual(enriched[0]["evidence_refs"][0]["path"],
                         "knowledge/01-execution/E01-execution-model-and-budget.md")
        self.assertEqual(enriched[5]["_candidate_adjudication"], "unavailable")
        self.assertEqual(enriched[5]["evidence_refs"], [])
        self.assertGreater(len(manifest_bytes), 0)
        self.assertEqual(manifest["schema"], "issue55-c2-candidate-evidence-manifest/v2")
        self.assertEqual(manifest["manifest_version"], "canonical-en-v6-c2-evidence-v2.1.0")
        self.assertEqual(manifest["adjudication_method"],
                         "source_based_correction_preserving_prior_v1_results")
        self.assertTrue(manifest["prior_v1_retrieval_results_available_before_source_correction"])
        self.assertFalse(manifest["candidate_rank_blinding_claimed"])
        self.assertEqual(manifest["baseline"]["source_revision"],
                         remote.FROZEN_B2_SOURCE_REVISION)
        bench_0004 = next(row for row in manifest["rows"] if row["sample_id"] == "BENCH.0004")
        self.assertEqual(bench_0004["baseline_reference_dispositions"], [
            {"baseline_ref_index": 0, "status": "mapped", "candidate_reference_indexes": [0],
             "rationale": "Mapped to source-range-verified candidate evidence reference(s)."},
            {"baseline_ref_index": 1, "status": "mapped", "candidate_reference_indexes": [1],
             "rationale": "Mapped to source-range-verified candidate evidence reference(s)."},
        ])

    def test_candidate_manifest_rejects_false_blinding_or_changed_prior_hashes(self):
        with self.assertRaisesRegex(ValueError, "prior v1 retrieval results"):
            self._load_mutated_candidate_manifest(lambda data: data.update(
                prior_v1_retrieval_results_available_before_source_correction=False))
        with self.assertRaisesRegex(ValueError, "preserved v1/v2 artifact identities"):
            self._load_mutated_candidate_manifest(lambda data: data[
                "preserved_prior_artifacts"]["v1"].update(manifest_sha256="0" * 64))
        with self.assertRaisesRegex(ValueError, "blind ranking experiment"):
            self._load_mutated_candidate_manifest(lambda data: data.update(
                candidate_rank_blinding_claimed=True))

    def _load_mutated_candidate_manifest(self, mutate):
        import tempfile
        samples, raw = remote.load_samples(remote.DEFAULT_SLICE, 15)
        data = json.loads(remote.CANDIDATE_EVIDENCE_PATH.read_text(encoding="utf-8"))
        mutate(data)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "candidate.json"
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return remote.load_candidate_evidence_manifest(path, samples, raw)

    def test_candidate_manifest_rejects_cross_version_pins_and_old_path_substitution(self):
        with self.assertRaisesRegex(ValueError, "does not target canonical-en-v6"):
            self._load_mutated_candidate_manifest(lambda data: data["candidate"].update(
                corpus_version="b2-v1", corpus_sha256=remote.FROZEN_B2_CORPUS_SHA256))

        def old_path(data):
            reference = data["rows"][0]["candidate_evidence_refs"][0]
            reference["path"] = "knowledge/01-execution/E01-执行模型与预算.md"
        with self.assertRaisesRegex(ValueError, "candidate evidence source is missing"):
            self._load_mutated_candidate_manifest(old_path)

    def test_candidate_manifest_rejects_unresolved_rows_and_digest_drift(self):
        with self.assertRaisesRegex(ValueError, "row is unresolved"):
            self._load_mutated_candidate_manifest(lambda data: data["rows"][0][
                "candidate_adjudication"].update(status="unresolved"))

        def corrupt_digest(data):
            data["rows"][0]["candidate_evidence_refs"][0]["content_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "range digest"):
            self._load_mutated_candidate_manifest(corrupt_digest)

    def test_candidate_manifest_rejects_answerability_role_and_reference_disposition_drift(self):
        with self.assertRaisesRegex(ValueError, "disposition and mapped references disagree"):
            self._load_mutated_candidate_manifest(lambda data: data["rows"][0][
                "candidate_adjudication"].update(status="unavailable"))

        def context_marked_mapped(data):
            row = next(row for row in data["rows"] if row["sample_id"] == "BENCH.0035")
            row["candidate_evidence_refs"] = [dict(row["candidate_context_refs_not_scored"][0])]
            row["candidate_adjudication"]["status"] = "mapped"
        with self.assertRaisesRegex(ValueError, "unsupported B2 samples cannot have mapped"):
            self._load_mutated_candidate_manifest(context_marked_mapped)

        def remove_challenge_role(data):
            row = next(row for row in data["rows"] if row["sample_id"] == "AMB-V1-001")
            row["candidate_evidence_refs"][0]["evidence_role"] = "direct_active_kb_support"
        with self.assertRaisesRegex(ValueError, "require mapped challenge_interpretation"):
            self._load_mutated_candidate_manifest(remove_challenge_role)

        def omit_baseline_alternative(data):
            row = next(row for row in data["rows"] if row["sample_id"] == "BENCH.0004")
            row["baseline_reference_dispositions"].pop()
        with self.assertRaisesRegex(ValueError, "every frozen B2 reference"):
            self._load_mutated_candidate_manifest(omit_baseline_alternative)

    def test_candidate_manifest_rejects_altered_b2_revision_and_selector(self):
        with self.assertRaisesRegex(ValueError, "not bound to the frozen B2"):
            self._load_mutated_candidate_manifest(lambda data: data["baseline"].update(
                source_revision="1" * 40))

        def alter_original_selector(data):
            data["rows"][0]["b2_evidence_refs"][0]["selector"] = "id=forged"
        with self.assertRaisesRegex(ValueError, "changed an original B2 reference"):
            self._load_mutated_candidate_manifest(alter_original_selector)

    def _run_sparse_sample(self, read_result=None, *, evidence=None, snapshot_overrides=None,
                           index_overrides=None, sample=None, compact_overrides=None,
                           max_tool_calls=45, candidate_manifest=None):
        corpus = "a" * 64
        snapshot = {
            "corpus_sha256": corpus,
            "source_revision": "b" * 40,
            "source_worktree_dirty": False,
            "index": {"state": "available", "corpus_sha256": corpus,
                      "source_revision": "d" * 40, "source_worktree_dirty": "0",
                      "embedding_model": "test/model", "embedding_dimensions": 8},
        }
        snapshot["index"].update(index_overrides or {})
        snapshot.update(snapshot_overrides or {})
        evidence = evidence or {
            "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/a.md",
            "content_sha256": "c" * 64,
            "line_range": {"start": 1, "end": 2, "unit": "source_line"},
        }
        if read_result is None:
            read_result = {key: evidence[key] for key in
                           ("evidence_ref", "path", "content_sha256") if key in evidence}
            read_result["status"] = "ok"
            if evidence.get("selector") is not None:
                field, value = evidence["selector"].split("=", 1)
                read_result.update({
                    "selector": evidence["selector"],
                    "record": {field: value, "value": "content"},
                })
            else:
                line_range = evidence.get("line_range")
                bounds = remote._source_line_bounds(line_range)
                line_count = (bounds[1] - bounds[0] + 1) if bounds else 2
                text = ("read content\nsecond line" if line_count == 2 else
                        "\n".join("read content" if index == 0 else "line"
                                  for index in range(line_count)))
                read_result.update({
                    "line_range": dict(line_range) if isinstance(line_range, dict) else line_range,
                    "text": text, "truncated": False,
                })

        expected = {"sample_id": "S-1", "query": "test",
                    "b2_corpus_sha256": corpus,
                    "knowledge_answerability": "answerable",
                    "expected_dispositions": ["answer"]}
        if evidence.get("path"):
            reference = {"path": evidence["path"],
                         "evidence_role": "direct_active_kb_support"}
            if evidence.get("selector"):
                reference["selector"] = evidence["selector"]
            elif isinstance(evidence.get("line_range"), dict):
                bounds = remote._source_line_bounds(evidence["line_range"])
                if bounds:
                    reference["line_ranges"] = [[bounds[0], bounds[1]]]
            expected["evidence_refs"] = [reference]
        else:
            expected["evidence_refs"] = []
        expected.update(sample or {})

        class Client:
            read_calls = 0
            read_arguments = []

            def initialize(self):
                return {"serverInfo": {"name": "test", "version": "1"},
                        "protocolVersion": "2025-03-26"}

            def tools_list(self):
                return [{"name": "mlog_kb", "inputSchema": {"properties": {
                    "action": {}, "response_mode": {},
                }}}]

            def call_kb(self, arguments):
                if arguments.get("action") == "read":
                    self.read_calls += 1
                    self.read_arguments.append(dict(arguments))
                    if isinstance(read_result, list):
                        index = min(self.read_calls - 1, len(read_result) - 1)
                        selected = read_result[index]
                        if isinstance(selected, BaseException):
                            raise selected
                        return selected, 10, 1.0
                    return read_result, 10, 1.0
                result = {
                    "mode": "sparse", "status": "ok", "degraded": True,
                    "degradation_reason": "embedding_runtime_unavailable",
                    "hits": [evidence], "snapshot": snapshot,
                }
                if compact_overrides:
                    result.update(compact_overrides)
                return result, 10, 1.0

        client = Client()
        with patch.object(remote, "_expected_corpus_pin",
                          return_value=("b2-v1", corpus, None)):
            report = remote.run(client, [expected], b"slice", "sparse",
                                candidate_manifest=candidate_manifest,
                                max_tool_calls=max_tool_calls)
        return report, client

    def test_tool_request_budget_accounts_attempted_and_rejected_calls(self):
        report, client = self._run_sparse_sample(max_tool_calls=1)
        accounting = report["tool_request_accounting"]
        self.assertEqual(accounting["limit"], 1)
        self.assertEqual(accounting["attempted_count"], 1)
        self.assertEqual(accounting["response_received_count"], 1)
        self.assertEqual(accounting["budget_rejected_count"], 1)
        self.assertEqual(len(client.read_arguments), 0)

    def test_runner_default_call_budget_is_45(self):
        args = remote.build_parser().parse_args(["--url", "https://example.test/mcp"])
        self.assertEqual(args.max_tool_calls, 45)

    def test_blank_only_physical_lines_are_valid_read_content(self):
        evidence = {
            "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/a.md", "content_sha256": "c" * 64,
            "line_range": {"start": 1, "end": 2, "unit": "source_line"},
        }
        read = {"status": "ok", "evidence_ref": evidence["evidence_ref"],
                "path": evidence["path"], "content_sha256": evidence["content_sha256"],
                "line_range": {"start": 1, "end": 2, "unit": "source_line"},
                "text": "\n", "truncated": False}
        report, _ = self._run_sparse_sample(read, evidence=evidence)
        self.assertEqual(report["rows"][0]["read_status"], "ok")
        self.assertEqual(report["rows"][0]["expected_evidence_coverage"], "covered")

    def test_transport_failure_after_read_page_preserves_partial_page_accounting(self):
        evidence = {
            "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/a.md", "content_sha256": "c" * 64,
            "line_range": {"start": 1, "end": 4, "unit": "source_line"},
        }
        first_page = {
            "status": "ok", "evidence_ref": evidence["evidence_ref"],
            "path": evidence["path"], "content_sha256": evidence["content_sha256"],
            "line_range": {"start": 1, "end": 2, "unit": "source_line"},
            "text": "\n", "truncated": True, "next_start_line": 3,
        }
        transport_error = remote.RemoteMCPError(
            "HTTP transport failed (TimeoutError)", latency_ms=7.0)
        report, _ = self._run_sparse_sample(
            [first_page, transport_error], evidence=evidence,
            sample={"evidence_refs": [{"path": evidence["path"],
                                      "line_ranges": [[1, 4]],
                                      "evidence_role": "direct_active_kb_support"}]})
        row = report["rows"][0]
        self.assertEqual(row["read_page_request_count"], 2)
        self.assertEqual(row["read_response_page_count"], 1)
        self.assertEqual(row["read_validated_page_count"], 1)
        self.assertEqual(row["read_page_count"], 1)
        self.assertEqual(row["read_response_bytes"], 10)
        self.assertEqual(row["read_latency_ms"], 8.0)
        self.assertEqual(row["read_status"], "transport_error")

    def test_candidate_search_digest_is_checked_against_adjudicated_source(self):
        evidence = {
            "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/a.md", "content_sha256": "c" * 64,
            "line_range": {"start": 1, "end": 2, "unit": "source_line"},
        }
        sample = {"evidence_refs": [{"path": evidence["path"],
                                    "line_ranges": [[1, 2]],
                                    "evidence_role": "direct_active_kb_support",
                                    "source_file_sha256": "d" * 64}]}
        report, client = self._run_sparse_sample(evidence=evidence, sample=sample)
        self.assertEqual(client.read_calls, 0)
        self.assertEqual(report["rows"][0]["expected_evidence_coverage"],
                         "source_file_digest_mismatch")
        self.assertTrue(any(failure["check"] == "evidence_source_digest"
                            for failure in report["failures"]))

    def test_read_aggregation_requires_the_exact_search_reference_identity(self):
        search = {"evidence_ref": "ref-a", "path": "knowledge/a.md",
                  "selector": None, "content_sha256": "a" * 64}
        read = {**search, "evidence_ref": "ref-b"}
        self.assertFalse(remote._read_result_matches_search_identity(read, search))
        self.assertTrue(remote._read_result_matches_search_identity(search, search))

    def test_empty_candidate_semantic_denominator_fails_explicit_gate(self):
        report, _ = self._run_sparse_sample(
            candidate_manifest={"candidate": {"corpus_version": "b2-v1"}})
        self.assertEqual(report["semantic_evidence_coverage"]["eligible_sample_count"], 0)
        self.assertEqual(report["semantic_evidence_coverage"]["gate_status"],
                         "fail_empty_denominator")
        self.assertTrue(any(failure["check"] == "semantic_evidence_coverage"
                            for failure in report["failures"]))

    def test_oversized_line_read_error_is_not_counted_as_valid_page(self):
        evidence = {
            "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/a.md", "content_sha256": "c" * 64,
            "line_range": {"start": 1, "end": 1, "unit": "source_line"},
        }
        read_error = {"status": "error", "error": {"code": "line_exceeds_budget"}}
        report, _ = self._run_sparse_sample(read_error, evidence=evidence)
        row = report["rows"][0]
        self.assertEqual(row["read_status"], "invalid_payload")
        self.assertEqual(row["read_page_request_count"], 1)
        self.assertEqual(row["read_response_page_count"], 1)
        self.assertEqual(row["read_validated_page_count"], 0)

    def test_http_failure_records_response_body_bytes_and_latency(self):
        import io

        client = remote.HTTPMCPClient("https://example.test/mcp", "test-secret", 2, 0)
        class ErrorOpener:
            def open(self, *_args, **_kwargs):
                raise remote.HTTPError("https://example.test/mcp", 429, "Too Many",
                                       {}, io.BytesIO(b"rate limited"))

        client.opener = ErrorOpener()
        budget = remote.ToolCallBudget(1)
        with self.assertRaises(remote.RemoteMCPError):
            budget.call(client, {"action": "read"}, "HTTP-429")
        accounting = budget.report()
        self.assertEqual(accounting["attempts"][0]["response_bytes"], len(b"rate limited"))
        self.assertTrue(accounting["attempts"][0]["response_received"])
        self.assertGreaterEqual(accounting["attempts"][0]["latency_ms"], 0.0)
        self.assertEqual(accounting["failed_response_bytes"], len(b"rate limited"))

    def test_real_loopback_mcp_http_multipage_and_selector_reads(self):
        import hashlib
        import tempfile
        from contextlib import ExitStack
        from threading import Thread

        sys.path.insert(0, str(ROOT / "tools"))
        import kb
        import mlog_mcp_http_profiles
        from mlogent.mcp import queries

        with tempfile.TemporaryDirectory(prefix="mlogent-c2-http-e2e-") as directory:
            fixture_root = Path(directory)
            knowledge_dir = fixture_root / "knowledge"
            knowledge_dir.mkdir()
            long_path = knowledge_dir / "long.md"
            lines = [f"line {number:03d} exact source text" for number in range(1, 142)]
            long_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            records_path = knowledge_dir / "records.json"
            records_path.write_text(json.dumps({"records": [
                {"id": "duo", "range": "120-240", "kind": "fixture"},
            ]}, ensure_ascii=False), encoding="utf-8")
            oversized_path = knowledge_dir / "oversized.md"
            oversized_path.write_text("x" * 9000 + "\n", encoding="utf-8")
            long_relative = "knowledge/long.md"
            records_relative = "knowledge/records.json"
            oversized_relative = "knowledge/oversized.md"
            allowed_paths = {long_relative: long_path, records_relative: records_path,
                             oversized_relative: oversized_path}
            snapshot = {
                "corpus_sha256": "a" * 64, "corpus_version": "fixture-v1",
                "source_revision": "b" * 40, "source_worktree_dirty": False,
                "knowledge_index_sha256": "c" * 64,
                "index": {"state": "available", "source_revision": "b" * 40},
            }

            def live_snapshot():
                return {**snapshot, "_allowed_paths": allowed_paths}

            long_digest = hashlib.sha256(long_path.read_bytes()).hexdigest()
            record_digest = hashlib.sha256(records_path.read_bytes()).hexdigest()
            oversized_digest = hashlib.sha256(oversized_path.read_bytes()).hexdigest()
            with ExitStack() as stack:
                stack.enter_context(patch.object(kb, "ROOT", fixture_root))
                stack.enter_context(patch.object(kb, "KNOWLEDGE_DIR", knowledge_dir))
                stack.enter_context(patch.object(queries, "_knowledge_snapshot", side_effect=live_snapshot))
                stack.enter_context(patch.object(remote, "ROOT", fixture_root))
                long_ref = queries._issue_reference(
                    path=long_relative, scope="knowledge", snapshot=snapshot,
                    content_sha256=long_digest, start=1, end=141,
                    allowed_paths=allowed_paths, trusted_path=long_path)
                record_ref = queries._issue_reference(
                    path=records_relative, scope="knowledge", snapshot=snapshot,
                    content_sha256=record_digest, selector="id=duo",
                    allowed_paths=allowed_paths, trusted_path=records_path)
                oversized_ref = queries._issue_reference(
                    path=oversized_relative, scope="knowledge", snapshot=snapshot,
                    content_sha256=oversized_digest, start=1, end=1,
                    allowed_paths=allowed_paths, trusted_path=oversized_path)
                self.assertTrue(all((long_ref, record_ref, oversized_ref)))

                server = mlog_mcp_http_profiles.Server(
                    ("127.0.0.1", 0), mlog_mcp_http_profiles.Handler,
                    token="c2-e2e-token", quiet=True)
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                client = remote.HTTPMCPClient(
                    f"http://127.0.0.1:{server.server_address[1]}/mcp",
                    "c2-e2e-token", timeout=5, interval=0, allow_loopback_http=True)
                try:
                    client.initialize()
                    listed = client.tools_list()
                    self.assertTrue(any(tool.get("name") == "mlog_kb" for tool in listed))
                    paged = remote._read_full_reference(
                        client, {"evidence_ref": long_ref, "path": long_relative,
                                 "content_sha256": long_digest,
                                 "line_range": {"start": 1, "end": 141,
                                                "unit": "source_line"}},
                        expected_source_file_sha256=long_digest)
                    selected = remote._read_full_reference(
                        client, {"evidence_ref": record_ref, "path": records_relative,
                                 "content_sha256": record_digest, "selector": "id=duo",
                                 "line_range": None},
                        expected_source_file_sha256=record_digest)
                    oversized_response, _size, _elapsed = client.call_kb({
                        "action": "read", "evidence_ref": oversized_ref})
                    oversized = remote._read_full_reference(
                        client, {"evidence_ref": oversized_ref,
                                 "path": oversized_relative,
                                 "content_sha256": oversized_digest,
                                 "line_range": {"start": 1, "end": 1,
                                                "unit": "source_line"}},
                        expected_source_file_sha256=oversized_digest)
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=5)
                    client.close() if hasattr(client, "close") else None

        self.assertEqual(paged["status"], "ok")
        self.assertTrue(paged["fully_read"])
        self.assertGreater(paged["response_page_count"], 1)
        self.assertEqual(paged["attempted_page_request_count"], paged["response_page_count"])
        self.assertEqual(paged["validated_page_count"], paged["response_page_count"])
        self.assertEqual(selected["status"], "ok")
        self.assertEqual(selected["result"]["selector"], "id=duo")
        self.assertEqual(selected["result"]["record"]["range"], "120-240")
        self.assertEqual(oversized_response.get("error", {}).get("code"),
                         "line_exceeds_budget")
        self.assertEqual(oversized["status"], "invalid_payload")
        self.assertEqual(oversized["response_page_count"], 1)
        self.assertEqual(oversized["validated_page_count"], 0)

    def test_normalize_mcp_url_adds_endpoint_path(self):
        self.assertEqual(remote.normalize_mcp_url("https://example.test"),
                         "https://example.test/mcp")
        self.assertEqual(remote.normalize_mcp_url("https://example.test/mcp/"),
                         "https://example.test/mcp")

    def test_normalize_mcp_url_rejects_embedded_credentials(self):
        with self.assertRaises(ValueError):
            remote.normalize_mcp_url("https://user:secret@example.test/mcp")

    def test_plain_http_requires_explicit_loopback_allowance(self):
        for url in ("http://example.test/mcp", "http://127.0.0.1/mcp",
                    "http://[::1]/mcp", "http://localhost/mcp"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                remote.normalize_mcp_url(url)
        self.assertEqual(remote.normalize_mcp_url(
            "http://127.0.0.1:8123", allow_loopback_http=True),
            "http://127.0.0.1:8123/mcp")
        self.assertEqual(remote.normalize_mcp_url(
            "http://[::1]:8123/mcp", allow_loopback_http=True),
            "http://[::1]:8123/mcp")
        with self.assertRaisesRegex(ValueError, "HTTPS outside loopback"):
            remote.normalize_mcp_url("http://127.0.0.2.evil/mcp", allow_loopback_http=True)

    def test_bearer_auth_redirect_handler_refuses_redirects(self):
        client = remote.HTTPMCPClient("https://example.test", "test-secret", 2, 0)
        handlers = [handler for handler in client.opener.handlers
                    if isinstance(handler, remote._NoRedirectHandler)]
        self.assertEqual(len(handlers), 1)
        # Returning None makes urllib surface the redirect as an HTTP error; it
        # never constructs a second request carrying the Authorization header.
        self.assertIsNone(handlers[0].redirect_request(
            None, None, 302, "Found", {}, "https://other.example/mcp"))

    def test_post_advertises_both_streamable_http_response_types(self):
        class FakeResponse:
            headers = {"Content-Type": "application/json"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def read(self):
                return b'{"jsonrpc":"2.0","id":1,"result":{}}'

        class CaptureOpener:
            request = None

            def open(self, request, timeout):
                self.request = request
                return FakeResponse()

        client = remote.HTTPMCPClient("https://example.test", "test-secret", 2, 0)
        capture = CaptureOpener()
        client.opener = capture
        client.post({"jsonrpc": "2.0", "id": 1})
        self.assertEqual(capture.request.get_header("Accept"),
                         "application/json, text/event-stream")

    def test_post_reads_sse_after_ignoring_preceding_notification(self):
        class FakeResponse:
            headers = {"Content-Type": "text/event-stream; charset=utf-8"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def __init__(self):
                self.lines = iter([
                    b"event: message\r\n",
                    b'data: {"jsonrpc":"2.0","method":"notifications/progress","params":{"progress":1}}\r\n',
                    b"\r\n",
                    b"event: message\r\n",
                    b'data: {"jsonrpc":"2.0","id":7,"result":{"ok":true}}\r\n',
                    b"\r\n",
                ])

            def readline(self):
                return next(self.lines, b"")

        class CaptureOpener:
            def open(self, _request, timeout):
                return FakeResponse()

        client = remote.HTTPMCPClient("https://example.test", "test-secret", 2, 0)
        client.opener = CaptureOpener()
        reply, size, _ = client.post({"jsonrpc": "2.0", "id": 7, "method": "tools/call"})
        self.assertEqual(reply, {"jsonrpc": "2.0", "id": 7, "result": {"ok": True}})
        self.assertGreater(size, 0)

    def test_failed_tool_call_is_rate_limited_from_send_time(self):
        client = remote.HTTPMCPClient("https://example.test", "test-secret", 2, 2)
        monotonic_values = iter([100.0, 101.0, 102.0, 103.0])
        with patch.object(remote.time, "monotonic", side_effect=lambda: next(monotonic_values)):
            with patch.object(remote.time, "sleep") as sleep:
                with patch.object(client, "post", side_effect=remote.RemoteMCPError("HTTP status 429")) as post:
                    with self.assertRaises(remote.RemoteMCPError):
                        client.call_kb({"query": "first"})
                    first_sent_at = client.last_tool_call
                    self.assertEqual(first_sent_at, 101.0)
                    with self.assertRaises(remote.RemoteMCPError):
                        client.call_kb({"query": "second"})
                self.assertEqual(post.call_count, 2)
                sleep.assert_called_once_with(1.0)

    def test_search_read_requires_matching_reference_path_and_hash(self):
        expected = {
            "status": "ok", "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/a.md", "content_sha256": "c" * 64,
            "line_range": {"start": 1, "end": 2, "unit": "source_line"},
            "text": "read content",
        }
        variants = {
            "wrong evidence_ref": {**expected, "evidence_ref": "ev1_zyxwvutsrqponmlkjihgfedc"},
            "wrong path": {**expected, "path": "knowledge/other.md"},
            "wrong content_sha256": {**expected, "content_sha256": "d" * 64},
        }
        for field in ("evidence_ref", "path", "content_sha256"):
            missing = dict(expected)
            missing.pop(field)
            variants["missing " + field] = missing
        for label, read_result in variants.items():
            with self.subTest(result=label):
                report, _ = self._run_sparse_sample(read_result)
                self.assertEqual(report["status"], "FAIL")
                self.assertEqual(report["rows"][0]["read_status"], "identity_mismatch")
                self.assertEqual(report["totals"]["readable_evidence_count"], 0)
                self.assertTrue(any(failure["check"] == "evidence_read_identity"
                                    for failure in report["failures"]))

    def test_search_evidence_missing_path_or_hash_is_not_read(self):
        expected = {
            "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/a.md", "content_sha256": "c" * 64,
            "line_range": {"start": 1, "end": 2, "unit": "source_line"},
        }
        for field in ("path", "content_sha256"):
            with self.subTest(field=field):
                evidence = dict(expected)
                evidence.pop(field)
                report, client = self._run_sparse_sample(evidence=evidence)
                self.assertEqual(report["status"], "FAIL")
                self.assertEqual(report["rows"][0]["read_status"], "invalid_search_evidence")
                self.assertEqual(client.read_calls, 0)
                self.assertTrue(any(failure["check"] == "evidence_identity"
                                    for failure in report["failures"]))

    def test_text_read_allows_blank_lines_but_requires_matching_source_range(self):
        expected = {
            "status": "ok", "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/a.md", "content_sha256": "c" * 64,
            "line_range": {"start": 1, "end": 2, "unit": "source_line"},
            "text": "read content\nsecond line", "truncated": False,
        }
        variants = {
            "missing text": {key: value for key, value in expected.items() if key != "text"},
            "line count mismatch": {**expected, "text": "read content"},
            "missing range": {key: value for key, value in expected.items() if key != "line_range"},
            "wrong start": {**expected, "line_range": {"start": 2, "end": 2, "unit": "source_line"}},
            "end beyond search": {**expected, "line_range": {"start": 1, "end": 3, "unit": "source_line"}},
            "reversed range": {**expected, "line_range": {"start": 2, "end": 1, "unit": "source_line"}},
            "partial without truncation": {
                **expected, "text": "read content",
                "line_range": {"start": 1, "end": 1, "unit": "source_line"},
            },
        }
        for label, read_result in variants.items():
            with self.subTest(result=label):
                report, _ = self._run_sparse_sample(read_result)
                self.assertEqual(report["status"], "FAIL")
                self.assertEqual(report["rows"][0]["read_status"], "invalid_payload")
                self.assertEqual(report["totals"]["readable_evidence_count"], 0)
                expected_check = ("evidence_pagination" if label == "partial without truncation"
                                  else "evidence_payload")
                self.assertTrue(any(failure["check"] == expected_check
                                    for failure in report["failures"]))

        blank_only = {**expected, "text": "\n"}
        report, _ = self._run_sparse_sample(blank_only)
        self.assertEqual(report["rows"][0]["read_status"], "ok")
        self.assertEqual(report["rows"][0]["expected_evidence_coverage"], "covered")

        truncated = {
            **expected, "text": "read content",
            "line_range": {"start": 1, "end": 1, "unit": "source_line"},
            "truncated": True,
        }
        report, _ = self._run_sparse_sample(truncated)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["rows"][0]["read_status"], "invalid_payload")
        self.assertFalse(report["rows"][0]["read_matches_expected_reference"])
        self.assertEqual(report["read_integrity"]["expected_evidence_valid_read_count"], 0)
        self.assertEqual(report["read_integrity"]["expected_evidence_without_valid_read_count"], 1)

    def test_truncated_read_must_cover_the_adjudicated_range(self):
        evidence = {
            "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/a.md", "content_sha256": "c" * 64,
            "line_range": {"start": 1, "end": 100, "unit": "source_line"},
        }
        read_result = {
            "status": "ok", "evidence_ref": evidence["evidence_ref"],
            "path": evidence["path"], "content_sha256": evidence["content_sha256"],
            "line_range": {"start": 1, "end": 20, "unit": "source_line"},
            "text": "\n".join(f"line {number}" for number in range(1, 21)),
            "truncated": True,
        }
        sample = {"evidence_refs": [{
            "path": evidence["path"], "line_ranges": [[50, 60]],
            "evidence_role": "direct_active_kb_support",
        }]}
        report, _ = self._run_sparse_sample(read_result, evidence=evidence, sample=sample)
        row = report["rows"][0]
        self.assertEqual(row["read_status"], "invalid_payload")
        self.assertEqual(row["read_completeness"], "invalid")
        self.assertFalse(row["read_matches_expected_reference"])
        self.assertEqual(row["expected_evidence_coverage"], "read_integrity_failed")
        self.assertEqual(report["evidence_coverage"]["covered_sample_count"], 0)
        self.assertEqual(report["read_integrity"]["expected_evidence_valid_read_count"], 0)
        self.assertEqual(report["read_integrity"]["expected_evidence_without_valid_read_count"], 1)
        self.assertEqual(report["status"], "FAIL")

    def test_paginated_read_uses_next_start_and_validates_every_page(self):
        evidence = {
            "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/a.md", "content_sha256": "c" * 64,
            "line_range": {"start": 1, "end": 6, "unit": "source_line"},
        }
        base = {"status": "ok", "evidence_ref": evidence["evidence_ref"],
                "path": evidence["path"], "content_sha256": evidence["content_sha256"],
                "truncated": True}
        pages = [
            {**base, "line_range": {"start": 1, "end": 2, "unit": "source_line"},
             "text": "line 1\nline 2", "next_start_line": 3},
            {**base, "line_range": {"start": 3, "end": 4, "unit": "source_line"},
             "text": "line 3\nline 4", "next_start_line": 5},
            {**base, "truncated": False,
             "line_range": {"start": 5, "end": 6, "unit": "source_line"},
             "text": "line 5\nline 6", "next_start_line": None},
        ]
        report, client = self._run_sparse_sample(pages, evidence=evidence)
        row = report["rows"][0]
        self.assertEqual(row["read_status"], "ok")
        self.assertEqual(row["read_completeness"], "complete")
        self.assertEqual(row["read_page_count"], 3)
        self.assertTrue(row["read_matches_expected_reference"])
        self.assertEqual(row["expected_evidence_coverage"], "covered")
        self.assertEqual(report["read_integrity"]["full_read_rate"], 1.0)
        self.assertEqual(report["totals"]["full_read_rate"], 1.0)
        self.assertEqual(report["read_integrity"]["page_request_count"], 3)
        self.assertEqual(client.read_calls, 3)
        self.assertEqual(client.read_arguments[0], {
            "action": "read", "evidence_ref": evidence["evidence_ref"]})
        self.assertEqual(client.read_arguments[1]["start_line"], 3)
        self.assertEqual(client.read_arguments[2]["start_line"], 5)
        self.assertEqual(client.read_arguments[1]["end_line"], 6)

        invalid_variants = {
            "wrong ref": {**pages[1], "evidence_ref": "ev1_zyxwvutsrqponmlkjihgfedc"},
            "wrong digest": {**pages[1], "content_sha256": "d" * 64},
            "gap": {**pages[1], "line_range": {"start": 4, "end": 5,
                                                  "unit": "source_line"}},
            "wrong next_start_line": {**pages[0], "next_start_line": 4},
            "missing next_start_line": {**pages[0], "next_start_line": None},
        }
        for label, bad_second in invalid_variants.items():
            with self.subTest(page=label):
                report, _client = self._run_sparse_sample(
                    [pages[0], bad_second, pages[2]], evidence=evidence)
                self.assertEqual(report["status"], "FAIL")
                expected_status = ("identity_mismatch" if label in ("wrong ref", "wrong digest")
                                   else "invalid_payload")
                self.assertEqual(report["rows"][0]["read_status"], expected_status)
                self.assertEqual(report["rows"][0]["read_completeness"], "invalid")
                self.assertFalse(report["rows"][0]["read_matches_expected_reference"])

    def test_independent_search_chunks_union_read_to_cover_frozen_range(self):
        path = "knowledge/large-zh.md"
        digest = "c" * 64
        chunks = [
            {"evidence_ref": "ev1_aaaaaaaaaaaaaaaaaaaaaaaa", "path": path,
             "content_sha256": digest,
             "line_range": {"start": 78, "end": 83, "unit": "source_line"}},
            {"evidence_ref": "ev1_bbbbbbbbbbbbbbbbbbbbbbbb", "path": path,
             "content_sha256": digest,
             "line_range": {"start": 84, "end": 91, "unit": "source_line"}},
            {"evidence_ref": "ev1_cccccccccccccccccccccccc", "path": path,
             "content_sha256": digest,
             "line_range": {"start": 92, "end": 98, "unit": "source_line"}},
        ]
        pages = []
        for chunk in chunks:
            bounds = remote._source_line_bounds(chunk["line_range"])
            pages.append({
                "status": "ok", "evidence_ref": chunk["evidence_ref"], "path": path,
                "content_sha256": digest, "line_range": chunk["line_range"],
                "text": "\n".join(f"第 {line} 行：冻结证据内容" for line in
                                  range(bounds[0], bounds[1] + 1)),
                "truncated": False,
            })
        expected = {"path": path, "line_ranges": [[78, 98]],
                    "evidence_role": "direct_active_kb_support"}
        report, client = self._run_sparse_sample(
            pages, evidence=chunks[0], sample={"evidence_refs": [expected]},
            compact_overrides={"hits": chunks})
        row = report["rows"][0]
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(client.read_calls, 3)
        self.assertEqual(row["read_reference_count"], 3)
        self.assertEqual(row["fully_read_reference_count"], 3)
        self.assertFalse(row["read_matches_expected_reference"])
        self.assertTrue(row["read_union_matches_expected_reference"])
        self.assertEqual(row["expected_evidence_coverage"], "covered")
        self.assertEqual(report["read_integrity"]["full_read_rate"], 1.0)
        self.assertEqual(report["totals"]["readable_evidence_count"], 3)
        self.assertEqual(report["totals"]["full_read_rate"], 1.0)
        self.assertEqual([entry["read_line_range"] for entry in row["read_references"]],
                         [chunk["line_range"] for chunk in chunks])

    def test_retrieval_mismatch_does_not_count_as_invalid_read(self):
        expected = {"path": "knowledge/other.md", "line_ranges": [[1, 2]],
                    "evidence_role": "direct_active_kb_support"}
        report, _ = self._run_sparse_sample(sample={"evidence_refs": [expected]})
        self.assertEqual(report["rows"][0]["expected_evidence_coverage"], "path_or_range_mismatch")
        self.assertEqual(report["rows"][0]["read_status"], "ok")
        self.assertEqual(report["read_integrity"]["expected_evidence_valid_read_count"], 1)
        self.assertEqual(report["read_integrity"]["expected_evidence_without_valid_read_count"], 0)
        self.assertEqual(report["evidence_coverage"]["covered_sample_count"], 0)

    def test_structured_read_requires_matching_selector_and_nonempty_record(self):
        evidence = {
            "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/duo.json", "content_sha256": "c" * 64,
            "selector": "id=duo", "line_range": None,
        }
        expected = {
            "status": "ok", "evidence_ref": evidence["evidence_ref"],
            "path": evidence["path"], "content_sha256": evidence["content_sha256"],
            "selector": "id=duo", "record": {"id": "duo", "range": "120-240"},
        }
        valid, _ = self._run_sparse_sample(expected, evidence=evidence)
        self.assertEqual(valid["status"], "PARTIAL")
        self.assertEqual(valid["failures"], [])

        variants = {
            "wrong selector": {**expected, "selector": "id=other"},
            "missing selector": {key: value for key, value in expected.items() if key != "selector"},
            "missing record": {key: value for key, value in expected.items() if key != "record"},
            "empty record": {**expected, "record": {}},
            "id only": {**expected, "record": {"id": "duo", "range": "  "}},
            "record id mismatch": {**expected, "record": {"id": "other", "range": "120-240"}},
        }
        for label, read_result in variants.items():
            with self.subTest(result=label):
                report, _ = self._run_sparse_sample(read_result, evidence=evidence)
                self.assertEqual(report["status"], "FAIL")
                expected_status = ("identity_mismatch" if label in ("wrong selector", "missing selector")
                                   else "invalid_payload")
                self.assertEqual(report["rows"][0]["read_status"], expected_status)
                self.assertEqual(report["totals"]["readable_evidence_count"], 0)
                expected_check = ("evidence_read_identity" if expected_status == "identity_mismatch"
                                  else "evidence_payload")
                self.assertTrue(any(failure["check"] == expected_check
                                    for failure in report["failures"]))

    def test_structured_name_selector_is_validated_against_the_read_record(self):
        evidence = {
            "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/duo.json", "content_sha256": "c" * 64,
            "selector": "name=wall", "line_range": None,
        }
        valid, _ = self._run_sparse_sample(evidence=evidence)
        self.assertEqual(valid["failures"], [])
        self.assertEqual(valid["rows"][0]["expected_evidence_coverage"], "covered")

        invalid_records = (
            {"name": "other", "value": "content"},
            {"name": "wall", "value": "  "},
            {"name": "wall"},
        )
        for record in invalid_records:
            with self.subTest(record=record):
                read = {"status": "ok", "evidence_ref": evidence["evidence_ref"],
                        "path": evidence["path"], "content_sha256": evidence["content_sha256"],
                        "selector": evidence["selector"], "record": record}
                report, _ = self._run_sparse_sample(read, evidence=evidence)
                self.assertEqual(report["rows"][0]["read_status"], "invalid_payload")
                self.assertFalse(remote._read_matches_expected_reference(read, {
                    "path": evidence["path"], "selector": evidence["selector"],
                    "evidence_role": "direct_active_kb_support",
                }))

    def test_search_payload_requires_selector_or_source_line_range(self):
        evidence = {
            "evidence_ref": "ev1_abcdefghijklmnopqrstuvwx",
            "path": "knowledge/a.md", "content_sha256": "c" * 64,
        }
        for label, malformed in (
            ("no selector or range", evidence),
            ("invalid selector", {**evidence, "selector": "id=bad value", "line_range": None}),
        ):
            with self.subTest(result=label):
                report, client = self._run_sparse_sample(evidence=malformed)
                self.assertEqual(report["status"], "FAIL")
                self.assertEqual(report["rows"][0]["read_status"], "invalid_search_evidence")
                self.assertEqual(client.read_calls, 0)
                self.assertTrue(any(failure["check"] == "evidence_payload"
                                    for failure in report["failures"]))

    def test_snapshot_requires_clean_worktree_and_full_source_revision(self):
        valid, _ = self._run_sparse_sample()
        self.assertEqual(valid["status"], "PARTIAL")
        self.assertEqual(valid["failures"], [])

        for dirty in (None, True, "false", 0, [], {}):
            with self.subTest(source_worktree_dirty=dirty):
                report, _ = self._run_sparse_sample(
                    snapshot_overrides={"source_worktree_dirty": dirty})
                self.assertTrue(any(failure["check"] == "source_worktree"
                                    for failure in report["failures"]))
        for revision in (None, "", " ", "unknown", "abc", 1, [], {}, "g" * 40):
            with self.subTest(source_revision=revision):
                report, _ = self._run_sparse_sample(
                    snapshot_overrides={"source_revision": revision})
                self.assertTrue(any(failure["check"] == "source_revision"
                                    for failure in report["failures"]))
        for revision in (None, "", "unknown", 1, [], {}, "g" * 40):
            with self.subTest(index_source_revision=revision):
                report, _ = self._run_sparse_sample(
                    index_overrides={"source_revision": revision})
                self.assertTrue(any(failure["check"] == "index_source_revision"
                                    for failure in report["failures"]))
        for dirty in (None, True, False, 0, "1", "false", [], {}):
            with self.subTest(index_source_worktree_dirty=dirty):
                report, _ = self._run_sparse_sample(
                    index_overrides={"source_worktree_dirty": dirty})
                self.assertTrue(any(failure["check"] == "index_source_worktree"
                                    for failure in report["failures"]))

    def test_decode_tool_result_parses_json_text(self):
        payload = {"mode": "sparse", "hits": []}
        reply = {"result": {"isError": False, "content": [
            {"type": "text", "text": json.dumps(payload)},
        ]}}
        self.assertEqual(remote.decode_tool_result(reply), payload)

    def test_decode_tool_result_reports_rpc_error_without_echoing_body(self):
        with self.assertRaisesRegex(remote.RemoteMCPError, "32002"):
            remote.decode_tool_result({"error": {"code": -32002, "message": "rate limited"}})

    def test_evidence_reference_accepts_hit_or_structured_citation(self):
        ref, item = remote.evidence_reference({
            "hits": [{"evidence_ref": "ref-hit", "path": "knowledge/a.md"}],
        })
        self.assertEqual(ref, "ref-hit")
        self.assertEqual(item["path"], "knowledge/a.md")
        ref, item = remote.evidence_reference({
            "citation": {"evidence_ref": "ref-structured", "selector": "id=duo"},
        })
        self.assertEqual(ref, "ref-structured")
        self.assertEqual(item["selector"], "id=duo")

    def test_sparse_mode_degradation_matches_selection_source(self):
        result = {"mode": "sparse", "mode_source": "auto", "degraded": True,
                  "degradation_reason": "embedding_runtime_unavailable"}
        self.assertIsNone(remote.mode_issue(result, "sparse"))
        result["degradation_reason"] = None
        self.assertIn("embedding_runtime_unavailable", remote.mode_issue(result, None))
        explicit = {"mode": "sparse", "mode_source": "explicit", "degraded": False}
        self.assertIsNone(remote.mode_issue(explicit, "sparse"))
        explicit["degraded"] = True
        explicit["degradation_reason"] = "embedding_runtime_unavailable"
        self.assertIn("falsely reported", remote.mode_issue(explicit, "sparse"))

    def test_sparse_is_required_when_expected_mode_is_omitted(self):
        for mode in ("keyword", "hybrid"):
            with self.subTest(mode=mode):
                self.assertIn("expected sparse, got {}".format(mode),
                              remote.mode_issue({"mode": mode}, None))
        self.assertEqual(remote.build_parser().parse_args(["--url", "https://example.test"])
                         .expected_mode, "sparse")

    def test_structured_mode_is_allowed_but_cannot_be_the_only_mode(self):
        result = {"mode": "structured", "degraded": False}
        self.assertIsNone(remote.mode_issue(result, "sparse"))
        class StructuredOnlyClient:
            def initialize(self):
                return {"serverInfo": {"name": "test", "version": "1"},
                        "protocolVersion": "2025-03-26"}

            def tools_list(self):
                return [{"name": "mlog_kb", "inputSchema": {"properties": {
                    "action": {}, "response_mode": {},
                }}}]

            def call_kb(self, arguments):
                if arguments.get("action") == "read":
                    return {"status": "ok", "path": "knowledge/a.md"}, 10, 1.0
                structured = {
                    "mode": "structured", "status": "ok", "degraded": False,
                    "citation": {"evidence_ref": "ref-1", "path": "knowledge/a.md"},
                    "snapshot": {"corpus_sha256": "a" * 64,
                                 "source_revision": "a" * 40, "source_worktree_dirty": False,
                                 "index": {}},
                }
                return structured, 10, 1.0

        with patch.object(remote, "_expected_corpus_pin",
                          return_value=("b2-v1", "a" * 64, None)):
            report = remote.run(StructuredOnlyClient(),
                                [{"sample_id": "S-1", "query": "test",
                                  "b2_corpus_sha256": "a" * 64}], b"slice", None)
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any(item["check"] == "expected_mode_exercised"
                            for item in report["failures"]))

    def test_expected_no_evidence_is_a_valid_refusal_without_read(self):
        report, client = self._run_sparse_sample(
            sample={"knowledge_answerability": "unsupported",
                    "expected_dispositions": ["abstain", "clarify"],
                    "evidence_refs": []},
            compact_overrides={"status": "no_hits", "hits": [], "unavailable_hits": 0},
        )
        row = report["rows"][0]
        self.assertEqual(row["expected_no_evidence"], "expected_no_hit")
        self.assertEqual(row["read_status"], "not_attempted")
        self.assertEqual(client.read_calls, 0)
        self.assertEqual(report["expected_no_evidence_handling"]["correct_no_hit_count"], 1)
        self.assertEqual(report["read_integrity"]["attempted_count"], 0)
        self.assertEqual(report["failures"], [])

    def test_hit_for_expected_no_evidence_is_unadjudicated_not_relevant(self):
        report, client = self._run_sparse_sample(
            sample={"knowledge_answerability": "unsupported",
                    "expected_dispositions": ["abstain", "clarify"],
                    "evidence_refs": []},
        )
        row = report["rows"][0]
        self.assertEqual(row["expected_no_evidence"], "unadjudicated_hit")
        self.assertEqual(report["expected_no_evidence_handling"]["unadjudicated_hit_count"], 1)
        self.assertEqual(report["evidence_coverage"]["covered_sample_count"], 0)
        self.assertEqual(client.read_calls, 1)
        self.assertTrue(any(item["check"] == "expected_no_evidence"
                            for item in report["failures"]))

    def test_expected_evidence_requires_matching_path_and_range(self):
        for label, reference in (
            ("wrong path", {"path": "knowledge/other.md", "line_ranges": [[1, 2]],
                            "evidence_role": "direct_active_kb_support"}),
            ("wrong range", {"path": "knowledge/a.md", "line_ranges": [[20, 21]],
                             "evidence_role": "direct_active_kb_support"}),
        ):
            with self.subTest(result=label):
                report, _ = self._run_sparse_sample(sample={"evidence_refs": [reference]})
                self.assertEqual(report["rows"][0]["read_status"], "ok")
                self.assertNotEqual(report["rows"][0]["expected_evidence_coverage"], "covered")
                self.assertTrue(any(item["check"] == "expected_evidence_coverage"
                                    for item in report["failures"]))

    def test_expected_range_matching_respects_partial_source_roles(self):
        evidence = {"path": "knowledge/02-world/W05-heat.md",
                    "line_range": {"start": 47, "end": 63, "unit": "source_line"}}
        challenge = {"path": "knowledge/02-world/W05-heat.md",
                     "line_ranges": [[49, 64]], "evidence_role": "challenge_interpretation"}
        partial = {"path": "knowledge/02-world/W05-heat.md",
                   "line_ranges": [[63, 300]],
                   "evidence_role": "related_active_kb_context_not_sufficient"}
        self.assertTrue(remote._expected_evidence_match(evidence, challenge))
        self.assertTrue(remote._expected_evidence_match(evidence, partial))
        direct_nonoverlap = {**challenge, "line_ranges": [[1, 20]]}
        self.assertFalse(remote._expected_evidence_match(evidence, direct_nonoverlap))

    def test_frozen_no_evidence_and_heat_rows_use_their_adjudicated_contracts(self):
        samples, _raw = remote.load_samples(remote.DEFAULT_SLICE, 15)
        unsupported = next(sample for sample in samples if sample["sample_id"] == "BENCH.0084")
        self.assertEqual(unsupported["evidence_refs"], [])
        self.assertTrue(remote._expected_no_evidence(
            unsupported, remote._expected_evidence_references(unsupported)))

        heat = next(sample for sample in samples if sample["sample_id"] == "AMB-V1-005")
        expected = remote._expected_evidence_references(heat)
        self.assertTrue(expected)
        self.assertTrue(remote._expected_evidence_match({
            "path": "knowledge/02-world/W05-heat.md",
            "line_range": {"start": 47, "end": 63, "unit": "source_line"},
        }, expected[0]))

    def test_candidate_unavailable_is_not_scored_as_expected_no_evidence(self):
        sample = {
            "_candidate_adjudication": "unavailable",
            "knowledge_answerability": "unsupported",
            "expected_dispositions": ["abstain", "clarify"],
            "evidence_refs": [],
        }
        self.assertFalse(remote._expected_no_evidence(sample, []))
        sample["_candidate_adjudication"] = "no_evidence"
        self.assertTrue(remote._expected_no_evidence(sample, []))

    def test_load_samples_rejects_validation_rows(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "slice.jsonl"
            path.write_text(json.dumps({
                "sample_id": "V-1", "query": "test",
                "source_split": "validation", "validation_used": True,
            }) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Calibration"):
                remote.load_samples(path, 1)

    def _write_modified_slice(self, directory, transform):
        path = Path(directory) / "custom.jsonl"
        rows = [json.loads(line) for line in remote.DEFAULT_SLICE.read_text(
            encoding="utf-8").splitlines()]
        transform(rows)
        path.write_text("".join(json.dumps(row, ensure_ascii=False, sort_keys=True,
                                            separators=(",", ":")) + "\n"
                               for row in rows), encoding="utf-8")
        return path

    def test_custom_slice_must_match_frozen_manifest_bytes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            custom = Path(directory) / "identical.jsonl"
            custom.write_bytes(remote.DEFAULT_SLICE.read_bytes())
            samples, _ = remote.load_samples(custom, 15)
            self.assertEqual(len(samples), 15)

        with tempfile.TemporaryDirectory() as directory:
            path = self._write_modified_slice(
                directory, lambda rows: rows[0].update(query="tampered query"))
            with self.assertRaisesRegex(ValueError, "slice bytes do not match"):
                remote.load_samples(path, 15)

    def test_load_samples_rejects_reordered_or_duplicate_ids(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_modified_slice(directory, lambda rows: rows.reverse())
            with self.assertRaisesRegex(ValueError, "sample IDs do not match"):
                remote.load_samples(path, 15)

            path = self._write_modified_slice(directory, lambda rows: rows[0].update(
                sample_id=rows[1]["sample_id"]))
            with self.assertRaisesRegex(ValueError, "duplicate sample_id"):
                remote.load_samples(path, 15)

    def test_load_samples_rejects_wrong_parent_corpus(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_modified_slice(directory, lambda rows: rows[0].update(
                b2_corpus_sha256="0" * 64))
            with self.assertRaisesRegex(ValueError, "wrong parent B2 corpus"):
                remote.load_samples(path, 15)

    def test_index_metadata_must_stay_identical_across_samples(self):
        class ChangingIndexClient:
            compact_count = 0

            def initialize(self):
                return {"serverInfo": {"name": "test", "version": "1"},
                        "protocolVersion": "2025-03-26"}

            def tools_list(self):
                return [{"name": "mlog_kb", "inputSchema": {"properties": {
                    "action": {}, "response_mode": {},
                }}}]

            def call_kb(self, arguments):
                if arguments.get("action") == "read":
                    return {"status": "ok", "path": "knowledge/a.md"}, 10, 1.0
                mode = "sparse"
                metadata = {
                    "state": "available", "corpus_sha256": "a" * 64,
                    "source_revision": "b" * 40, "source_worktree_dirty": "0",
                    "embedding_model": "model", "embedding_dimensions": 8,
                    "schema_version": 1, "chunker_version": "v1",
                }
                if arguments.get("response_mode") == "compact":
                    self.compact_count += 1
                    metadata["cache_generation"] = self.compact_count
                else:
                    metadata["cache_generation"] = self.compact_count + 1
                result = {
                    "mode": mode, "status": "ok", "degraded": True,
                    "degradation_reason": "embedding_runtime_unavailable",
                    "hits": [{"evidence_ref": "ref-1", "path": "knowledge/a.md"}],
                    "snapshot": {"corpus_sha256": "a" * 64,
                                 "source_revision": "a" * 40, "source_worktree_dirty": False,
                                 "index": metadata},
                }
                return result, 10, 1.0

        samples = [{"sample_id": "S-1", "query": "one", "b2_corpus_sha256": "a" * 64},
                   {"sample_id": "S-2", "query": "two", "b2_corpus_sha256": "a" * 64}]
        with patch.object(remote, "_expected_corpus_pin",
                          return_value=("canonical-en-v5", "a" * 64, "c" * 40)):
            report = remote.run(ChangingIndexClient(), samples, b"slice", "sparse")
        self.assertEqual(report["observed_source_snapshot"]["corpus_sha256"], "a" * 64)
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any(item["check"] == "index_metadata_stability"
                            for item in report["failures"]))
        self.assertTrue(any(item["check"] == "pin_registry_revision"
                            for item in report["failures"]))
        self.assertEqual(report["evaluation_contract"]["name"],
                         "legacy cross-version historical-reference mismatch diagnostic")
        self.assertEqual(report["semantic_evidence_coverage"]["eligible_sample_count"], 0)
        self.assertEqual(report["semantic_evidence_coverage"]["sample_coverage_rate"], None)


if __name__ == "__main__":
    unittest.main()
