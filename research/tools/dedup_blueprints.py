#!/usr/bin/env python3
"""Canonical instruction-stream deduplication for Ili-Mindustry-schem.

Reuses `tools/msch_min.py` (`parse_base64`) from a checked-out snapshot of
`IliaryLS/Ili-Mindustry-schem` so binary TypeIO decoding stays identical to the
source index builder (`tools/build_index.py`).

Research-only helper under issue #31:
- Matches ledger snapshots strictly by `(source.repository, source.path, source.blob_sha)`
  using Git blob SHA-1 (`sha1("blob <len>\\0" + bytes)`), never by `blueprint_id` alone.
- Emits two separated deterministic queues:
  1. `code-review-queue.jsonl` (deduplicated by `logic_hash` across code-reviewed snapshots)
  2. `layout-integration-queue.jsonl` (per-deployment snapshot lacking layout/link integration)
- Blocks queue publication and ledger writeback on parse/HEAD verification failure.
- Reads and writes solely inside `research/` and never touches `knowledge/` or `main`.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HASH_ALGORITHM = "mlog-canon/v1"
DEFAULT_SCHEM_REPO = "IliaryLS/Ili-Mindustry-schem"
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")

CODE_REVIEWED_STAGES = frozenset({"reviewed", "verified", "accepted", "published"})
INTEGRATION_ASSESSED_STATES = frozenset({"reviewed", "verified", "passed", "assessed"})

SourceKey = tuple[str, str, str]  # (repository, path, blob_sha)


def canonicalize_lines(raw_lines: list[str]) -> list[str]:
    """Normalize line whitespace while preserving instruction order and jump addresses."""
    out: list[str] = []
    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            continue
        out.append(stripped)
    return out


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git_blob_sha1(data: bytes) -> str:
    """Compute Git's object SHA-1 (`blob <size>\\0<content>`)."""
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def verify_checkout_head(schem_root: Path, expected_commit: str, require_git: bool) -> str | None:
    """Verify git HEAD matches expected_commit when git metadata is present or required."""
    if not HEX40_RE.match(expected_commit):
        raise ValueError(f"--schem-commit must be a 40-char lowercase hex SHA, got: {expected_commit!r}")

    git_dir = schem_root / ".git"
    if not git_dir.exists() and not require_git:
        return None

    proc = subprocess.run(
        ["git", "-C", str(schem_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"failed to resolve git HEAD in {schem_root}: {proc.stderr.strip()}")
    actual_head = proc.stdout.strip().lower()
    if actual_head != expected_commit:
        raise RuntimeError(
            f"checkout HEAD mismatch in {schem_root}: expected {expected_commit}, got {actual_head}"
        )
    return actual_head


def load_index_entries(schem_root: Path) -> list[dict]:
    index_path = schem_root / "index.json"
    if index_path.is_file():
        raw_index = json.loads(index_path.read_text(encoding="utf-8"))
        if isinstance(raw_index, list):
            return raw_index
        if isinstance(raw_index, dict):
            entries = raw_index.get("blueprints") or raw_index.get("items")
            if isinstance(entries, list):
                return entries
    bp_root = schem_root / "blueprints"
    if not bp_root.is_dir():
        return []
    return [{"slug": p.name, "name": p.name} for p in sorted(bp_root.iterdir()) if p.is_dir()]


def is_code_reviewed(row: dict) -> bool:
    review = row.get("review") or {}
    stage = str(review.get("stage") or "").strip()
    return stage in CODE_REVIEWED_STAGES


def is_integration_assessed(row: dict) -> bool:
    review = row.get("review") or {}
    integration = str(review.get("integration") or "").strip()
    return integration in INTEGRATION_ASSESSED_STATES


def is_blocked(row: dict) -> bool:
    review = row.get("review") or {}
    stage = str(review.get("stage") or "").strip()
    runtime = str(review.get("runtime") or "").strip()
    return stage == "blocked" or runtime == "blocked"


def atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def run_dedup(
    *,
    schem_root: Path,
    schem_repo: str,
    schem_commit: str,
    verify_git_head: bool,
    ledger_path: Path,
    out_report: Path,
    out_code_queue: Path,
    out_integration_queue: Path,
    update_ledger: bool,
    allow_partial: bool = False,
) -> int:
    verified_head = verify_checkout_head(schem_root, schem_commit, require_git=verify_git_head)

    tools_dir = str((schem_root / "tools").resolve())
    inserted_path = False
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
        inserted_path = True
    try:
        import msch_min  # type: ignore[import-not-found]
    finally:
        if inserted_path and tools_dir in sys.path:
            sys.path.remove(tools_dir)

    entries = load_index_entries(schem_root)

    ledger_rows: list[dict] = []
    ledger_sha256: str | None = None
    ledger_by_source: dict[SourceKey, list[dict]] = defaultdict(list)
    ledger_by_id: dict[str, list[dict]] = defaultdict(list)

    if ledger_path.is_file():
        ledger_bytes = ledger_path.read_bytes()
        ledger_sha256 = sha256_bytes(ledger_bytes)
        for line in ledger_bytes.decode("utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            ledger_rows.append(row)
            src = row.get("source") or {}
            repo = str(src.get("repository") or "").strip()
            rel_path = str(src.get("path") or "").strip()
            blob_sha = str(src.get("blob_sha") or "").strip().lower()
            if repo and rel_path and blob_sha:
                ledger_by_source[(repo, rel_path, blob_sha)].append(row)
            bp_id = row.get("blueprint_id")
            if isinstance(bp_id, str) and bp_id:
                ledger_by_id[bp_id].append(row)

    by_logic_hash: dict[str, list[dict]] = defaultdict(list)
    by_proc_hash: dict[str, list[dict]] = defaultdict(list)
    decoded_by_source: dict[SourceKey, dict] = {}
    parse_errors: list[dict] = []
    skipped_non_logic = 0

    sorted_entries = sorted(
        entries,
        key=lambda e: str(e.get("slug") or e.get("id") or ""),
    )

    for entry in sorted_entries:
        bp_id = entry.get("slug") or entry.get("id")
        if not isinstance(bp_id, str) or not bp_id:
            continue
        rel_path = f"blueprints/{bp_id}/blueprint.txt"
        bp_file = schem_root / "blueprints" / bp_id / "blueprint.txt"
        if not bp_file.is_file():
            parse_errors.append({"blueprint_id": bp_id, "path": rel_path, "error": "missing blueprint.txt"})
            continue

        raw_bytes = bp_file.read_bytes()
        blob_sha = git_blob_sha1(raw_bytes)
        b64 = raw_bytes.decode("utf-8-sig").strip()
        try:
            sch = msch_min.parse_base64(b64)
        except Exception as exc:  # noqa: BLE001
            parse_errors.append(
                {
                    "blueprint_id": bp_id,
                    "path": rel_path,
                    "blob_sha": blob_sha,
                    "error": str(exc),
                }
            )
            continue

        logic_blocks = sch.get("logic") or []
        if not logic_blocks:
            skipped_non_logic += 1
            continue

        procs: list[dict] = []
        for idx, blk in enumerate(logic_blocks):
            canon_lines = canonicalize_lines(blk.get("lines") or [])
            proc_sha = sha256_bytes("\n".join(canon_lines).encode("utf-8"))
            procs.append(
                {
                    "index": idx,
                    "block": blk.get("block", ""),
                    "logic_version": blk.get("version"),
                    "x": blk.get("x"),
                    "y": blk.get("y"),
                    "instruction_count": len(canon_lines),
                    "link_count": len(blk.get("links") or []),
                    "proc_sha256": proc_sha,
                }
            )

        total_inst = sum(p["instruction_count"] for p in procs)
        sig = f"{HASH_ALGORITHM}\n" + "\n".join(
            f"{p['block']}:{p['instruction_count']}:{p['proc_sha256']}" for p in procs
        )
        logic_hash = sha256_bytes(sig.encode("utf-8"))

        source_key: SourceKey = (schem_repo, rel_path, blob_sha)
        matched_rows = ledger_by_source.get(source_key, [])
        same_slug_rows = ledger_by_id.get(bp_id, [])
        historical_snapshots = [
            {
                "sequence": r.get("sequence"),
                "commit": (r.get("source") or {}).get("commit"),
                "path": (r.get("source") or {}).get("path"),
                "blob_sha": (r.get("source") or {}).get("blob_sha"),
                "stage": (r.get("review") or {}).get("stage"),
            }
            for r in same_slug_rows
            if (
                str((r.get("source") or {}).get("repository") or "").strip(),
                str((r.get("source") or {}).get("path") or "").strip(),
                str((r.get("source") or {}).get("blob_sha") or "").strip().lower(),
            )
            != source_key
        ]

        rec = {
            "blueprint_id": bp_id,
            "name": str(entry.get("name") or bp_id),
            "source": {
                "repository": schem_repo,
                "commit": schem_commit,
                "path": rel_path,
                "blob_sha": blob_sha,
            },
            "processor_count": len(procs),
            "instruction_count": total_inst,
            "logic_hash": logic_hash,
            "logic_hash_version": HASH_ALGORITHM,
            "code_reviewed": any(is_code_reviewed(r) for r in matched_rows),
            "integration_assessed": any(is_integration_assessed(r) for r in matched_rows),
            "blocked": any(is_blocked(r) for r in matched_rows),
            "matched_ledger_sequences": [r.get("sequence") for r in matched_rows if "sequence" in r],
            "historical_slug_snapshots": historical_snapshots,
        }
        decoded_by_source[source_key] = rec
        by_logic_hash[logic_hash].append(rec)

        for p in procs:
            by_proc_hash[p["proc_sha256"]].append(
                {
                    "blueprint_id": bp_id,
                    "name": rec["name"],
                    "source": rec["source"],
                    "proc_index": p["index"],
                    "block": p["block"],
                    "instructions": p["instruction_count"],
                }
            )

    is_complete = len(parse_errors) == 0

    duplicate_clusters = sorted(
        [
            {
                "logic_hash": lh,
                "logic_hash_version": HASH_ALGORITHM,
                "count": len(grp),
                "instruction_count": grp[0]["instruction_count"],
                "processor_count": grp[0]["processor_count"],
                "any_code_reviewed": any(m["code_reviewed"] for m in grp),
                "all_integration_assessed": all(m["integration_assessed"] for m in grp),
                "members": sorted(grp, key=lambda m: (m["blueprint_id"], m["source"]["blob_sha"])),
            }
            for lh, grp in by_logic_hash.items()
            if len(grp) > 1
        ],
        key=lambda x: (-x["count"], -x["instruction_count"], x["logic_hash"]),
    )

    shared_modules = sorted(
        [
            {
                "proc_sha256": ph,
                "instruction_count": refs[0]["instructions"],
                "blueprint_count": len({r["blueprint_id"] for r in refs}),
                "refs": sorted(refs, key=lambda r: (r["blueprint_id"], r["proc_index"])),
            }
            for ph, refs in by_proc_hash.items()
            if len({r["blueprint_id"] for r in refs}) > 1
        ],
        key=lambda x: (-x["blueprint_count"], -x["instruction_count"], x["proc_sha256"]),
    )

    # Queue 1: Static code-review queue (deduplicated by logic_hash; skipped only if a
    # matching snapshot in the cluster already has a code-reviewed stage).
    code_review_queue: list[dict] = []
    for lh, grp in by_logic_hash.items():
        if any(m["code_reviewed"] for m in grp):
            continue
        ordered_members = sorted(grp, key=lambda m: (m["blocked"], m["blueprint_id"]))
        rep = ordered_members[0]
        code_review_queue.append(
            {
                "queue_type": "code_review",
                "source_repository": schem_repo,
                "source_commit": schem_commit,
                "ledger_sha256": ledger_sha256,
                "logic_hash": lh,
                "logic_hash_version": HASH_ALGORITHM,
                "blueprint_id": rep["blueprint_id"],
                "name": rep["name"],
                "source": rep["source"],
                "processor_count": rep["processor_count"],
                "instruction_count": rep["instruction_count"],
                "duplicate_count": len(ordered_members),
                "aliases": [
                    {
                        "blueprint_id": m["blueprint_id"],
                        "name": m["name"],
                        "source": m["source"],
                        "blocked": m["blocked"],
                        "matched_ledger_sequences": m["matched_ledger_sequences"],
                        "historical_slug_snapshots": m["historical_slug_snapshots"],
                    }
                    for m in ordered_members[1:]
                ],
                "blocked": rep["blocked"],
                "matched_ledger_sequences": rep["matched_ledger_sequences"],
                "historical_slug_snapshots": rep["historical_slug_snapshots"],
            }
        )
    code_review_queue.sort(key=lambda x: (-x["instruction_count"], x["blueprint_id"], x["logic_hash"]))

    # Queue 2: Layout/link integration queue (per-deployment snapshot; same logic_hash
    # with different layout/links CANNOT reuse deployment evidence).
    layout_integration_queue: list[dict] = []
    for lh, grp in by_logic_hash.items():
        reviewed_siblings = sorted(
            [
                {
                    "blueprint_id": m["blueprint_id"],
                    "source": m["source"],
                    "matched_ledger_sequences": m["matched_ledger_sequences"],
                }
                for m in grp
                if m["code_reviewed"]
            ],
            key=lambda s: s["blueprint_id"],
        )
        for m in grp:
            if m["integration_assessed"]:
                continue
            layout_integration_queue.append(
                {
                    "queue_type": "layout_integration",
                    "source_repository": schem_repo,
                    "source_commit": schem_commit,
                    "ledger_sha256": ledger_sha256,
                    "logic_hash": lh,
                    "logic_hash_version": HASH_ALGORITHM,
                    "blueprint_id": m["blueprint_id"],
                    "name": m["name"],
                    "source": m["source"],
                    "processor_count": m["processor_count"],
                    "instruction_count": m["instruction_count"],
                    "code_reviewed": m["code_reviewed"],
                    "static_code_evidence_available": len(reviewed_siblings) > 0,
                    "code_reviewed_siblings": reviewed_siblings,
                    "blocked": m["blocked"],
                    "matched_ledger_sequences": m["matched_ledger_sequences"],
                    "historical_slug_snapshots": m["historical_slug_snapshots"],
                }
            )
    layout_integration_queue.sort(key=lambda x: (-x["instruction_count"], x["blueprint_id"], x["logic_hash"]))

    # Unmatched ledger records (historical commits, changed blobs, or non-logic/absent entries)
    unmatched_ledger_records = [
        {
            "sequence": r.get("sequence"),
            "blueprint_id": r.get("blueprint_id"),
            "source": r.get("source"),
            "stage": (r.get("review") or {}).get("stage"),
        }
        for r in ledger_rows
        if (
            str((r.get("source") or {}).get("repository") or "").strip(),
            str((r.get("source") or {}).get("path") or "").strip(),
            str((r.get("source") or {}).get("blob_sha") or "").strip().lower(),
        )
        not in decoded_by_source
    ]

    can_publish_queues = is_complete or allow_partial
    updated_ledger_count = 0
    ledger_writeback_status = "skipped_flag_off"

    if update_ledger:
        if not can_publish_queues:
            ledger_writeback_status = "blocked_incomplete_parse"
        elif not ledger_rows:
            ledger_writeback_status = "skipped_empty_or_missing_ledger"
        else:
            for row in ledger_rows:
                src = row.get("source") or {}
                key: SourceKey = (
                    str(src.get("repository") or "").strip(),
                    str(src.get("path") or "").strip(),
                    str(src.get("blob_sha") or "").strip().lower(),
                )
                matched = decoded_by_source.get(key)
                if matched is None:
                    continue
                if (
                    row.get("logic_hash") != matched["logic_hash"]
                    or row.get("logic_hash_version") != HASH_ALGORITHM
                ):
                    row["logic_hash"] = matched["logic_hash"]
                    row["logic_hash_version"] = HASH_ALGORITHM
                    updated_ledger_count += 1
            atomic_write_text(
                ledger_path,
                "\n".join(json.dumps(r, ensure_ascii=False) for r in ledger_rows) + "\n",
            )
            ledger_writeback_status = "updated"

    report = {
        "schema": "blueprint-dedup-report/v1",
        "status": "complete" if is_complete else "incomplete",
        "queues_published": can_publish_queues,
        "hash_algorithm": HASH_ALGORITHM,
        "source_repository": schem_repo,
        "source_commit": schem_commit,
        "verified_checkout_head": verified_head,
        "ledger_path": str(ledger_path),
        "ledger_sha256": ledger_sha256,
        "ledger_writeback_status": ledger_writeback_status,
        "coverage_disclaimer": (
            "Counts reflect static instruction extraction against the pinned source snapshot only; "
            "complete semantic, runtime, and deployment coverage is not claimed."
        ),
        "summary": {
            "index_entries": len(entries),
            "skipped_non_logic": skipped_non_logic,
            "parsed_logic_blueprints": len(decoded_by_source),
            "unique_logic_hashes": len(by_logic_hash),
            "duplicate_cluster_count": len(duplicate_clusters),
            "shared_processor_module_count": len(shared_modules),
            "code_review_queue_count": len(code_review_queue),
            "layout_integration_queue_count": len(layout_integration_queue),
            "ledger_rows_loaded": len(ledger_rows),
            "ledger_exact_source_matches": len(ledger_rows) - len(unmatched_ledger_records),
            "ledger_unmatched_historical_or_absent": len(unmatched_ledger_records),
            "ledger_logic_hash_updated": updated_ledger_count,
            "parse_errors": len(parse_errors),
        },
        "duplicate_clusters": duplicate_clusters,
        "shared_processor_modules": shared_modules,
        "unmatched_ledger_records": unmatched_ledger_records,
        "parse_errors": parse_errors,
    }
    atomic_write_text(out_report, json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    if can_publish_queues:
        atomic_write_text(
            out_code_queue,
            "\n".join(json.dumps(item, ensure_ascii=False) for item in code_review_queue)
            + ("\n" if code_review_queue else ""),
        )
        atomic_write_text(
            out_integration_queue,
            "\n".join(json.dumps(item, ensure_ascii=False) for item in layout_integration_queue)
            + ("\n" if layout_integration_queue else ""),
        )

    print(
        f"status={report['status']} parsed={len(decoded_by_source)} "
        f"unique={len(by_logic_hash)} code_queue={len(code_review_queue)} "
        f"integration_queue={len(layout_integration_queue)} "
        f"parse_errors={len(parse_errors)}"
    )
    return 0 if is_complete else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schem-root", type=Path, required=True)
    parser.add_argument("--schem-repo", default=DEFAULT_SCHEM_REPO)
    parser.add_argument("--schem-commit", required=True)
    parser.add_argument(
        "--verify-git-head",
        action="store_true",
        help="Require --schem-root to be a git checkout whose HEAD equals --schem-commit.",
    )
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--out-report", type=Path, required=True)
    parser.add_argument("--out-code-queue", type=Path, required=True)
    parser.add_argument("--out-integration-queue", type=Path, required=True)
    parser.add_argument(
        "--update-ledger",
        action="store_true",
        help="Backfill logic_hash and logic_hash_version on exact (repository, path, blob_sha) matches.",
    )
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="Publish queues/writeback even when parse_errors > 0 (still exits non-zero).",
    )
    args = parser.parse_args()

    return run_dedup(
        schem_root=args.schem_root,
        schem_repo=args.schem_repo,
        schem_commit=args.schem_commit.strip().lower(),
        verify_git_head=args.verify_git_head,
        ledger_path=args.ledger,
        out_report=args.out_report,
        out_code_queue=args.out_code_queue,
        out_integration_queue=args.out_integration_queue,
        update_ledger=args.update_ledger,
        allow_partial=args.allow_partial,
    )


if __name__ == "__main__":
    raise SystemExit(main())
