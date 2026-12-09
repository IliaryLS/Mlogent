#!/usr/bin/env python3
"""Canonical instruction-stream deduplication for Ili-Mindustry-schem.

Reuses `tools/msch_min.py` (`parse_base64`) from a checked-out snapshot of
`IliaryLS/Ili-Mindustry-schem` so binary TypeIO decoding stays identical to the
source index builder (`tools/build_index.py`).

Research-only helper under issue #31: reads and writes solely inside
`research/blueprints/` and never touches `knowledge/` or release manifests.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys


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
    return [{"slug": p.name, "name": p.name} for p in sorted(bp_root.iterdir()) if p.is_dir()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schem-root", type=Path, required=True)
    parser.add_argument("--schem-commit", required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--out-report", type=Path, required=True)
    parser.add_argument("--out-queue", type=Path, required=True)
    parser.add_argument(
        "--update-ledger",
        action="store_true",
        help="Backfill computed logic_hash into --ledger if the file exists.",
    )
    args = parser.parse_args()

    sys.path.insert(0, str(args.schem_root / "tools"))
    import msch_min  # type: ignore[import-not-found]

    entries = load_index_entries(args.schem_root)

    ledger_rows: list[dict] = []
    reviewed_ids: set[str] = set()
    if args.ledger.is_file():
        for line in args.ledger.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            ledger_rows.append(row)
            bp_id = row.get("blueprint_id")
            if isinstance(bp_id, str) and bp_id:
                reviewed_ids.add(bp_id)

    by_logic_hash: dict[str, list[dict]] = defaultdict(list)
    by_proc_hash: dict[str, list[dict]] = defaultdict(list)
    logic_hash_by_id: dict[str, str] = {}
    parse_errors: list[dict] = []
    skipped_non_logic = 0

    for entry in entries:
        bp_id = entry.get("slug") or entry.get("id")
        if not isinstance(bp_id, str) or not bp_id:
            continue
        bp_file = args.schem_root / "blueprints" / bp_id / "blueprint.txt"
        if not bp_file.is_file():
            parse_errors.append({"blueprint_id": bp_id, "error": "missing blueprint.txt"})
            continue

        raw_bytes = bp_file.read_bytes()
        b64 = raw_bytes.decode("utf-8-sig").strip()
        try:
            sch = msch_min.parse_base64(b64)
        except Exception as exc:  # noqa: BLE001
            parse_errors.append({"blueprint_id": bp_id, "error": str(exc)})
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
        sig = "mlog-canon/v1\n" + "\n".join(
            f"{p['block']}:{p['instruction_count']}:{p['proc_sha256']}" for p in procs
        )
        logic_hash = sha256_bytes(sig.encode("utf-8"))
        logic_hash_by_id[bp_id] = logic_hash

        rec = {
            "blueprint_id": bp_id,
            "name": str(entry.get("name") or bp_id),
            "blob_sha256": sha256_bytes(raw_bytes),
            "processor_count": len(procs),
            "instruction_count": total_inst,
            "logic_hash": logic_hash,
            "already_reviewed": bp_id in reviewed_ids,
        }
        by_logic_hash[logic_hash].append(rec)
        for p in procs:
            by_proc_hash[p["proc_sha256"]].append(
                {
                    "blueprint_id": bp_id,
                    "name": rec["name"],
                    "proc_index": p["index"],
                    "block": p["block"],
                    "instructions": p["instruction_count"],
                }
            )

    updated_ledger_count = 0
    if args.update_ledger and ledger_rows:
        for row in ledger_rows:
            bp_id = row.get("blueprint_id")
            if bp_id in logic_hash_by_id and row.get("logic_hash") != logic_hash_by_id[bp_id]:
                row["logic_hash"] = logic_hash_by_id[bp_id]
                updated_ledger_count += 1
        args.ledger.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in ledger_rows) + "\n",
            encoding="utf-8",
        )

    duplicate_clusters = sorted(
        [
            {
                "logic_hash": lh,
                "count": len(grp),
                "instruction_count": grp[0]["instruction_count"],
                "processor_count": grp[0]["processor_count"],
                "members": grp,
            }
            for lh, grp in by_logic_hash.items()
            if len(grp) > 1
        ],
        key=lambda x: (-x["count"], -x["instruction_count"]),
    )

    shared_modules = sorted(
        [
            {
                "proc_sha256": ph,
                "instruction_count": refs[0]["instructions"],
                "blueprint_count": len({r["blueprint_id"] for r in refs}),
                "refs": refs,
            }
            for ph, refs in by_proc_hash.items()
            if len({r["blueprint_id"] for r in refs}) > 1
        ],
        key=lambda x: (-x["blueprint_count"], -x["instruction_count"]),
    )

    unreviewed_queue = sorted(
        [
            {
                "blueprint_id": grp[0]["blueprint_id"],
                "name": grp[0]["name"],
                "logic_hash": lh,
                "duplicate_count": len(grp),
                "aliases": [g["blueprint_id"] for g in grp[1:]],
                "processor_count": grp[0]["processor_count"],
                "instruction_count": grp[0]["instruction_count"],
            }
            for lh, grp in by_logic_hash.items()
            if not any(g["already_reviewed"] for g in grp)
        ],
        key=lambda x: (-x["instruction_count"], x["blueprint_id"]),
    )

    args.out_report.parent.mkdir(parents=True, exist_ok=True)
    args.out_report.write_text(
        json.dumps(
            {
                "schema": "blueprint-dedup-report/v0",
                "hash_algorithm": "mlog-canon/v1",
                "source_repository": "IliaryLS/Ili-Mindustry-schem",
                "source_commit": args.schem_commit,
                "summary": {
                    "index_entries": len(entries),
                    "skipped_non_logic": skipped_non_logic,
                    "parsed_logic_blueprints": sum(len(g) for g in by_logic_hash.values()),
                    "unique_logic_hashes": len(by_logic_hash),
                    "duplicate_cluster_count": len(duplicate_clusters),
                    "shared_processor_module_count": len(shared_modules),
                    "unreviewed_unique_count": len(unreviewed_queue),
                    "ledger_rows_loaded": len(ledger_rows),
                    "ledger_logic_hash_updated": updated_ledger_count,
                    "parse_errors": len(parse_errors),
                },
                "duplicate_clusters": duplicate_clusters,
                "shared_processor_modules": shared_modules,
                "parse_errors": parse_errors,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    args.out_queue.parent.mkdir(parents=True, exist_ok=True)
    args.out_queue.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in unreviewed_queue)
        + ("\n" if unreviewed_queue else ""),
        encoding="utf-8",
    )

    print(
        f"ok: parsed={sum(len(g) for g in by_logic_hash.values())} "
        f"unique={len(by_logic_hash)} "
        f"dup_clusters={len(duplicate_clusters)} "
        f"unreviewed_queue={len(unreviewed_queue)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
