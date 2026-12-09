#!/usr/bin/env python3
"""Canonical instruction-stream deduplication for Ili-Mindustry-schem.

Reuses `tools/msch_min.py` (`parse_base64`) from a checked-out snapshot of
`IliaryLS/Ili-Mindustry-schem` so binary TypeIO decoding stays identical to the
source index builder (`tools/build_index.py`).

Research-only helper under issue #31:
- Validates checkout HEAD, clean git worktree, decoder identity, and strict
  `index.json` schema/counts before publishing any queue or writing back.
- Matches ledger snapshots strictly by `(source.repository, source.path, source.blob_sha)`
  using Git blob SHA-1 (`sha1("blob <len>\\0" + raw_bytes)`).
- Emits three separated deterministic queues:
  1. `code-review-queue.jsonl`: first-pass static sampling queue deduplicated by
     `logic_hash` across snapshots whose `review.stage` is not yet sampled.
  2. `layout-integration-queue.jsonl`: per-deployment snapshot queue for entries
     whose `review.integration` is unassessed (same code with different layout/links
     never reuses deployment evidence).
  3. `revisit-queue.jsonl`: already-sampled snapshots with partial static/runtime
     coverage or pending performance/full-blueprint runtime dimensions.
- Binds `ledger_input_sha256`, `ledger_output_sha256` (`ledger_sha256`), and queue
  file digests/counts into `dedup-report.json` after any ledger writeback so
  committed bundles are immediately valid under consumer digest checks.
- Fail-closed: any validation or parse error writes an `"incomplete"` diagnostic
  report, blocks all queue publication and ledger writeback, and exits non-zero.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

HASH_ALGORITHM = "mlog-canon/v1"
DEFAULT_SCHEM_REPO = "IliaryLS/Ili-Mindustry-schem"
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")

CODE_REVIEWED_STAGES = frozenset({"reviewed", "verified", "accepted", "published"})
INTEGRATION_ASSESSED_STATES = frozenset({"reviewed", "verified", "passed", "assessed"})
COMPLETE_DIMENSION_STATES = frozenset({"complete", "verified", "passed", "accepted"})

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
    """Compute Git object SHA-1 (`blob <size>\\0<content>`)."""
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def is_within_root(candidate: Path, root: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def verify_checkout_state(
    schem_root: Path,
    schem_repo: str,
    expected_commit: str,
    require_git: bool,
) -> tuple[str | None, list[dict]]:
    """Verify git HEAD, clean working tree, and optional origin remote slug."""
    errors: list[dict] = []
    if not HEX40_RE.match(expected_commit):
        errors.append(
            {
                "code": "invalid_commit_sha",
                "message": f"--schem-commit must be a 40-char lowercase hex SHA, got: {expected_commit!r}",
            }
        )
        return None, errors

    if not schem_root.is_dir():
        errors.append(
            {
                "code": "missing_schem_root",
                "message": f"schem_root does not exist: {schem_root}",
            }
        )
        return None, errors

    git_dir = schem_root / ".git"
    if not git_dir.exists():
        if require_git:
            errors.append(
                {
                    "code": "missing_git_checkout",
                    "message": f"--verify-git-head set but {schem_root} has no .git directory",
                }
            )
        return None, errors

    head_proc = subprocess.run(
        ["git", "-C", str(schem_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if head_proc.returncode != 0:
        errors.append(
            {
                "code": "git_head_error",
                "message": f"failed to resolve git HEAD in {schem_root}: {head_proc.stderr.strip()}",
            }
        )
        return None, errors

    actual_head = head_proc.stdout.strip().lower()
    if actual_head != expected_commit:
        errors.append(
            {
                "code": "git_head_mismatch",
                "message": f"checkout HEAD mismatch: expected {expected_commit}, got {actual_head}",
            }
        )

    status_proc = subprocess.run(
        ["git", "-C", str(schem_root), "status", "--porcelain", "--untracked-files=all"],
        capture_output=True,
        text=True,
        check=False,
    )
    if status_proc.returncode != 0:
        errors.append(
            {
                "code": "git_status_error",
                "message": f"failed to check git status in {schem_root}: {status_proc.stderr.strip()}",
            }
        )
    elif status_proc.stdout.strip():
        dirty_preview = status_proc.stdout.strip().splitlines()[:10]
        errors.append(
            {
                "code": "dirty_schem_worktree",
                "message": "schem checkout has uncommitted or untracked changes",
                "sample": dirty_preview,
            }
        )

    remote_proc = subprocess.run(
        ["git", "-C", str(schem_root), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=False,
    )
    if remote_proc.returncode == 0:
        remote_url = remote_proc.stdout.strip()
        if schem_repo not in remote_url:
            errors.append(
                {
                    "code": "git_remote_mismatch",
                    "message": f"origin remote {remote_url!r} does not match expected repo {schem_repo!r}",
                }
            )

    return actual_head if not errors else None, errors


def load_pinned_decoder(
    schem_root: Path,
    expected_decoder_sha256: str | None = None,
) -> tuple[object | None, str | None, list[dict]]:
    """Load tools/msch_min.py strictly from schem_root/tools and verify its SHA-256."""
    errors: list[dict] = []
    tools_root = schem_root / "tools"
    decoder_path = tools_root / "msch_min.py"
    if not decoder_path.is_file():
        errors.append(
            {
                "code": "missing_decoder",
                "message": f"missing pinned decoder: {decoder_path}",
            }
        )
        return None, None, errors

    if not is_within_root(decoder_path, tools_root):
        errors.append(
            {
                "code": "decoder_path_escape",
                "message": f"decoder path escapes tools directory: {decoder_path}",
            }
        )
        return None, None, errors

    decoder_sha = sha256_bytes(decoder_path.read_bytes())
    if expected_decoder_sha256 is not None:
        norm_expected = expected_decoder_sha256.strip().lower()
        if not HEX64_RE.match(norm_expected):
            errors.append(
                {
                    "code": "invalid_expected_decoder_sha256",
                    "message": f"expected decoder SHA-256 must be 64-char hex, got {expected_decoder_sha256!r}",
                }
            )
            return None, decoder_sha, errors
        if decoder_sha != norm_expected:
            errors.append(
                {
                    "code": "decoder_sha256_mismatch",
                    "message": f"decoder SHA-256 mismatch: expected {norm_expected}, got {decoder_sha}",
                }
            )
            return None, decoder_sha, errors

    spec = importlib.util.spec_from_file_location("_pinned_msch_min", str(decoder_path.resolve()))
    if spec is None or spec.loader is None:
        errors.append(
            {
                "code": "decoder_load_error",
                "message": f"unable to create module spec for {decoder_path}",
            }
        )
        return None, decoder_sha, errors

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, "parse_base64", None)):
        errors.append(
            {
                "code": "decoder_missing_entrypoint",
                "message": f"{decoder_path} does not expose callable parse_base64",
            }
        )
        return None, decoder_sha, errors

    return module, decoder_sha, errors


def load_strict_index(
    schem_root: Path,
    allow_empty_corpus: bool = False,
) -> tuple[list[dict], list[dict]]:
    """Load and validate index.json without silent directory-scan fallback."""
    errors: list[dict] = []
    index_path = schem_root / "index.json"
    if not index_path.is_file():
        errors.append({"code": "missing_index", "message": f"missing index file: {index_path}"})
        return [], errors

    try:
        raw_index = json.loads(index_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        errors.append({"code": "malformed_index_json", "message": f"invalid index.json: {exc}"})
        return [], errors

    if not isinstance(raw_index, dict) or not isinstance(raw_index.get("blueprints"), list):
        errors.append(
            {
                "code": "invalid_index_schema",
                "message": "index.json must be a JSON object with a 'blueprints' list",
            }
        )
        return [], errors

    entries = raw_index["blueprints"]
    declared_count = raw_index.get("count")
    if declared_count is not None and declared_count != len(entries):
        errors.append(
            {
                "code": "index_count_mismatch",
                "message": f"index.json count={declared_count} does not match len(blueprints)={len(entries)}",
            }
        )

    if not entries and not allow_empty_corpus:
        errors.append(
            {
                "code": "empty_index_corpus",
                "message": "index.json contains 0 blueprints",
            }
        )
        return [], errors

    seen_slugs: set[str] = set()
    validated: list[dict] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            errors.append(
                {
                    "code": "invalid_index_entry",
                    "index": idx,
                    "message": "blueprint entry must be a JSON object",
                }
            )
            continue
        slug = entry.get("slug")
        if not isinstance(slug, str) or not SLUG_RE.match(slug):
            errors.append(
                {
                    "code": "invalid_blueprint_slug",
                    "index": idx,
                    "slug": slug,
                    "message": f"invalid or unsafe slug at index {idx}: {slug!r}",
                }
            )
            continue
        if slug in seen_slugs:
            errors.append(
                {
                    "code": "duplicate_index_slug",
                    "index": idx,
                    "slug": slug,
                    "message": f"duplicate slug in index.json: {slug}",
                }
            )
            continue
        seen_slugs.add(slug)
        validated.append(entry)

    return validated, errors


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


def pending_review_dimensions(row: dict) -> list[str]:
    review = row.get("review") or {}
    pending: list[str] = []
    for dim in ("static", "integration", "runtime", "performance", "full_blueprint_runtime"):
        val = str(review.get(dim) or "").strip()
        if val and val not in COMPLETE_DIMENSION_STATES:
            pending.append(f"{dim}:{val}")
    return pending


def atomic_write_bytes(target: Path, content: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def atomic_write_text(target: Path, content: str) -> None:
    atomic_write_bytes(target, content.encode("utf-8"))


def run_dedup(
    *,
    schem_root: Path,
    schem_repo: str,
    schem_commit: str,
    verify_git_head: bool,
    expected_decoder_sha256: str | None = None,
    allow_empty_corpus: bool = False,
    ledger_path: Path,
    out_report: Path,
    out_code_queue: Path,
    out_integration_queue: Path,
    out_revisit_queue: Path | None = None,
    update_ledger: bool,
) -> int:
    validation_errors: list[dict] = []
    parse_errors: list[dict] = []

    verified_head, checkout_errors = verify_checkout_state(
        schem_root, schem_repo, schem_commit, require_git=verify_git_head
    )
    validation_errors.extend(checkout_errors)

    msch_min, decoder_sha256, decoder_errors = load_pinned_decoder(
        schem_root, expected_decoder_sha256=expected_decoder_sha256
    )
    validation_errors.extend(decoder_errors)

    entries, index_errors = load_strict_index(schem_root, allow_empty_corpus=allow_empty_corpus)
    validation_errors.extend(index_errors)

    ledger_rows: list[dict] = []
    ledger_input_sha256: str | None = None
    ledger_by_source: dict[SourceKey, list[dict]] = defaultdict(list)
    ledger_by_id: dict[str, list[dict]] = defaultdict(list)

    if ledger_path.is_file():
        ledger_bytes = ledger_path.read_bytes()
        ledger_input_sha256 = sha256_bytes(ledger_bytes)
        try:
            for line_no, line in enumerate(ledger_bytes.decode("utf-8").splitlines(), start=1):
                if not line.strip():
                    continue
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError(f"line {line_no} is not a JSON object")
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
        except Exception as exc:  # noqa: BLE001
            validation_errors.append(
                {
                    "code": "malformed_ledger_jsonl",
                    "message": f"failed to parse ledger {ledger_path}: {exc}",
                }
            )

    by_logic_hash: dict[str, list[dict]] = defaultdict(list)
    by_proc_hash: dict[str, list[dict]] = defaultdict(list)
    decoded_by_source: dict[SourceKey, dict] = {}
    skipped_non_logic = 0

    blueprints_root = schem_root / "blueprints"
    sorted_entries = sorted(entries, key=lambda e: str(e["slug"]))

    if msch_min is not None and not checkout_errors:
        for entry in sorted_entries:
            bp_id = str(entry["slug"])
            rel_path = f"blueprints/{bp_id}/blueprint.txt"
            bp_file = blueprints_root / bp_id / "blueprint.txt"

            if not is_within_root(bp_file, blueprints_root):
                validation_errors.append(
                    {
                        "code": "blueprint_path_escape",
                        "blueprint_id": bp_id,
                        "path": rel_path,
                        "message": f"blueprint path escapes blueprints directory: {bp_file}",
                    }
                )
                continue

            if not bp_file.is_file():
                parse_errors.append(
                    {
                        "blueprint_id": bp_id,
                        "path": rel_path,
                        "error": "missing blueprint.txt",
                    }
                )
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
            decoded_raw_lines = sum(len(blk.get("lines") or []) for blk in logic_blocks)

            expected_blocks = entry.get("logic_blocks")
            if isinstance(expected_blocks, int) and expected_blocks != len(logic_blocks):
                validation_errors.append(
                    {
                        "code": "index_logic_blocks_mismatch",
                        "blueprint_id": bp_id,
                        "path": rel_path,
                        "index_logic_blocks": expected_blocks,
                        "decoded_logic_blocks": len(logic_blocks),
                    }
                )
            expected_lines = entry.get("logic_lines")
            if isinstance(expected_lines, int) and expected_lines != decoded_raw_lines:
                validation_errors.append(
                    {
                        "code": "index_logic_lines_mismatch",
                        "blueprint_id": bp_id,
                        "path": rel_path,
                        "index_logic_lines": expected_lines,
                        "decoded_logic_lines": decoded_raw_lines,
                    }
                )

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
                    "runtime_version": r.get("runtime_version"),
                }
                for r in same_slug_rows
                if (
                    str((r.get("source") or {}).get("repository") or "").strip(),
                    str((r.get("source") or {}).get("path") or "").strip(),
                    str((r.get("source") or {}).get("blob_sha") or "").strip().lower(),
                )
                != source_key
            ]

            pending_dims = sorted(
                {dim for r in matched_rows for dim in pending_review_dimensions(r)}
            )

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
                "pending_dimensions": pending_dims,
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

    is_complete = len(validation_errors) == 0 and len(parse_errors) == 0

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

    # Fail-closed: never publish queues or modify ledger when incomplete
    if not is_complete:
        report = {
            "schema": "blueprint-dedup-report/v1",
            "status": "incomplete",
            "queues_published": False,
            "hash_algorithm": HASH_ALGORITHM,
            "decoder_sha256": decoder_sha256,
            "source_repository": schem_repo,
            "source_commit": schem_commit,
            "verified_checkout_head": verified_head,
            "ledger_path": str(ledger_path),
            "ledger_input_sha256": ledger_input_sha256,
            "ledger_output_sha256": ledger_input_sha256,
            "ledger_sha256": ledger_input_sha256,
            "ledger_writeback_status": "blocked_incomplete",
            "coverage_disclaimer": (
                "Run failed validation or parsing; queues were not published and the ledger was not modified. "
                "Do not consume stale prior queue files."
            ),
            "summary": {
                "index_entries": len(entries),
                "skipped_non_logic": skipped_non_logic,
                "parsed_logic_blueprints": len(decoded_by_source),
                "unique_logic_hashes": len(by_logic_hash),
                "validation_errors": len(validation_errors),
                "parse_errors": len(parse_errors),
            },
            "validation_errors": validation_errors,
            "parse_errors": parse_errors,
            "unmatched_ledger_records": unmatched_ledger_records,
        }
        atomic_write_text(out_report, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(
            f"status=incomplete validation_errors={len(validation_errors)} "
            f"parse_errors={len(parse_errors)} queues_published=false"
        )
        return 1

    # Complete run: perform exact-source ledger writeback first so the final committed
    # ledger digest can be bound into both the report and all emitted queue files.
    updated_ledger_count = 0
    if not update_ledger:
        ledger_writeback_status = "skipped_flag_off"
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

        if updated_ledger_count > 0:
            new_ledger_text = "\n".join(json.dumps(r, ensure_ascii=False) for r in ledger_rows) + "\n"
            atomic_write_text(ledger_path, new_ledger_text)
            ledger_writeback_status = "updated"
        else:
            ledger_writeback_status = "unchanged"

    ledger_output_sha256: str | None = (
        sha256_bytes(ledger_path.read_bytes()) if ledger_path.is_file() else None
    )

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

    # Queue 1: First-pass static code-review sampling queue (deduplicated by logic_hash;
    # skips clusters where an exact-blob member already has a sampled/reviewed stage).
    code_review_queue: list[dict] = []
    for lh, grp in by_logic_hash.items():
        if any(m["code_reviewed"] for m in grp):
            continue
        ordered_members = sorted(grp, key=lambda m: (m["blocked"], m["blueprint_id"]))
        rep = ordered_members[0]
        code_review_queue.append(
            {
                "queue_type": "code_review",
                "queue_scope": "first_pass_sampling",
                "source_repository": schem_repo,
                "source_commit": schem_commit,
                "ledger_sha256": ledger_output_sha256,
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

    # Queue 2: Per-deployment layout/link integration queue (same logic_hash with
    # different layout/links cannot reuse deployment evidence).
    layout_integration_queue: list[dict] = []
    for lh, grp in by_logic_hash.items():
        reviewed_siblings = sorted(
            [
                {
                    "blueprint_id": m["blueprint_id"],
                    "source": m["source"],
                    "logic_hash": lh,
                    "logic_hash_version": HASH_ALGORITHM,
                    "matched_ledger_sequences": m["matched_ledger_sequences"],
                    "pending_dimensions": m["pending_dimensions"],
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
                    "queue_scope": "per_deployment_layout",
                    "source_repository": schem_repo,
                    "source_commit": schem_commit,
                    "ledger_sha256": ledger_output_sha256,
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

    # Queue 3: Revisit / depth-expansion queue for already-sampled snapshots whose
    # static, runtime, performance, or full-blueprint dimensions remain partial/pending/blocked.
    revisit_queue: list[dict] = []
    for m in decoded_by_source.values():
        if not m["code_reviewed"] or not m["pending_dimensions"]:
            continue
        revisit_queue.append(
            {
                "queue_type": "revisit_dimensions",
                "queue_scope": "sampled_incomplete_dimensions",
                "source_repository": schem_repo,
                "source_commit": schem_commit,
                "ledger_sha256": ledger_output_sha256,
                "logic_hash": m["logic_hash"],
                "logic_hash_version": HASH_ALGORITHM,
                "blueprint_id": m["blueprint_id"],
                "name": m["name"],
                "source": m["source"],
                "processor_count": m["processor_count"],
                "instruction_count": m["instruction_count"],
                "blocked": m["blocked"],
                "pending_dimensions": m["pending_dimensions"],
                "matched_ledger_sequences": m["matched_ledger_sequences"],
            }
        )
    revisit_queue.sort(key=lambda x: (-x["instruction_count"], x["blueprint_id"], x["logic_hash"]))

    code_q_bytes = (
        "\n".join(json.dumps(item, ensure_ascii=False) for item in code_review_queue)
        + ("\n" if code_review_queue else "")
    ).encode("utf-8")
    integ_q_bytes = (
        "\n".join(json.dumps(item, ensure_ascii=False) for item in layout_integration_queue)
        + ("\n" if layout_integration_queue else "")
    ).encode("utf-8")

    atomic_write_bytes(out_code_queue, code_q_bytes)
    atomic_write_bytes(out_integration_queue, integ_q_bytes)

    artifacts: dict[str, dict] = {
        "code_review_queue": {
            "path": str(out_code_queue),
            "sha256": sha256_bytes(code_q_bytes),
            "count": len(code_review_queue),
        },
        "layout_integration_queue": {
            "path": str(out_integration_queue),
            "sha256": sha256_bytes(integ_q_bytes),
            "count": len(layout_integration_queue),
        },
    }

    if out_revisit_queue is not None:
        revisit_q_bytes = (
            "\n".join(json.dumps(item, ensure_ascii=False) for item in revisit_queue)
            + ("\n" if revisit_queue else "")
        ).encode("utf-8")
        atomic_write_bytes(out_revisit_queue, revisit_q_bytes)
        artifacts["revisit_queue"] = {
            "path": str(out_revisit_queue),
            "sha256": sha256_bytes(revisit_q_bytes),
            "count": len(revisit_queue),
        }

    report = {
        "schema": "blueprint-dedup-report/v1",
        "status": "complete",
        "queues_published": True,
        "hash_algorithm": HASH_ALGORITHM,
        "decoder_sha256": decoder_sha256,
        "source_repository": schem_repo,
        "source_commit": schem_commit,
        "verified_checkout_head": verified_head,
        "ledger_path": str(ledger_path),
        "ledger_input_sha256": ledger_input_sha256,
        "ledger_output_sha256": ledger_output_sha256,
        "ledger_sha256": ledger_output_sha256,
        "ledger_writeback_status": ledger_writeback_status,
        "artifacts": artifacts,
        "coverage_disclaimer": (
            "code_review_queue is a first-pass sampling queue excluding snapshots whose exact "
            "(repository, path, blob_sha) already reached stage reviewed/verified/accepted/published "
            "(including partial static reviews). Unchanged blobs across commits may reuse source-bound "
            "static facts; layout/link integration, runtime, and performance remain per-deployment and "
            "are tracked separately in layout_integration_queue and revisit_queue."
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
            "revisit_queue_count": len(revisit_queue),
            "ledger_rows_loaded": len(ledger_rows),
            "ledger_exact_source_matches": len(ledger_rows) - len(unmatched_ledger_records),
            "ledger_unmatched_historical_or_absent": len(unmatched_ledger_records),
            "ledger_logic_hash_updated": updated_ledger_count,
            "validation_errors": 0,
            "parse_errors": 0,
        },
        "duplicate_clusters": duplicate_clusters,
        "shared_processor_modules": shared_modules,
        "unmatched_ledger_records": unmatched_ledger_records,
        "validation_errors": [],
        "parse_errors": [],
    }
    atomic_write_text(out_report, json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    print(
        f"status=complete parsed={len(decoded_by_source)} "
        f"unique={len(by_logic_hash)} code_queue={len(code_review_queue)} "
        f"integration_queue={len(layout_integration_queue)} revisit_queue={len(revisit_queue)}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schem-root", type=Path, required=True)
    parser.add_argument("--schem-repo", default=DEFAULT_SCHEM_REPO)
    parser.add_argument("--schem-commit", required=True)
    parser.add_argument(
        "--verify-git-head",
        action="store_true",
        help="Require --schem-root to be a clean git checkout whose HEAD equals --schem-commit.",
    )
    parser.add_argument(
        "--expected-decoder-sha256",
        default=None,
        help="Optional 64-hex SHA-256 pin for tools/msch_min.py.",
    )
    parser.add_argument(
        "--allow-empty-corpus",
        action="store_true",
        help="Allow an empty index.json blueprints list (disabled by default).",
    )
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--out-report", type=Path, required=True)
    parser.add_argument("--out-code-queue", type=Path, required=True)
    parser.add_argument("--out-integration-queue", type=Path, required=True)
    parser.add_argument(
        "--out-revisit-queue",
        type=Path,
        default=None,
        help="Optional output path for sampled snapshots with incomplete review dimensions.",
    )
    parser.add_argument(
        "--update-ledger",
        action="store_true",
        help="Backfill logic_hash and logic_hash_version on exact (repository, path, blob_sha) matches.",
    )
    args = parser.parse_args()

    return run_dedup(
        schem_root=args.schem_root,
        schem_repo=args.schem_repo,
        schem_commit=args.schem_commit.strip().lower(),
        verify_git_head=args.verify_git_head,
        expected_decoder_sha256=args.expected_decoder_sha256,
        allow_empty_corpus=args.allow_empty_corpus,
        ledger_path=args.ledger,
        out_report=args.out_report,
        out_code_queue=args.out_code_queue,
        out_integration_queue=args.out_integration_queue,
        out_revisit_queue=args.out_revisit_queue,
        update_ledger=args.update_ledger,
    )


if __name__ == "__main__":
    raise SystemExit(main())
