from __future__ import annotations

import sys
import unittest
import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests" / "kbruntime"))

from sparse_ranking_experiment import parse_numeric_facts, rank_candidates
from search_query import prepare_search_query
import kb
import kb_mode
import diagnose_sparse_ranking
from mlogent.mcp import queries as mcp_queries


def candidate(candidate_id: int, *, start: int, end: int, text: str,
              base_score: float, document_id: str = "DOC.A", path: str = "knowledge/a.md",
              source_snapshot: str = "revision|corpus", content_sha256: str = "a" * 64,
              game_version: str = "v160", domain: str = "world") -> dict:
    return {"candidate_id": candidate_id, "document_id": document_id,
            "path": path, "start": start, "end": end, "text": text,
            "base_score": base_score, "source_snapshot": source_snapshot,
            "content_sha256": content_sha256, "game_version": game_version,
            "domain": domain, "evidence_ref": f"ev1_{candidate_id}"}


class NumericParsingTests(unittest.TestCase):
    def test_integers_decimals_signs_ranges_percentages_and_units(self):
        facts, ignored = parse_numeric_facts(
            "24 px, 1.25 tiles, -2.5 s, 3-4 tiles, 50%, 500 ms")

        self.assertEqual(ignored, [])
        self.assertEqual([(fact.start, fact.end, fact.unit) for fact in facts], [
            (24.0, 24.0, "px"), (1.25, 1.25, "tile"), (-2.5, -2.5, "s"),
            (3.0, 4.0, "tile"), (0.5, 0.5, "ratio"), (0.5, 0.5, "s"),
        ])
        self.assertTrue(facts[3].is_range)

    def test_degenerate_range_keeps_its_syntactic_shape(self):
        facts, _ignored = parse_numeric_facts("3-3 tiles; 3 tiles")

        self.assertEqual([(fact.start, fact.end, fact.is_range) for fact in facts], [
            (3.0, 3.0, True), (3.0, 3.0, False),
        ])

    def test_identifier_version_date_and_line_numbers_are_ignored(self):
        facts, ignored = parse_numeric_facts(
            "v160.7; release 1.2.3; BENCH.0004; E01:44; lines 44-53; date 2026-12-12")

        self.assertEqual(facts, [])
        reasons = {item["reason"] for item in ignored}
        self.assertTrue({"version_like", "identifier", "source_or_line_reference", "date"}
                        <= reasons)

    def test_bare_decimal_remains_a_value_and_nearby_unit_is_normalized(self):
        facts, _ignored = parse_numeric_facts("heat is 1.25, or 1500 milliseconds")

        self.assertEqual([(fact.start, fact.unit) for fact in facts], [
            (1.25, None), (1.5, "s"),
        ])

    def test_msecs_is_a_known_millisecond_alias(self):
        facts, _ignored = parse_numeric_facts("duration is 500 msecs")

        self.assertEqual([(fact.start, fact.end, fact.unit, fact.raw_unit, fact.unit_known)
                          for fact in facts], [(0.5, 0.5, "s", "msecs", True)])
        equivalent = candidate(1, start=1, end=2, text="duration is 0.5 s", base_score=0.01)
        _selected, trace = rank_candidates("duration is 500 msecs", [equivalent],
                                           k=1, policy="numeric")
        self.assertGreater(trace["candidates"][0]["numeric_score_delta"], 0)


    def test_unknown_units_are_preserved_and_chinese_aliases_are_normalized(self):
        facts, _ignored = parse_numeric_facts(
            "24 V; 24 Hz; 24 px; 24 tile; 24 像素; 24 格子; 50%; 50 比例")

        self.assertEqual([(fact.start, fact.unit, fact.raw_unit, fact.unit_known)
                          for fact in facts], [
            (24.0, "V", "V", False), (24.0, "Hz", "Hz", False),
            (24.0, "px", "px", True), (24.0, "tile", "tile", True),
            (24.0, "px", "像素", True), (24.0, "tile", "格子", True),
            (0.5, "ratio", "%", True), (50.0, "proportion", "比例", True),
        ])

    def test_unknown_units_only_match_the_same_exact_unit_token(self):
        volts = candidate(1, start=1, end=2, text="电路电压为 24 V", base_score=0.01)
        hertz = candidate(2, start=3, end=4, text="电路电压为 24 Hz", base_score=0.01,
                          document_id="DOC.B", path="knowledge/b.md")
        unitless = candidate(3, start=5, end=6, text="电路电压为 24", base_score=0.01,
                             document_id="DOC.C", path="knowledge/c.md")

        _selected, trace = rank_candidates("电路电压为 24 V", [volts, hertz, unitless],
                                           k=3, policy="numeric")

        deltas = {item["candidate_id"]: item["numeric_score_delta"]
                  for item in trace["candidates"]}
        self.assertGreater(deltas[1], 0)
        self.assertLess(deltas[2], 0)
        self.assertEqual(deltas[3], 0)

        _selected, bare_trace = rank_candidates("电路电压为 24", [volts],
                                                k=1, policy="numeric")
        self.assertEqual(bare_trace["candidates"][0]["numeric_score_delta"], 0)

    def test_unknown_cjk_units_are_retained_and_compared_exactly(self):
        facts, _ignored = parse_numeric_facts("输出电压为24伏；输出电压为24安")

        self.assertEqual([(fact.unit, fact.raw_unit, fact.unit_known) for fact in facts], [
            ("伏", "伏", False), ("安", "安", False),
        ])
        same_unit = candidate(1, start=1, end=2, text="输出电压为24伏", base_score=0.01)
        other_unit = candidate(2, start=3, end=4, text="输出电压为24安", base_score=0.01,
                               document_id="DOC.B", path="knowledge/b.md")
        no_unit = candidate(3, start=5, end=6, text="输出电压为24", base_score=0.01,
                            document_id="DOC.C", path="knowledge/c.md")

        _selected, trace = rank_candidates("输出电压为24伏", [same_unit, other_unit, no_unit],
                                           k=3, policy="numeric")

        deltas = {item["candidate_id"]: item["numeric_score_delta"]
                  for item in trace["candidates"]}
        self.assertGreater(deltas[1], 0)
        self.assertLess(deltas[2], 0)
        self.assertEqual(deltas[3], 0)


class SearchParityTests(unittest.TestCase):
    def test_diagnostic_uses_the_shared_preparation_for_all_frozen_queries(self):
        query_file = ROOT / "tests" / "kbruntime" / "issue55_multilingual_queries_v1.jsonl"
        rows = diagnose_sparse_ranking._load_queries(
            query_file, "b09ad387c0fc892055e8942f8c2b9bc520dee006474fe54264ea9b5463e4c984")

        for row in rows:
            prepared = prepare_search_query(row["query"], include_official_terms=True)
            diagnostic = diagnose_sparse_ranking._expand_query(row["query"])
            with self.subTest(sample_id=row["sample_id"]):
                self.assertEqual(diagnostic["official_terms"], prepared.official_terms)
                self.assertEqual(diagnostic["official_identifier_expansions"],
                                 prepared.official_identifier_expansions)
                self.assertEqual(diagnostic["cjken_expanded_query"], prepared.expanded_query)
                self.assertEqual(diagnostic["cjken_alias_matches"], prepared.cjken_alias_matches)
                self.assertEqual(diagnose_sparse_ranking.kb._fts_query(prepared.expanded_query),
                                 diagnose_sparse_ranking.kb._fts_query(
                                     diagnostic["cjken_expanded_query"]))


class SparseRankingTests(unittest.TestCase):
    def test_bare_matching_number_needs_context_and_has_a_bounded_boost(self):
        relevant = candidate(1, start=10, end=14, text="payload conveyor is 24 px", base_score=0.01)
        unrelated = candidate(2, start=1, end=4, text="the model has 24 slots", base_score=0.009,
                              document_id="DOC.B", path="knowledge/b.md")
        selected, trace = rank_candidates("payload conveyor unit 24", [relevant, unrelated],
                                          k=2, policy="numeric")

        self.assertEqual([item["candidate_id"] for item in selected], [1, 2])
        self.assertAlmostEqual(trace["candidates"][0]["numeric_score_delta"], 0.000625)
        self.assertEqual(trace["candidates"][1]["numeric_score_delta"], 0)
        self.assertEqual(trace["candidates"][0]["numeric_feature_decisions"][0]["decision"],
                         "value_only_query_with_candidate_unit")

    def test_chinese_context_features_are_ranking_only(self):
        query = "单位能上普通载荷传送带吗？"
        _selected, trace = rank_candidates(query, [], k=3, policy="bundle")

        expanded_features = {word for row in trace["query_context_feature_expansions"]
                             for word in row["rank_only_features"]}
        self.assertTrue({"unit", "fit", "qualify", "pass", "ordinary", "standard"}
                        <= expanded_features)
        self.assertNotIn("unit", kb._fts_query(query))
        self.assertNotIn("qualify", kb._fts_query(query))

    def test_same_value_with_conflicting_units_is_explained_and_penalized(self):
        pixels = candidate(1, start=1, end=4, text="payload is 24 px", base_score=0.01)
        tiles = candidate(2, start=5, end=7, text="payload is 24 tiles", base_score=0.01,
                          document_id="DOC.B", path="knowledge/b.md")
        selected, trace = rank_candidates("payload 24 tiles", [pixels, tiles], k=2,
                                          policy="numeric")

        self.assertEqual([item["candidate_id"] for item in selected], [2, 1])
        decisions = {item["decision"] for item in trace["candidates"][0]["numeric_feature_decisions"]}
        self.assertIn("value_matches_but_units_conflict", decisions)
        self.assertLess(trace["candidates"][0]["numeric_score_delta"], 0)

    def test_chinese_dimension_aliases_match_only_their_own_known_unit(self):
        px = candidate(1, start=1, end=2, text="宽度为 24 px", base_score=0.01)
        tile = candidate(2, start=3, end=4, text="宽度为 24 tile", base_score=0.01,
                         document_id="DOC.B", path="knowledge/b.md")
        _selected, px_trace = rank_candidates("宽度为 24 像素", [px, tile], k=2,
                                              policy="numeric")
        px_deltas = {item["candidate_id"]: item["numeric_score_delta"]
                     for item in px_trace["candidates"]}
        self.assertGreater(px_deltas[1], 0)
        self.assertLess(px_deltas[2], 0)

        tiles = candidate(3, start=5, end=6, text="格子容量为 3 tiles", base_score=0.01,
                          document_id="DOC.C", path="knowledge/c.md")
        _selected, tile_trace = rank_candidates("格子容量为 3 格子", [tiles], k=1,
                                                policy="numeric")
        self.assertGreater(tile_trace["candidates"][0]["numeric_score_delta"], 0)

    def test_numeric_match_stays_inside_the_fact_sentence(self):
        split_facts = candidate(
            1, start=1, end=3,
            text="载荷容量为 48 kg。贴图宽度为 24 px。", base_score=0.01)
        together = candidate(
            2, start=4, end=5, text="载荷容量为 24 px。", base_score=0.009,
            document_id="DOC.B", path="knowledge/b.md")

        _selected, trace = rank_candidates("载荷容量为 24 px", [split_facts, together],
                                           k=2, policy="numeric")

        by_id = {item["candidate_id"]: item for item in trace["candidates"]}
        self.assertEqual(by_id[1]["numeric_feature_decisions"], [])
        self.assertEqual(by_id[1]["numeric_score_delta"], 0)
        self.assertGreater(by_id[2]["numeric_score_delta"], 0)
        self.assertEqual(
            by_id[2]["numeric_feature_decisions"][0]["decision"],
            "value_and_unit_match")

    def test_range_matches_require_both_endpoints_and_range_shape(self):
        exact = candidate(1, start=1, end=2,
                          text="payload capacity is 3-4 tiles", base_score=0.01)
        unequal = candidate(2, start=3, end=4,
                            text="payload capacity is 3-40 tiles", base_score=0.01,
                            document_id="DOC.B", path="knowledge/b.md")
        partial = candidate(3, start=5, end=6,
                            text="payload capacity is 4-5 tiles", base_score=0.01,
                            document_id="DOC.C", path="knowledge/c.md")
        scalar = candidate(4, start=7, end=8,
                           text="payload capacity is 3 tiles", base_score=0.01,
                           document_id="DOC.D", path="knowledge/d.md")

        _selected, trace = rank_candidates(
            "payload capacity is 3-4 tiles", [exact, unequal, partial, scalar],
            k=4, policy="numeric")

        by_id = {item["candidate_id"]: item for item in trace["candidates"]}
        self.assertEqual(by_id[1]["numeric_feature_decisions"][0]["decision"],
                         "value_range_and_unit_match")
        self.assertGreater(by_id[1]["numeric_score_delta"], 0)
        for candidate_id in (2, 3, 4):
            self.assertEqual(
                by_id[candidate_id]["numeric_feature_decisions"][0]["decision"],
                "range_value_conflict")
            self.assertLess(by_id[candidate_id]["numeric_score_delta"], 0)

    def test_degenerate_ranges_match_only_other_ranges(self):
        degenerate_range = candidate(
            1, start=1, end=2, text="payload capacity is 3-3 tiles", base_score=0.01)
        scalar = candidate(
            2, start=3, end=4, text="payload capacity is 3 tiles", base_score=0.01,
            document_id="DOC.B", path="knowledge/b.md")

        _selected, range_query_trace = rank_candidates(
            "payload capacity is 3-3 tiles", [degenerate_range, scalar],
            k=2, policy="numeric")
        by_id = {item["candidate_id"]: item for item in range_query_trace["candidates"]}
        self.assertEqual(by_id[1]["numeric_feature_decisions"][0]["decision"],
                         "value_range_and_unit_match")
        self.assertGreater(by_id[1]["numeric_score_delta"], 0)
        self.assertEqual(by_id[2]["numeric_feature_decisions"][0]["decision"],
                         "range_value_conflict")
        self.assertLess(by_id[2]["numeric_score_delta"], 0)

        _selected, scalar_query_trace = rank_candidates(
            "payload capacity is 3 tiles", [degenerate_range], k=1, policy="numeric")
        self.assertEqual(
            scalar_query_trace["candidates"][0]["numeric_feature_decisions"][0]["decision"],
            "range_value_conflict")
        self.assertLess(scalar_query_trace["candidates"][0]["numeric_score_delta"], 0)

    def test_adjacent_chunks_bundle_into_individual_top_k_slots(self):
        left = candidate(1, start=41, end=47, text="unit hitSize 24 px on payload blocks",
                         base_score=0.008)
        right = candidate(2, start=48, end=56, text="payload conveyor threshold is 3 tiles",
                          base_score=0.007)
        distractor = candidate(3, start=1, end=5, text="unrelated conveyor overview",
                               base_score=0.009, document_id="DOC.B", path="knowledge/b.md")
        selected, trace = rank_candidates("unit payload conveyor", [distractor, left, right],
                                          k=2, policy="bundle")

        self.assertEqual([item["candidate_id"] for item in selected], [1, 2])
        self.assertEqual([item["evidence_ref"] for item in selected], ["ev1_1", "ev1_2"])
        self.assertEqual([(item["start"], item["end"]) for item in selected], [(41, 47), (48, 56)])
        self.assertEqual(trace["returned_count"], 2)
        self.assertEqual(trace["final_top_k"], [1, 2])

    def test_bundle_rejects_incompatible_identity_snapshot_ranges_and_duplicates(self):
        base = candidate(1, start=1, end=5, text="payload unit facts", base_score=0.01)
        alternatives = [
            candidate(2, start=6, end=10, text="conveyor threshold facts", base_score=0.009,
                      content_sha256="b" * 64),
            candidate(3, start=6, end=10, text="conveyor threshold facts", base_score=0.009,
                      document_id="DOC.B"),
            candidate(4, start=6, end=10, text="conveyor threshold facts", base_score=0.009,
                      source_snapshot="other-revision|corpus"),
            candidate(5, start=20, end=25, text="conveyor threshold facts", base_score=0.009),
            candidate(6, start=6, end=10, text="payload unit facts", base_score=0.009),
            candidate(7, start=6, end=10, text="conveyor threshold facts", base_score=0.009,
                      game_version="v159"),
        ]

        selected, trace = rank_candidates("payload unit conveyor threshold", [base, *alternatives],
                                          k=2, policy="bundle")

        self.assertEqual(len(selected), 2)
        self.assertNotEqual({item["candidate_id"] for item in selected}, {1, 6})
        compatible = trace["candidates"][0]["adjacent_candidate_ids"]
        self.assertEqual(compatible, [6])
        duplicate = trace["candidates"][5]
        self.assertEqual(duplicate["redundancy_penalties"][0]["reason"],
                         "near_duplicate_adjacent_chunk")

    def test_bundle_members_use_slots_and_results_never_exceed_k(self):
        chunks = [candidate(index, start=index * 10, end=index * 10 + 4,
                            text=f"payload term{index} 24 px", base_score=0.01 - index / 1000)
                  for index in range(1, 5)]
        selected, trace = rank_candidates("payload 24", chunks, k=3, policy="numeric_bundle")

        self.assertLessEqual(len(selected), 3)
        self.assertEqual(trace["requested_k"], 3)
        self.assertEqual(trace["returned_count"], 3)

    def test_unsupported_strategy_and_nonpositive_k_fail_closed(self):
        item = candidate(1, start=1, end=1, text="unit 24 px", base_score=0.01)

        with self.assertRaises(ValueError):
            rank_candidates("unit 24", [item], k=1, policy="validation-tuned")
        with self.assertRaises(ValueError):
            rank_candidates("unit 24", [item], k=0)

    def test_runtime_experiment_returns_original_chunks_and_respects_k(self):
        with TemporaryDirectory() as directory:
            database = Path(directory) / "fixture.sqlite3"
            conn = sqlite3.connect(database)
            conn.executescript("""
                CREATE TABLE chunks(id INTEGER PRIMARY KEY, path TEXT, start INTEGER, end INTEGER,
                    kind TEXT, heading TEXT, text TEXT, vec BLOB, meta_json TEXT, content_hash TEXT);
                CREATE VIRTUAL TABLE fts USING fts5(text, heading, path, tokenize='trigram');
                CREATE TABLE index_meta(key TEXT PRIMARY KEY, value TEXT);
            """)
            metadata = {"document_id": "DOC.PAYLOAD", "domain": "world",
                        "game_version": ["v160"], "content_hash": "a" * 64}
            rows = [
                (1, 41, 47, "unit hitSize is 24 px for payload blocks"),
                (2, 48, 56, "ordinary payload conveyor threshold is 3 tiles"),
                (3, 80, 86, "unrelated history without query terms"),
            ]
            for candidate_id, start, end, text in rows:
                meta = dict(metadata)
                path = "knowledge/02-world/W08-payloads.md"
                conn.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?,?,?)",
                             (candidate_id, path, start, end, "doc", "Payloads", text, b"",
                              json.dumps(meta), meta["content_hash"]))
                conn.execute("INSERT INTO fts(rowid,text,heading,path) VALUES(?,?,?,?)",
                             (candidate_id, text, "Payloads", path))
            conn.executemany("INSERT INTO index_meta(key,value) VALUES(?,?)", [
                ("source_revision", "a" * 40), ("corpus_manifest_sha256", "b" * 64),
                ("schema_version", "2"),
            ])
            conn.commit()
            conn.close()

            with patch.object(kb, "ONLY_KNOWLEDGE", True):
                pool, query_details = diagnose_sparse_ranking._fixed_candidate_pool(
                    database, "payload conveyor unit 24")
            self.assertEqual(len(pool), 3)
            self.assertTrue(query_details["fts_query"])
            self.assertTrue(all(candidate["bm25_score"] <= 0 for candidate in pool))

            captured = []
            retrieve_pool = kb._sparse_candidate_pool
            hits = []

            def capture_pool(conn, query, candidate_limit, rows, *, with_scores=False):
                result = retrieve_pool(conn, query, candidate_limit, rows,
                                       with_scores=with_scores)
                captured.append({"query": query, "candidate_limit": candidate_limit,
                                 "candidate_ids": [int(item[0]) for item in result]})
                return result

            with patch.object(kb, "DB_PATH", database), \
                    patch.object(kb, "ASCII_BOOST", False), \
                    patch.object(kb, "ONLY_KNOWLEDGE", True), \
                    patch.object(kb, "DEDUPE_FILE", True), \
                    patch.object(kb, "_sparse_candidate_pool", side_effect=capture_pool), \
                    patch.object(kb_mode, "configured_mode", return_value="sparse"):
                response = mcp_queries._knowledge_legacy(
                    {"query": "payload conveyor unit 24", "k": 2, "kind": "knowledge"})
                hits = kb._search_unlocked(
                    "payload conveyor unit 24", k=2, scope="knowledge", mode="sparse",
                    sparse_experiment="bundle")

            self.assertNotEqual(response.get("mode"), "structured")
            mcp_candidate_pool = captured[0]
            self.assertEqual(mcp_candidate_pool["query"], query_details["effective_query"])
            self.assertEqual(mcp_candidate_pool["candidate_limit"], kb.CANDIDATES)
            self.assertEqual(mcp_candidate_pool["candidate_ids"],
                             [int(item["candidate_id"]) for item in pool])
            self.assertEqual(query_details["fts_query"], kb._fts_query(mcp_candidate_pool["query"]))

        self.assertEqual(response["mode"], "sparse")
        self.assertEqual(response["mode_source"], "explicit")
        self.assertEqual([(hit["start"], hit["end"]) for hit in hits], [(41, 47), (48, 56)])
        self.assertTrue(all(hit["content_hash"] for hit in hits))
        self.assertLessEqual(len(hits), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
