#!/usr/bin/env python3
"""Regression tests for research/tools/dedup_blueprints.py (Refs #31, #45)."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dedup_blueprints as mod  # noqa: E402

COMMIT_V1 = "1111111111111111111111111111111111111111"
COMMIT_V2 = "2222222222222222222222222222222222222222"
REPO = "IliaryLS/Ili-Mindustry-schem"


def _encode_logic(lines: list[str], links: list[tuple[str, int, int]] | None = None) -> bytes:
    code = "\n".join(lines).encode("utf-8")
    buf = bytearray([1])
    buf += struct.pack(">i", len(code)) + code
    links = links or []
    buf += struct.pack(">i", len(links))
    for name, lx, ly in links:
        nb = name.encode("utf-8")
        buf += struct.pack(">H", len(nb)) + nb + struct.pack(">hh", lx, ly)
    return zlib.compress(bytes(buf), 9)


def _make_msch_b64(lines: list[str], links: list[tuple[str, int, int]] | None = None) -> str:
    body = bytearray()
    body += struct.pack(">hh", 4, 4)
    body.append(0)  # 0 tags
    block_name = b"micro-processor"
    body.append(1)  # 1 block type
    body += struct.pack(">H", len(block_name)) + block_name
    body += struct.pack(">i", 1)  # 1 tile
    body.append(0)  # block idx 0
    body += struct.pack(">i", (1 << 16) | 1)
    payload = _encode_logic(lines, links)
    body.append(14)  # byte[]
    body += struct.pack(">i", len(payload)) + payload
    body.append(0)  # rot 0
    raw = b"msch\x01" + zlib.compress(bytes(body), 9)
    return base64.b64encode(raw).decode("ascii")


def _write_minimal_schem_repo(root: Path, blueprints: dict[str, tuple[str, str]]) -> dict[str, str]:
    """Create a fake Ili-Mindustry-schem tree with tools/msch_min.py, index.json, and blueprints."""
    tools = root / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    # Minimal msch_min.parse_base64 compatible with the real repository contract
    (tools / "msch_min.py").write_text(
        '''import base64, struct, zlib
class MschError(Exception): pass
def parse_base64(text):
    raw = base64.b64decode("".join(text.split()))
    if raw[:4] != b"msch": raise MschError("bad magic")
    data = zlib.decompress(raw[5:])
    pos = 4
    tag_cnt = data[pos]; pos += 1
    for _ in range(tag_cnt):
        for _ in range(2):
            l = struct.unpack(">H", data[pos:pos+2])[0]; pos += 2 + l
    names_cnt = data[pos]; pos += 1
    names = []
    for _ in range(names_cnt):
        l = struct.unpack(">H", data[pos:pos+2])[0]; pos += 2
        names.append(data[pos:pos+l].decode("utf-8")); pos += l
    total = struct.unpack(">i", data[pos:pos+4])[0]; pos += 4
    logic = []
    for _ in range(total):
        bidx = data[pos]; pos += 1
        packed = struct.unpack(">i", data[pos:pos+4])[0]; pos += 4
        tag = data[pos]; pos += 1
        if tag == 14:
            plen = struct.unpack(">i", data[pos:pos+4])[0]; pos += 4
            pbytes = data[pos:pos+plen]; pos += plen
            raw_p = zlib.decompress(pbytes)
            ver = raw_p[0]
            clen = struct.unpack(">i", raw_p[1:5])[0]
            code = raw_p[5:5+clen].decode("utf-8")
            lcnt = struct.unpack(">i", raw_p[5+clen:9+clen])[0]
            lpos = 9 + clen
            links = []
            for _ in range(lcnt):
                nl = struct.unpack(">H", raw_p[lpos:lpos+2])[0]; lpos += 2
                nm = raw_p[lpos:lpos+nl].decode("utf-8"); lpos += nl
                lx, ly = struct.unpack(">hh", raw_p[lpos:lpos+4]); lpos += 4
                links.append((nm, lx, ly))
            lines = [ln for ln in code.split("\\n") if ln.strip()]
            logic.append({"x": packed >> 16, "y": packed & 0xFFFF, "block": names[bidx],
                          "version": ver, "lines": lines, "links": links})
        pos += 1
    return {"width": 4, "height": 4, "tags": {}, "tiles": [], "logic": logic}
''',
        encoding="utf-8",
    )

    index_items = []
    blob_shas: dict[str, str] = {}
    for slug, (name, b64_text) in blueprints.items():
        bp_dir = root / "blueprints" / slug
        bp_dir.mkdir(parents=True, exist_ok=True)
        bp_file = bp_dir / "blueprint.txt"
        raw_bytes = (b64_text + "\n").encode("utf-8")
        bp_file.write_bytes(raw_bytes)
        blob_shas[slug] = hashlib.sha1(f"blob {len(raw_bytes)}\0".encode("ascii") + raw_bytes).hexdigest()
        index_items.append({"slug": slug, "name": name})

    (root / "index.json").write_text(json.dumps({"blueprints": index_items}), encoding="utf-8")
    return blob_shas


class DedupBlueprintsTests(unittest.TestCase):
    def test_exact_source_match_snapshot_history_and_dual_queues(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            schem_root = tmp / "schem"

            b64_changed = _make_msch_b64(["print \"v2\"", "printflush message1"])
            b64_shared_a = _make_msch_b64(["ubind @poly", "ucontrol stop 0 0 0 0 0"], [("switch1", 2, 1)])
            b64_shared_b = _make_msch_b64(["ubind @poly", "ucontrol stop 0 0 0 0 0"], [("switch1", 3, 2)])
            b64_raw_only = _make_msch_b64(["set x 1", "op add x x 1"])

            blobs = _write_minimal_schem_repo(
                schem_root,
                {
                    "bp-changed": ("Changed Blueprint", b64_changed),
                    "bp-poly-a": ("Poly Layout A", b64_shared_a),
                    "bp-poly-b": ("Poly Layout B", b64_shared_b),
                    "bp-raw": ("Raw Stage Blueprint", b64_raw_only),
                },
            )

            old_blob = "0" * 40
            absent_blob = "9" * 40
            ledger_path = tmp / "audit-ledger.jsonl"
            initial_rows = [
                # 1. Historical snapshot of bp-changed (different blob_sha -> must NOT be overwritten;
                #    new blob must reenter both queues!)
                {
                    "schema": "blueprint-audit-ledger/v0",
                    "sequence": 1,
                    "blueprint_id": "bp-changed",
                    "name": "Changed Blueprint",
                    "source": {
                        "repository": REPO,
                        "commit": COMMIT_V1,
                        "path": "blueprints/bp-changed/blueprint.txt",
                        "blob_sha": old_blob,
                    },
                    "logic_hash": None,
                    "review": {"stage": "reviewed", "integration": "reviewed", "runtime": "partial"},
                },
                # 2. Historical snapshot of bp-poly-a (old blob) + current matching snapshot of bp-poly-a
                {
                    "schema": "blueprint-audit-ledger/v0",
                    "sequence": 2,
                    "blueprint_id": "bp-poly-a",
                    "name": "Poly Layout A",
                    "source": {
                        "repository": REPO,
                        "commit": COMMIT_V1,
                        "path": "blueprints/bp-poly-a/blueprint.txt",
                        "blob_sha": old_blob,
                    },
                    "logic_hash": None,
                    "review": {"stage": "reviewed", "integration": "partial_or_not_assessed", "runtime": "blocked"},
                },
                {
                    "schema": "blueprint-audit-ledger/v0",
                    "sequence": 3,
                    "blueprint_id": "bp-poly-a",
                    "name": "Poly Layout A",
                    "source": {
                        "repository": REPO,
                        "commit": COMMIT_V2,
                        "path": "blueprints/bp-poly-a/blueprint.txt",
                        "blob_sha": blobs["bp-poly-a"],
                    },
                    "logic_hash": None,
                    "review": {"stage": "reviewed", "integration": "partial_or_not_assessed", "runtime": "blocked"},
                },
                # 3. Raw/unreviewed stage record for bp-raw -> must stay in code-review queue
                {
                    "schema": "blueprint-audit-ledger/v0",
                    "sequence": 4,
                    "blueprint_id": "bp-raw",
                    "name": "Raw Stage Blueprint",
                    "source": {
                        "repository": REPO,
                        "commit": COMMIT_V2,
                        "path": "blueprints/bp-raw/blueprint.txt",
                        "blob_sha": blobs["bp-raw"],
                    },
                    "logic_hash": None,
                    "review": {"stage": "raw", "integration": "pending", "runtime": "pending"},
                },
                # 4. Absent record not in checkout -> must remain untouched
                {
                    "schema": "blueprint-audit-ledger/v0",
                    "sequence": 5,
                    "blueprint_id": "bp-absent",
                    "name": "Absent Blueprint",
                    "source": {
                        "repository": REPO,
                        "commit": COMMIT_V1,
                        "path": "blueprints/bp-absent/blueprint.txt",
                        "blob_sha": absent_blob,
                    },
                    "logic_hash": None,
                    "review": {"stage": "reviewed", "integration": "pending", "runtime": "pending"},
                },
            ]
            ledger_path.write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in initial_rows) + "\n",
                encoding="utf-8",
            )

            report_path = tmp / "dedup-report.json"
            code_q_path = tmp / "code-review-queue.jsonl"
            integ_q_path = tmp / "layout-integration-queue.jsonl"

            rc = mod.run_dedup(
                schem_root=schem_root,
                schem_repo=REPO,
                schem_commit=COMMIT_V2,
                verify_git_head=False,
                ledger_path=ledger_path,
                out_report=report_path,
                out_code_queue=code_q_path,
                out_integration_queue=integ_q_path,
                update_ledger=True,
            )
            self.assertEqual(rc, 0)

            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "complete")
            self.assertTrue(report["queues_published"])
            self.assertEqual(report["ledger_writeback_status"], "updated")
            self.assertEqual(report["summary"]["ledger_exact_source_matches"], 2)  # seq 3 and seq 4
            self.assertEqual(report["summary"]["ledger_unmatched_historical_or_absent"], 3)  # seq 1, 2, 5
            self.assertEqual(report["summary"]["ledger_logic_hash_updated"], 2)

            # Verify ledger preservation: only seq 3 and seq 4 got logic_hash; seq 1, 2, 5 stayed None
            updated_rows = [json.loads(ln) for ln in ledger_path.read_text(encoding="utf-8").splitlines()]
            by_seq = {r["sequence"]: r for r in updated_rows}
            self.assertIsNone(by_seq[1]["logic_hash"])
            self.assertIsNone(by_seq[2]["logic_hash"])
            self.assertIsNotNone(by_seq[3]["logic_hash"])
            self.assertEqual(by_seq[3]["logic_hash_version"], "mlog-canon/v1")
            self.assertIsNotNone(by_seq[4]["logic_hash"])
            self.assertIsNone(by_seq[5]["logic_hash"])

            # Code-review queue:
            # - bp-poly-a & bp-poly-b share logic_hash and seq 3 is stage="reviewed" -> excluded from code queue
            # - bp-changed has a NEW blob -> reenters code queue with historical_slug_snapshots preserved
            # - bp-raw has stage="raw" -> stays in code queue
            code_q = [json.loads(ln) for ln in code_q_path.read_text(encoding="utf-8").splitlines()]
            code_ids = [item["blueprint_id"] for item in code_q]
            self.assertEqual(set(code_ids), {"bp-changed", "bp-raw"})
            changed_item = next(i for i in code_q if i["blueprint_id"] == "bp-changed")
            self.assertEqual(len(changed_item["historical_slug_snapshots"]), 1)
            self.assertEqual(changed_item["historical_slug_snapshots"][0]["blob_sha"], old_blob)

            # Layout-integration queue:
            # - ALL 4 snapshots lack assessed integration (including bp-poly-b AND bp-poly-a!)
            integ_q = [json.loads(ln) for ln in integ_q_path.read_text(encoding="utf-8").splitlines()]
            integ_ids = [item["blueprint_id"] for item in integ_q]
            self.assertEqual(set(integ_ids), {"bp-changed", "bp-poly-a", "bp-poly-b", "bp-raw"})
            poly_b_item = next(i for i in integ_q if i["blueprint_id"] == "bp-poly-b")
            self.assertTrue(poly_b_item["static_code_evidence_available"])
            self.assertEqual(poly_b_item["code_reviewed_siblings"][0]["blueprint_id"], "bp-poly-a")

    def test_parse_error_blocks_queue_publication_and_ledger_writeback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            schem_root = tmp / "schem"
            valid_b64 = _make_msch_b64(["print 1"])
            blobs = _write_minimal_schem_repo(
                schem_root,
                {
                    "bp-ok": ("Valid", valid_b64),
                    "bp-bad": ("Corrupt", "not-valid-base64!!!"),
                },
            )

            ledger_path = tmp / "audit-ledger.jsonl"
            original_ledger = (
                json.dumps(
                    {
                        "schema": "blueprint-audit-ledger/v0",
                        "sequence": 1,
                        "blueprint_id": "bp-ok",
                        "source": {
                            "repository": REPO,
                            "commit": COMMIT_V1,
                            "path": "blueprints/bp-ok/blueprint.txt",
                            "blob_sha": blobs["bp-ok"],
                        },
                        "logic_hash": None,
                        "review": {"stage": "reviewed", "integration": "pending"},
                    }
                )
                + "\n"
            )
            ledger_path.write_text(original_ledger, encoding="utf-8")

            report_path = tmp / "dedup-report.json"
            code_q_path = tmp / "code-review-queue.jsonl"
            integ_q_path = tmp / "layout-integration-queue.jsonl"
            code_q_path.write_text("SENTINEL_CODE_QUEUE\n", encoding="utf-8")
            integ_q_path.write_text("SENTINEL_INTEG_QUEUE\n", encoding="utf-8")

            rc = mod.run_dedup(
                schem_root=schem_root,
                schem_repo=REPO,
                schem_commit=COMMIT_V1,
                verify_git_head=False,
                ledger_path=ledger_path,
                out_report=report_path,
                out_code_queue=code_q_path,
                out_integration_queue=integ_q_path,
                update_ledger=True,
            )
            self.assertEqual(rc, 1)

            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "incomplete")
            self.assertFalse(report["queues_published"])
            self.assertEqual(report["ledger_writeback_status"], "blocked_incomplete_parse")
            self.assertEqual(len(report["parse_errors"]), 1)
            self.assertEqual(report["parse_errors"][0]["blueprint_id"], "bp-bad")

            # Existing ledger and sentinel queues must remain untouched
            self.assertEqual(ledger_path.read_text(encoding="utf-8"), original_ledger)
            self.assertEqual(code_q_path.read_text(encoding="utf-8"), "SENTINEL_CODE_QUEUE\n")
            self.assertEqual(integ_q_path.read_text(encoding="utf-8"), "SENTINEL_INTEG_QUEUE\n")

    def test_verify_git_head_and_determinism(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            schem_root = tmp / "schem"
            b64 = _make_msch_b64(["set a 1", "set b 2"])
            _write_minimal_schem_repo(schem_root, {"bp-one": ("One", b64)})

            subprocess.run(["git", "init", "-q"], cwd=schem_root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=schem_root, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=schem_root, check=True)
            subprocess.run(["git", "add", "."], cwd=schem_root, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=schem_root, check=True)
            actual_head = subprocess.run(
                ["git", "-C", str(schem_root), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()

            # Mismatched commit SHA must raise
            with self.assertRaises(RuntimeError):
                mod.run_dedup(
                    schem_root=schem_root,
                    schem_repo=REPO,
                    schem_commit=COMMIT_V1,
                    verify_git_head=True,
                    ledger_path=tmp / "missing-ledger.jsonl",
                    out_report=tmp / "r1.json",
                    out_code_queue=tmp / "c1.jsonl",
                    out_integration_queue=tmp / "i1.jsonl",
                    update_ledger=False,
                )

            # Two runs with matching HEAD must produce byte-identical outputs
            for idx in (1, 2):
                rc = mod.run_dedup(
                    schem_root=schem_root,
                    schem_repo=REPO,
                    schem_commit=actual_head,
                    verify_git_head=True,
                    ledger_path=tmp / "missing-ledger.jsonl",
                    out_report=tmp / f"r{idx}.json",
                    out_code_queue=tmp / f"c{idx}.jsonl",
                    out_integration_queue=tmp / f"i{idx}.jsonl",
                    update_ledger=False,
                )
                self.assertEqual(rc, 0)

            self.assertEqual((tmp / "r1.json").read_bytes(), (tmp / "r2.json").read_bytes())
            self.assertEqual((tmp / "c1.jsonl").read_bytes(), (tmp / "c2.jsonl").read_bytes())
            self.assertEqual((tmp / "i1.jsonl").read_bytes(), (tmp / "i2.jsonl").read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
