"""Validate and fingerprint the current knowledge-quality annotation set."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
from tempfile import TemporaryDirectory

from frozen_b2_source import (CONTENT_EQUIVALENT_B2_REVISION,
                              materialize as materialize_frozen_b2)

ROOT = Path(__file__).resolve().parents[2]
LABELS = ROOT / "tests/kbruntime/knowledge_quality_pilot.jsonl"
SOURCE = ROOT / "tests/kbruntime/golden_knowledge.jsonl"
CANDIDATES = ROOT / "tests/kbruntime/knowledge_quality_candidate_pool.jsonl"
REVIEW_LEDGER = ROOT / "tests/kbruntime/knowledge_quality_review_ledger.jsonl"
CHALLENGE_LEDGER = ROOT / "tests/kbruntime/knowledge_quality_ambiguity_challenge_v1.jsonl"
SNAPSHOT_MIGRATION = ROOT / "tests/kbruntime/knowledge_quality_snapshot_migration.json"
ALLOWED = {"answerable", "unsupported", "out_of_scope", "ambiguous"}
SCORED = ALLOWED - {"out_of_scope"}
CHALLENGE_VERSION = "ambiguity-challenge-v1.0.0"


def snapshot_identity(snapshot: dict) -> tuple[str, str] | None:
    revision = snapshot.get("source_revision")
    checksum = snapshot.get("corpus_sha256")
    if (snapshot.get("scope") == "knowledge"
            and snapshot.get("source_worktree_dirty") is False
            and re.fullmatch(r"[0-9a-f]{40}", str(revision))
            and re.fullmatch(r"[0-9a-f]{64}", str(checksum))):
        return revision, checksum
    return None


def knowledge_snapshot_blockers(ledger: list[dict], migration: dict | None = None) -> list[str]:
    """Require a single complete, clean provenance for scored adjudications."""
    identities = set()
    incomplete = 0
    for row in ledger:
        if row.get("knowledge_answerability") not in SCORED:
            continue
        snapshot = row.get("knowledge_corpus_snapshot") or {}
        # The original snapshot remains in the ledger when a later evidence
        # review explicitly records a different corpus.
        reviewed_at = row["review_governance"].get("reviewed_at")
        for entry in reversed(row.get("adjudication_history", [])):
            if reviewed_at and entry.get("superseded_by_reviewed_at") == reviewed_at:
                if "readjudication_corpus" in entry:
                    snapshot = entry["readjudication_corpus"] or {}
                break
        identity = snapshot_identity(snapshot)
        if migration and row["id"] in migration["covered_benchmark_ids"]:
            if identity == snapshot_identity(migration["original_snapshot"]):
                identity = snapshot_identity(migration["formal_snapshot"])
        if identity is None:
            incomplete += 1
        else:
            identities.add(identity)
    blockers = []
    if incomplete:
        blockers.append(f"{incomplete} scored records lack complete clean Knowledge snapshot provenance.")
    if len(identities) > 1:
        blockers.append("Scored records use mixed Knowledge snapshots (revision and corpus SHA-256).")
    if migration and identities != {snapshot_identity(migration["formal_snapshot"])}:
        blockers.append("Scored records do not all use the verified formal snapshot.")
    return blockers


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def validate_line_anchor(path: Path, anchor: dict, ident: str) -> None:
    span = anchor.get("range") or {}
    if not span.get("type") or not span.get("value"):
        raise ValueError("evidence range missing: " + ident)
    if span["type"] not in {"line", "line_range"}:
        return
    line_count = len(path.read_text(encoding="utf-8").splitlines())
    try:
        for token in str(span["value"]).split(","):
            parts = token.strip().split("-", 1)
            start = int(parts[0])
            end = int(parts[1]) if len(parts) == 2 else start
            if start < 1 or end < start or end > line_count:
                raise ValueError("line anchor outside file")
    except ValueError as exc:
        raise ValueError("invalid/out-of-file line anchor: " + ident + " -> " + str(span["value"])) from exc


def snapshot_path(root: Path, raw_path: str, ident: str, label: str) -> Path:
    relative = PurePosixPath(raw_path)
    if (not raw_path or "\\" in raw_path or relative.is_absolute()
            or any(part in {"", ".", ".."} for part in relative.parts)):
        raise ValueError(f"unsafe {label} evidence path: {raw_path}")
    path = root.joinpath(*relative.parts)
    if not path.is_file():
        raise ValueError(f"{label} evidence file missing: {ident} -> {raw_path}")
    return path


def validate_snapshot_reference(root: Path, item: dict, ident: str, label: str) -> None:
    path = snapshot_path(root, str(item.get("path", "")), ident, label)
    span = item.get("range") or {}
    if not span.get("type") or not span.get("value"):
        raise ValueError("evidence range missing: " + ident)
    validate_line_anchor(path, item, ident)


def validate_historical_evidence(labels: list[dict], ledger: list[dict],
                                 challenge: list[dict], candidates: list[dict],
                                 migration: dict | None) -> tuple[list[str], Counter]:
    """Check each path against its recorded source snapshot; report unpinned refs as stale."""
    with TemporaryDirectory(prefix="mlogent-quality-evidence-") as temporary:
        roots: dict[str, Path] = {}

        def root_for(revision: str) -> Path:
            if not re.fullmatch(r"[0-9a-f]{40}", revision):
                raise ValueError("evidence snapshot revision must be a full Git commit SHA")
            if revision not in roots:
                roots[revision] = materialize_frozen_b2(Path(temporary) / revision, revision)
            return roots[revision]

        pilot_root = root_for(CONTENT_EQUIVALENT_B2_REVISION)
        for row in labels:
            ident = str(row.get("id"))
            for item in row.get("evidence", []):
                validate_snapshot_reference(pilot_root, item, ident, "frozen B2")

        stale_ids = set()
        for row in ledger:
            ident = str(row.get("id"))
            refs = [item for item in row.get("evidence_refs", [])
                    if str(item.get("path", "")).startswith("knowledge/")]
            refs.extend(item for route in row.get("system_evidence_routes", [])
                        for item in route.get("evidence_refs", [])
                        if str(item.get("path", "")).startswith("knowledge/"))
            for item in row.get("evidence_refs", []):
                raw_path = str(item.get("path", ""))
                if raw_path and not raw_path.startswith("knowledge/"):
                    path = ROOT / raw_path
                    if not path.is_file():
                        raise ValueError("evidence reference invalid: " + ident)
                    validate_line_anchor(path, item, ident)
            if not refs:
                continue
            revision = ((row.get("knowledge_corpus_snapshot") or {}).get("source_revision"))
            if not revision:
                stale_ids.add(ident)
                continue
            snapshot_root = root_for(str(revision))
            for item in refs:
                validate_snapshot_reference(snapshot_root, item, ident, "pinned Knowledge")

        challenge_label_counts = Counter()
        if migration:
            revision = migration["formal_snapshot"]["source_revision"]
            challenge_root = root_for(str(revision))
            challenge_label_counts = challenge_counts(
                challenge, candidates, migration, snapshot_root=challenge_root)
        elif challenge:
            challenge_label_counts = challenge_counts(challenge, candidates, migration)
        return sorted(stale_ids), challenge_label_counts


def load_snapshot_migration(ledger: list[dict]) -> dict | None:
    if not SNAPSHOT_MIGRATION.is_file():
        return None
    migration = json.loads(SNAPSHOT_MIGRATION.read_text(encoding="utf-8"))
    original = snapshot_identity(migration["original_snapshot"])
    formal = snapshot_identity(migration["formal_snapshot"])
    covered = migration["covered_benchmark_ids"]
    expected = {row["id"] for row in ledger
                if row.get("knowledge_answerability") in SCORED
                and snapshot_identity(row.get("knowledge_corpus_snapshot") or {}) == original}
    if (not original or not formal or original[0] != formal[0] or original == formal
            or migration["benchmark_ledger_sha256"] != digest(REVIEW_LEDGER)
            or len(covered) != len(expected) or set(covered) != expected
            or not migration["verified_at"] or not migration["evidence_url"]
            or not re.fullmatch(r"[0-9a-f]{64}", migration["logical_chunks_sha256"])):
        raise ValueError("invalid Knowledge snapshot migration provenance")
    sources = migration["sources"]
    paths = [item["path"] for item in sources]
    if paths != sorted(set(paths)):
        raise ValueError("invalid Knowledge snapshot migration source paths")
    for key, identity in (("original_sha256", original), ("formal_sha256", formal)):
        manifest = "\n".join(f"{item['path']} {item[key]}" for item in sources)
        if hashlib.sha256(manifest.encode("utf-8")).hexdigest() != identity[1]:
            raise ValueError("Knowledge snapshot migration source digest mismatch")
    return migration


def challenge_counts(challenge: list[dict], candidates: list[dict],
                     migration: dict | None, *, snapshot_root: Path | None = None) -> Counter:
    counts = Counter()
    ids = {row["id"] for row in candidates}
    groups = {row["fact_group_id"] for row in candidates}
    queries = {" ".join(row["query"].casefold().split()) for row in candidates}
    indexed_paths = {row["path"] for row in migration["sources"]} if migration else set()
    for row in challenge:
        ident = row["id"]
        group = row["fact_group_id"]
        split = row["split_candidate"]
        query = " ".join(row["query"].casefold().split())
        gov = row["review_governance"]
        interpretations = row["interpretations"]
        if (row["dataset_version"] != CHALLENGE_VERSION or not re.fullmatch(r"AMB-V1-[0-9]{3}", ident)
                or ident in ids or not group or group in groups or not query or query in queries
                or split not in {"calibration", "validation"}
                or row["knowledge_answerability"] != "ambiguous" or row["system_answerability"] is not None
                or row["environment"] != "vanilla" or not row["clarification_question"].strip()
                or gov["method"] != "single_reviewer_evidence_adjudication"
                or gov["reviewer_id"] != "reviewer-01" or gov["reviewer_count"] != 1
                or datetime.fromisoformat(gov["reviewed_at"]).utcoffset() is None
                or len({item["condition"].strip() for item in interpretations} - {""}) < 2
                or len({item["answer"].strip() for item in interpretations} - {""}) < 2):
            raise ValueError("invalid or overlapping ambiguity challenge record: " + ident)
        for item in interpretations:
            anchor = item["evidence"]
            if (not item["condition"].strip() or not item["answer"].strip()
                    or anchor["path"] not in indexed_paths or not anchor["game_version"]
                    or anchor["range"]["type"] not in {"line", "line_range"}):
                raise ValueError("missing challenge interpretation evidence: " + ident)
            if snapshot_root is None:
                raise ValueError("challenge evidence has no pinned Knowledge snapshot: " + ident)
            validate_snapshot_reference(snapshot_root, anchor, ident, "formal Knowledge")
        ids.add(ident)
        groups.add(group)
        queries.add(query)
        counts[(split, "ambiguous")] += 1
    return counts


def build(*, freeze: bool = False) -> dict:
    labels, source = rows(LABELS), rows(SOURCE)
    candidates = rows(CANDIDATES) if CANDIDATES.is_file() else []
    review_ledger = rows(REVIEW_LEDGER) if REVIEW_LEDGER.is_file() else []
    challenge = rows(CHALLENGE_LEDGER) if CHALLENGE_LEDGER.is_file() else []
    migration = load_snapshot_migration(review_ledger)
    stale_historical_evidence_ids, challenge_label_counts = validate_historical_evidence(
        labels, review_ledger, challenge, candidates, migration)
    source_by_id = {row["id"]: row for row in source}
    if len(source_by_id) != len(source):
        raise ValueError("duplicate id in source retrieval gold")
    ids = [row.get("id") for row in labels]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate id in quality labels")
    group_splits = {}
    counts = Counter()
    pilot_review_statuses = Counter()
    unknown_source_ids = []
    for row in labels:
        ident = row.get("id")
        if ident not in source_by_id:
            unknown_source_ids.append(ident)
        elif row.get("query") != source_by_id[ident].get("query"):
            raise ValueError("label query differs from source query: " + str(ident))
        if row.get("knowledge_answerability") not in ALLOWED:
            raise ValueError("invalid knowledge_answerability label: " + str(ident))
        if row.get("system_answerability") is not None:
            raise ValueError("pilot dataset must not imply a system-level label: " + str(ident))
        if not all(row.get(key) for key in ("scope", "topic_group", "split", "label_reason")):
            raise ValueError("missing required annotation field: " + str(ident))
        if row["knowledge_answerability"] == "answerable" and not row.get("evidence"):
            raise ValueError("answerable row lacks evidence: " + str(ident))
        if row["knowledge_answerability"] != "answerable" and not (
                row.get("evidence_gap") or row.get("evidence")):
            raise ValueError("negative/ambiguous row lacks checked gap/evidence: " + str(ident))
        group, split = row["topic_group"], row["split"]
        prior = group_splits.setdefault(group, split)
        if prior != split:
            raise ValueError("topic group crosses splits: " + group)
        counts[(split, row["knowledge_answerability"])] += 1
        pilot_review_statuses[row.get("annotation", {}).get("primary_status", "missing")] += 1
    if unknown_source_ids:
        raise ValueError("quality labels refer to unknown source ids: " + ", ".join(unknown_source_ids))

    split_counts = defaultdict(dict)
    for (split, label), count in sorted(counts.items()):
        split_counts[split][label] = count
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout.strip()
    status_lines = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=all"],
                           check=True, capture_output=True, text=True,
                           encoding="utf-8").stdout.splitlines()
    generated_paths = {"MANIFEST.repo.sha256", "tests/kbruntime/knowledge_quality_manifest.json"}
    dirty_source_paths = []
    for line in status_lines:
        status_path = line[3:].split(" -> ")[-1].replace("\\", "/")
        if status_path not in generated_paths:
            dirty_source_paths.append(status_path)
    dirty = bool(dirty_source_paths)
    minimum_split_size = 100
    minimum_per_answerability_label = 20
    candidate_split_counts = Counter(row["split_candidate"] for row in candidates)
    candidate_groups = defaultdict(set)
    candidate_queries = defaultdict(set)
    candidate_ids = set()
    candidate_reviews = Counter()
    missing_candidate_sources = 0
    candidate_with_source_citation = 0
    candidate_with_exact_answer_doc = 0
    for row in candidates:
        if row["id"] in candidate_ids:
            raise ValueError("duplicate candidate id: " + row["id"])
        candidate_ids.add(row["id"])
        if not row.get("query") or not row.get("topic_group") or not row.get("fact_group_id") or not row.get("review_status"):
            raise ValueError("candidate query/topic group/fact group/review status missing: " + row["id"])
        if row.get("knowledge_answerability") is not None or row.get("system_answerability") is not None:
            raise ValueError("candidate pool must not silently assign knowledge/system labels: " + row["id"])
        if not row.get("source_evidence_candidates"):
            raise ValueError("candidate missing source reference: " + row["id"])
        for source in row["source_evidence_candidates"]:
            if not source.get("path") or not source.get("range", {}).get("value"):
                raise ValueError("candidate source range missing: " + row["id"])
        fact_group = row.get("fact_group_id") or row["topic_group"]
        candidate_groups[fact_group].add(row["split_candidate"])
        normalized_query = " ".join(row.get("query", "").casefold().split())
        candidate_queries[normalized_query].add(row["split_candidate"])
        candidate_reviews[row.get("review_status", "missing")] += 1
        for source in row.get("source_evidence_candidates", []):
            source_path = ROOT / source.get("path", "")
            source_range = source.get("range", {})
            if source_range.get("type") == "directory_inventory":
                inventory = source.get("inventory", {})
                glob = inventory.get("glob")
                entries = sorted(item.name for item in source_path.glob(glob or "*")
                                 if source_path.is_dir() and item.is_file()) if source_path.is_dir() else []
                inventory_digest = hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest()
                if (not source_path.is_dir() or not glob or entries != inventory.get("entries")
                        or len(entries) != inventory.get("count")
                        or inventory_digest != inventory.get("sha256")):
                    missing_candidate_sources += 1
                else:
                    validate_line_anchor(source_path, source, row["id"])
            elif not source_path.is_file():
                missing_candidate_sources += 1
            else:
                validate_line_anchor(source_path, source, row["id"])
        triage = row.get("automated_triage", {})
        candidate_with_source_citation += bool(triage.get("knowledge_docs_citing_source_basename"))
        candidate_with_exact_answer_doc += bool(triage.get("docs_containing_exact_candidate_answer"))
    if any(len(splits) != 1 for splits in candidate_groups.values()):
        raise ValueError("candidate topic group crosses split boundaries")
    if any(len(splits) != 1 for splits in candidate_queries.values()):
        raise ValueError("exact duplicate candidate query crosses split boundaries")
    ledger_ids = set()
    review_dispositions = Counter()
    evidence_statuses = Counter()
    triage_queues = Counter()
    follow_up_categories = Counter()
    ledger_group_splits = defaultdict(set)
    ledger_knowledge_labels = Counter()
    source_truth_statuses = Counter()
    source_truth_versions = Counter()
    source_truth_benchmark_statuses = Counter()
    review_methods = Counter()
    reviewer_counts = Counter()
    independent_review_required = Counter()
    reviewer_ids = Counter()
    review_timestamp_statuses = Counter()
    labeled_version_environment_statuses = Counter()
    knowledge_snapshot_revisions = Counter()
    knowledge_snapshot_digests = Counter()
    ledger_split_label_counts = Counter()
    ledger_by_id = {row.get("id"): row for row in review_ledger}
    for row in review_ledger:
        ident = row.get("id")
        if ident in ledger_ids:
            raise ValueError("duplicate review-ledger id: " + str(ident))
        ledger_ids.add(ident)
        if ident not in candidate_ids:
            raise ValueError("review ledger refers to unknown candidate: " + str(ident))
        knowledge_label = row.get("knowledge_answerability")
        if knowledge_label is not None and knowledge_label not in ALLOWED:
            raise ValueError("invalid adjudicated knowledge_answerability: " + str(ident))
        if row.get("system_answerability") is not None:
            raise ValueError("system_answerability requires a separate system-level adjudication: " + str(ident))
        if not all(row.get(key) for key in ("question_id", "review_disposition", "review_note",
                                            "evidence_status", "review_status", "fact_group_id")):
            raise ValueError("review/evidence/group field missing: " + str(ident))
        if row["question_id"] != ident:
            raise ValueError("question_id differs from id: " + str(ident))
        if not isinstance(row.get("environment_context"), dict):
            raise ValueError("environment_context missing: " + str(ident))
        if not isinstance(row.get("system_evidence_routes"), list):
            raise ValueError("system_evidence_routes must be a list: " + str(ident))
        governance = row.get("review_governance")
        if not isinstance(governance, dict) or governance.get("method") != "single_reviewer_evidence_adjudication":
            raise ValueError("review governance must declare single-reviewer adjudication: " + str(ident))
        if governance.get("reviewer_count") != 1 or governance.get("inter_rater_reliability") != "not_applicable":
            raise ValueError("single-reviewer governance metadata invalid: " + str(ident))
        if governance.get("independent_second_review_required") is not False:
            raise ValueError("single-reviewer policy must not require a second reviewer: " + str(ident))
        if not governance.get("reviewer_id") or governance.get("dataset_version") != "pilot-0.5.0":
            raise ValueError("reviewer identity/dataset version missing or mismatched: " + str(ident))
        timestamp = governance.get("reviewed_at")
        timestamp_status = governance.get("review_timestamp_status")
        if timestamp:
            try:
                datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            except (AttributeError, ValueError) as exc:
                raise ValueError("invalid review timestamp: " + str(ident)) from exc
            if timestamp_status != "recorded":
                raise ValueError("recorded review timestamp must use status=recorded: " + str(ident))
        elif timestamp_status != "historical_review_time_not_recorded":
            raise ValueError("missing historical timestamp must be explicitly declared: " + str(ident))
        if not governance.get("governance_updated_at"):
            raise ValueError("governance update timestamp missing: " + str(ident))
        review_methods[governance["method"]] += 1
        reviewer_counts[str(governance["reviewer_count"])] += 1
        independent_review_required[str(governance["independent_second_review_required"]).lower()] += 1
        reviewer_ids[governance["reviewer_id"]] += 1
        review_timestamp_statuses[timestamp_status] += 1
        knowledge_review = row.get("knowledge_evidence_review")
        if knowledge_label is not None:
            if not isinstance(knowledge_review, dict) or not knowledge_review.get("review_basis"):
                raise ValueError("adjudicated Knowledge label lacks review basis: " + str(ident))
            if knowledge_label == "answerable":
                direct_refs = [item for item in row.get("evidence_refs", [])
                               if item.get("role") == "direct_active_kb_support"]
                if not knowledge_review.get("directly_supports_answer") or not direct_refs:
                    raise ValueError("Knowledge answerable requires direct active-KB evidence: " + str(ident))
            elif not row.get("evidence_gap"):
                raise ValueError("non-answerable Knowledge label requires an evidence gap: " + str(ident))
            ledger_knowledge_labels[knowledge_label] += 1
            split_candidate = row.get("split_candidate")
            if split_candidate not in {"calibration", "validation"}:
                raise ValueError("labeled ledger record must belong to Calibration or Validation: " + str(ident))
            ledger_split_label_counts[(split_candidate, knowledge_label)] += 1
            context = row.get("environment_context", {})
            version_scope = row.get("version_scope", {})
            knowledge_version = (version_scope.get("knowledge_evidence_version") or
                                knowledge_review.get("version_basis"))
            corpus_snapshot = row.get("knowledge_corpus_snapshot", {})
            snapshot_pinned = bool(corpus_snapshot.get("source_revision") and
                                   corpus_snapshot.get("corpus_sha256") and
                                   corpus_snapshot.get("scope") == "knowledge")
            if snapshot_pinned:
                knowledge_snapshot_revisions[corpus_snapshot["source_revision"]] += 1
                knowledge_snapshot_digests[corpus_snapshot["corpus_sha256"]] += 1
            if (context.get("verified") is True and
                    (knowledge_version or snapshot_pinned) and
                    version_scope.get("status") not in {None, "not_yet_assessed"}):
                labeled_version_environment_statuses["checked"] += 1
            else:
                labeled_version_environment_statuses["needs_review"] += 1
        if row.get("review_disposition") == "cross_split_overlap_excluded":
            counterpart = ledger_by_id.get(row.get("cross_split_overlap_with"), {})
            if (knowledge_label is not None or not row.get("overlap_reason")
                    or row.get("canonical_question_id") != ident or row.get("duplicate_of") is not None
                    or counterpart.get("knowledge_answerability") not in ALLOWED - {"out_of_scope"}
                    or counterpart.get("split_candidate") == row.get("split_candidate")):
                raise ValueError("invalid cross-split overlap exclusion: " + str(ident))
        if row.get("review_disposition") == "duplicate_or_topic_overlap":
            if not row.get("canonical_question_id") or not row.get("overlap_reason"):
                raise ValueError("duplicate/overlap lacks canonical relation: " + str(ident))
            canonical = row["canonical_question_id"]
            if canonical not in candidate_ids:
                raise ValueError("canonical question is not in candidate pool: " + str(canonical))
            canonical_row = next(item for item in candidates if item["id"] == canonical)
            if canonical_row["split_candidate"] != row["split_candidate"]:
                raise ValueError("canonical question crosses candidate splits: " + str(ident))
            if row.get("duplicate_of"):
                if row["duplicate_of"] not in candidate_ids:
                    raise ValueError("duplicate target is not in candidate pool: " + str(row["duplicate_of"]))
                duplicate_row = next(item for item in candidates if item["id"] == row["duplicate_of"])
                if duplicate_row["split_candidate"] != row["split_candidate"]:
                    raise ValueError("duplicate question crosses candidate splits: " + str(ident))
        candidate_row = next(item for item in candidates if item["id"] == ident)
        if row["fact_group_id"] != candidate_row.get("fact_group_id", candidate_row["topic_group"]):
            raise ValueError("ledger fact group differs from candidate split group: " + str(ident))
        ledger_group_splits[row["fact_group_id"]].add(row["split_candidate"])
        review_dispositions[row["review_disposition"]] += 1
        evidence_statuses[row["evidence_status"]] += 1
        triage_queues[row.get("triage_queue", "missing")] += 1
        follow_up_categories[row.get("follow_up_category", "missing")] += 1
        for item in row.get("source_refs", []):
            path = ROOT / item.get("path", "")
            if not path.is_file():
                raise ValueError("source reference invalid: " + str(ident))
            validate_line_anchor(path, item, str(ident))
        source_truth = row.get("source_truth_review")
        if source_truth is not None:
            if source_truth.get("status") != "verified" or not source_truth.get("answer"):
                raise ValueError("source truth review incomplete: " + str(ident))
            if not source_truth.get("source_version") or not source_truth.get("source_repository_commit"):
                raise ValueError("source truth version/commit missing: " + str(ident))
            if source_truth.get("environment") != "vanilla_source_baseline":
                raise ValueError("source truth must declare its environment: " + str(ident))
            environment = row.get("environment_context", {})
            context_version = str(environment.get("game_version", "")).removesuffix("_src")
            if context_version and context_version != source_truth["source_version"]:
                raise ValueError("source truth version differs from review environment: " + str(ident))
            if environment.get("environment") != source_truth["environment"]:
                raise ValueError("source truth environment differs from review context: " + str(ident))
            source_repo = ROOT / "Mindustry-Source"
            actual_source_commit = subprocess.run(
                ["git", "-C", str(source_repo), "rev-parse", "HEAD"],
                check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()
            if actual_source_commit != source_truth["source_repository_commit"]:
                raise ValueError("pinned source commit differs from checkout: " + str(ident))
            if not source_truth.get("source_refs") or not source_truth.get("review_basis"):
                raise ValueError("source truth review lacks evidence/basis: " + str(ident))
            for item in source_truth["source_refs"]:
                path = ROOT / item.get("path", "")
                if not path.is_file():
                    raise ValueError("source truth reference invalid: " + str(ident))
                validate_line_anchor(path, item, str(ident))
                ref_version = str(item.get("game_version", "")).removesuffix("_src")
                if ref_version and ref_version != source_truth["source_version"]:
                    raise ValueError("source truth version differs from its anchor: " + str(ident))
            answer_status = source_truth.get("benchmark_answer_status")
            if answer_status not in {"matches_source", "conflicts_with_source"}:
                raise ValueError("source truth benchmark status missing/invalid: " + str(ident))
            source_truth_statuses[source_truth["status"]] += 1
            source_truth_versions[source_truth["source_version"]] += 1
            source_truth_benchmark_statuses[answer_status] += 1
        for item in row.get("evidence_refs", []):
            evidence_version = item.get("game_version")
            knowledge_version = (row.get("version_scope") or {}).get("knowledge_evidence_version")
            evidence_versions = {part.strip() for part in str(evidence_version or "").split("+") if part.strip()}
            reviewed_versions = {part.strip() for part in str(knowledge_version or "").split("+") if part.strip()}
            if evidence_versions and reviewed_versions and not evidence_versions.issubset(reviewed_versions):
                raise ValueError("Knowledge evidence version conflicts with version_scope: " + str(ident))
        if row.get("evidence_status") == "conflicting" and not isinstance(row.get("historical_conflict_record"), dict):
            raise ValueError("conflicting evidence requires an explicit conflict record: " + str(ident))
    if any(len(splits) > 1 for splits in ledger_group_splits.values()):
        raise ValueError("curator fact group crosses candidate splits")
    # challenge_label_counts was validated against the formal historical snapshot above.
    combined_counts = ledger_split_label_counts + challenge_label_counts
    ledger_split_counts = Counter()
    for (split_name, label), count in combined_counts.items():
        if label in SCORED:
            ledger_split_counts[split_name] += count
    distribution_missing = []
    maximum_label_shares = {}
    for split_name in ("calibration", "validation"):
        if ledger_split_counts[split_name] < minimum_split_size:
            distribution_missing.append(f"{split_name}: total {ledger_split_counts[split_name]}/{minimum_split_size}")
        for label in ("answerable", "unsupported", "ambiguous"):
            count = combined_counts[(split_name, label)]
            if count < minimum_per_answerability_label:
                distribution_missing.append(f"{split_name}/{label}: {count}/{minimum_per_answerability_label}")
        total = ledger_split_counts[split_name]
        maximum_share = (max((combined_counts[(split_name, label)] for label in SCORED))
                         / total) if total else 0.0
        maximum_label_shares[split_name] = round(maximum_share, 6)
        if maximum_share > 0.80:
            distribution_missing.append(f"{split_name}: largest label share {maximum_share:.1%} exceeds 80%")
    target_ready = not distribution_missing
    candidate_pool_ready = (len(candidates) >= 200 and
                            candidate_split_counts.get("calibration", 0) >= 100 and
                            candidate_split_counts.get("validation", 0) >= 100 and
                            all(row.get("review_status") == "pending_evidence_review"
                                for row in candidates))
    freeze_blockers = knowledge_snapshot_blockers(review_ledger + challenge, migration)
    if not migration:
        freeze_blockers.append("The formal Git-blob Knowledge snapshot has not been verified.")
    if stale_historical_evidence_ids:
        freeze_blockers.append(
            "Historical Knowledge evidence refs without a pinned snapshot remain stale: "
            + ", ".join(stale_historical_evidence_ids) + ".")
    if distribution_missing:
        freeze_blockers.append("Calibration/Validation sample or class minimums not met: " + "; ".join(distribution_missing) + ".")
    # Candidate pool remains an unlabeled work queue; final dispositions live in the ledger.
    unreviewed_candidates = len(candidate_ids - ledger_ids)
    if unreviewed_candidates:
        freeze_blockers.append(f"{unreviewed_candidates} candidate records lack a final ledger disposition.")
    if missing_candidate_sources:
        freeze_blockers.append(f"{missing_candidate_sources} candidate source references are missing from the worktree.")
    if labeled_version_environment_statuses.get("needs_review", 0):
        freeze_blockers.append("Some labeled records still need explicit Knowledge evidence version/environment adjudication.")
    if review_timestamp_statuses.get("historical_review_time_not_recorded", 0):
        freeze_blockers.append("Historical review timestamps are missing and must be captured during final single-reviewer adjudication.")
    if dirty:
        freeze_blockers.append("Source inputs are not committed in a clean Git revision.")
    if freeze and freeze_blockers:
        raise ValueError("cannot freeze knowledge-quality dataset: " + " ".join(freeze_blockers))
    return {
        "schema": "knowledge-quality-dataset-manifest/v1",
        "dataset_version": "pilot-0.5.0",
        "status": "frozen" if freeze else "eligible_for_freeze" if not freeze_blockers else "pilot_incomplete",
        "source_revision": head,
        "source_worktree_dirty": dirty,
        "source_gold_sha256": digest(SOURCE),
        "labels_sha256": digest(LABELS),
        "candidate_pool_sha256": digest(CANDIDATES) if CANDIDATES.is_file() else None,
        "sample_count": len(labels),
        "topic_group_count": len(group_splits),
        "split_counts": dict(split_counts),
        "review_candidate_count": len(candidates),
        "review_candidate_split_counts": dict(candidate_split_counts),
        "review_candidate_topic_group_count": len(candidate_groups),
        "review_candidate_knowledge_labels_assigned": sum(row.get("knowledge_answerability") is not None
                                                 for row in candidates),
        "review_candidate_system_labels_assigned": sum(row.get("system_answerability") is not None
                                                       for row in candidates),
        "review_candidate_pool_ready_for_evidence_review": candidate_pool_ready,
        "review_candidate_status_counts": dict(candidate_reviews),
        "review_candidate_source_refs_missing_from_worktree": missing_candidate_sources,
        "review_candidate_with_knowledge_source_citation": candidate_with_source_citation,
        "review_candidate_with_exact_answer_text_in_citing_doc": candidate_with_exact_answer_doc,
        "curator_review_ledger_count": len(review_ledger),
        "curator_review_ledger_sha256": digest(REVIEW_LEDGER) if REVIEW_LEDGER.is_file() else None,
        "curator_review_disposition_counts": dict(sorted(review_dispositions.items())),
        "curator_review_evidence_status_counts": dict(sorted(evidence_statuses.items())),
        "curator_review_queue_counts": dict(sorted(triage_queues.items())),
        "curator_review_follow_up_counts": dict(sorted(follow_up_categories.items())),
        "curator_review_explicit_disposition_count": len(review_ledger) - review_dispositions.get("pending_curator_review", 0),
        "curator_review_knowledge_labels_assigned": sum(row.get("knowledge_answerability") is not None
                                                         for row in review_ledger),
        "curator_review_knowledge_label_counts": dict(sorted(ledger_knowledge_labels.items())),
        "curator_review_source_truth_count": sum(source_truth_statuses.values()),
        "curator_review_source_truth_status_counts": dict(sorted(source_truth_statuses.items())),
        "curator_review_source_truth_version_counts": dict(sorted(source_truth_versions.items())),
        "curator_review_benchmark_answer_vs_source_counts": dict(sorted(source_truth_benchmark_statuses.items())),
        "curator_review_system_labels_assigned": sum(row.get("system_answerability") is not None
                                                     for row in review_ledger),
        "curator_review_system_evidence_route_counts": dict(sorted(Counter(
            route.get("route", "missing") for row in review_ledger
            for route in row.get("system_evidence_routes", [])).items())),
        "review_governance": {
            "method": "single_reviewer_evidence_adjudication",
            "method_counts": dict(sorted(review_methods.items())),
            "reviewer_count_counts": dict(sorted(reviewer_counts.items())),
            "reviewer_id_counts": dict(sorted(reviewer_ids.items())),
            "review_timestamp_status_counts": dict(sorted(review_timestamp_statuses.items())),
            "independent_second_review_required_counts": dict(sorted(independent_review_required.items())),
            "inter_rater_reliability": "not_applicable",
        },
        "curator_review_labeled_version_environment_status_counts": dict(sorted(labeled_version_environment_statuses.items())),
        "curator_review_knowledge_corpus_snapshot_revision_counts": dict(sorted(knowledge_snapshot_revisions.items())),
        "curator_review_knowledge_corpus_snapshot_sha256_counts": dict(sorted(knowledge_snapshot_digests.items())),
        "curator_review_unpinned_historical_evidence_ref_ids": stale_historical_evidence_ids,
        "inherited_pilot_primary_status_counts": dict(sorted(pilot_review_statuses.items())),
        "curator_review_split_label_counts": {
            split_name: dict(sorted((label, count) for (split, label), count in ledger_split_label_counts.items()
                                    if split == split_name))
            for split_name in ("calibration", "validation")
        },
        "formal_knowledge_snapshot": migration["formal_snapshot"] if migration else None,
        "snapshot_migration_sha256": digest(SNAPSHOT_MIGRATION) if migration else None,
        "ambiguity_challenge": {
            "dataset_version": CHALLENGE_VERSION,
            "ledger_sha256": digest(CHALLENGE_LEDGER) if CHALLENGE_LEDGER.is_file() else None,
            "split_label_counts": {
                split: {"ambiguous": challenge_label_counts[(split, "ambiguous")]}
                for split in ("calibration", "validation")
            },
        },
        "combined_split_label_counts": {
            split: {label: combined_counts[(split, label)] for label in sorted(ALLOWED)}
            for split in ("calibration", "validation")
        },
        "split_quality_requirements": {
            "minimum_split_size": minimum_split_size,
            "minimum_per_label": {
                "answerable": minimum_per_answerability_label,
                "unsupported": minimum_per_answerability_label,
                "ambiguous": minimum_per_answerability_label,
            },
            "out_of_scope_policy": "counted and reported separately; never merged into another label",
            "ambiguous_policy": "counted and evaluated separately; never merged into unsupported",
            "maximum_single_label_share": 0.80,
        },
        "curator_review_maximum_single_label_share": maximum_label_shares,
        "minimum_split_size": minimum_split_size,
        "target_split_sizes_met": target_ready,
        "manifest_frozen": freeze,
        "manifest_freeze_status": "frozen" if freeze else "not_frozen",
        "manifest_frozen_at": datetime.now().astimezone().isoformat(timespec="seconds") if freeze else None,
        "unreviewed_candidate_count": unreviewed_candidates,
        "manifest_freeze_blockers": freeze_blockers,
        "threshold_calibration_permitted": freeze,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="write tests/kbruntime/knowledge_quality_manifest.json")
    parser.add_argument("--freeze", action="store_true", help="freeze the dataset only when every manifest gate passes")
    args = parser.parse_args()
    if args.freeze and not args.write:
        parser.error("--freeze requires --write")
    result = build(freeze=args.freeze)
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.write:
        (ROOT / "tests/kbruntime/knowledge_quality_manifest.json").write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
