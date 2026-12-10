#!/usr/bin/env python3
"""Rerun the KVA-001/002 Mlogsim probes and assert their recorded semantics."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


PROBE_DIR = Path(__file__).resolve().parent
AUDIT_DIR = PROBE_DIR.parent
ROOT = AUDIT_DIR.parents[2]
SIM = ROOT / "tools" / "mlogsim.py"


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run_probe(name: str, ticks: int, processor: str, java: str, jar: str,
              scratch: Path, marker_preview: bool = False,
              extra_args: list[str] | None = None) -> dict:
    source = PROBE_DIR / name
    command = [
        sys.executable, str(SIM), str(source), "--java", java, "--jar", jar,
        "--ticks", str(ticks), "--processor", processor, "--json",
    ]
    if marker_preview:
        command.extend(["--marker-preview", str(scratch / f"{source.stem}.png")])
    if extra_args:
        command.extend(extra_args)

    env = os.environ.copy()
    env["MLOG_SIM_BASEDIR"] = str(scratch / f"{source.stem}-sim")
    result = subprocess.run(command, cwd=ROOT, env=env, text=True,
                            capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(
            f"{name} exited {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    try:
        records = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{name} did not emit JSON: {exc}\n{result.stdout}\n{result.stderr}") from exc
    check(isinstance(records, list) and len(records) == 1,
          f"{name}: expected exactly one result record")
    record = records[0]
    check(record.get("executed") is True, f"{name}: Mlog did not execute")
    check(not record.get("skipped"), f"{name}: unexpected skipped instructions: {record.get('skipped')}")
    return record


def run_death_probe(java: str, jar: str, scratch: Path) -> dict:
    source = (AUDIT_DIR.parent / "2026-12-v1607-unit-semantics" /
              "probes" / "run-unit-death-probe.py")
    command = [sys.executable, str(source), "--java", java, "--jar", jar]
    env = os.environ.copy()
    env["MLOG_SIM_BASEDIR"] = str(scratch / "unit-death-sim")
    result = subprocess.run(command, cwd=ROOT, env=env, text=True,
                            capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(
            f"unit-death-retained-reference exited {result.returncode}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    try:
        record = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"unit-death probe did not emit JSON: {exc}\n{result.stdout}\n{result.stderr}") from exc
    check(isinstance(record, dict) and record.get("executed") is True,
          "unit-death probe did not return one executed result")
    check(not record.get("skipped"), "unit-death probe had skipped instructions")
    return record


def markers_by_id(record: dict) -> dict[int, dict]:
    preview = record.get("marker_preview")
    check(isinstance(preview, dict), "marker run did not return marker state")
    markers = preview.get("markers")
    check(isinstance(markers, list), "marker state has no marker list")
    return {int(marker["id"]): marker for marker in markers}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--java", default="/usr/bin/java")
    parser.add_argument("--jar", required=True, help="official Mindustry v160.7 server-release.jar")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="mlogent-kva-runtime-") as temp:
        scratch = Path(temp)

        draw = run_probe("headless-draw.mlog", 5, "micro", args.java, args.jar, scratch)
        check(draw.get("processor_block") == "micro-processor",
              "KVA-001 fixture changed processor type; review its scope")
        check(draw.get("text") == "AB",
              f"KVA-001 expected draw print to leave AB buffered, got {draw.get('text')!r}")
        print("PASS KVA-001 headless draw-print buffer behavior (micro-processor)")

        lifecycle = run_probe("marker-lifecycle.mlog", 15, "world", args.java, args.jar,
                              scratch, marker_preview=True)
        check(lifecycle.get("processor_block") == "world-processor",
              "KVA-002 lifecycle fixture changed processor type; review its scope")
        state = markers_by_id(lifecycle)
        check(state[7].get("type") == "text" and state[7].get("pos") == [8, 9],
              "KVA-002 replace=false should preserve marker 7")
        check(state[8].get("type") == "shape" and state[8].get("pos") == [30, 30],
              "KVA-002 replace=true should replace marker 8")
        check(state[9].get("text") == "C", "KVA-002 TextMarker flush should replace text with C")
        check(state[11].get("text") == "M", "KVA-002 absent-marker flush should preserve buffer M")
        check(state[12].get("type") == "line" and state[12].get("pos") == [40, 41],
              "KVA-002 remove/recreate should leave marker 12 as line")
        print("PASS KVA-002 marker replacement, removal, missing-target and TextMarker cases")

        consumers = run_probe("marker-text-consumers.mlog", 15, "world", args.java, args.jar,
                              scratch, marker_preview=True)
        check(consumers.get("processor_block") == "world-processor",
              "KVA-002 text-consumer fixture changed processor type; review its scope")
        state = markers_by_id(consumers)
        check(state[100].get("type") == "shape", "KVA-002 marker 100 should be a ShapeMarker")
        check(state[101].get("type") == "text" and state[101].get("text") == "",
              "KVA-002 ShapeMarker flush should consume text without displaying it")
        check(state[102].get("type") == "text" and state[102].get("text") == "kept at text",
              "KVA-002 TextMarker control should receive and display the pending text")
        print("PASS KVA-002 ShapeMarker consumes flushText buffer; TextMarker receives it")

        unit_audit = AUDIT_DIR.parent / "2026-12-v1607-unit-semantics" / "probes"
        coordinates = run_probe(
            str(unit_audit / "unit-coordinate-units.mlog"), 370, "micro", args.java, args.jar,
            scratch, extra_args=["--units", "flare:1", "--unit-pos", "6,4",
                                 "--core-items", "copper:400"],
        )
        values = coordinates.get("vars", {})
        number = lambda key: float(values[key])
        check(number("x_start") % 1 != 0 and number("y_start") % 1 != 0,
              "KVA-004 expected continuous sensed world positions in tile-scale units")
        check(values.get("at_destination") == "1" and number("speed_start") == 20.25,
              "KVA-004 expected a successful tile-scale move and v160.7 flare speed scalar")
        velocity = (number("vx_final") ** 2 + number("vy_final") ** 2) ** 0.5
        check(velocity < number("speed_final"),
              "KVA-004 expected final instantaneous velocity to differ from @speed")
        print("PASS KVA-004 tile-scale positions/control and distinct @speed versus velocity")

        lifecycle = run_probe(
            str(unit_audit / "unit-control-lifecycle.mlog"), 30, "micro", args.java, args.jar,
            scratch, extra_args=["--units", "flare:1", "--unit-pos", "6,4",
                                 "--core-items", "copper:400"],
        )
        values = lifecycle.get("vars", {})
        check(values.get("set_write_ignored") == "1" and
              values.get("same_reference_after_unbind") == "1",
              "KVA-005 expected @unit assignment to remain read-only and unbind to retain reference")
        check(values.get("type_after_unbind") == "flare" and
              values.get("controlled_after_unbind") == "0" and
              values.get("controlled_after_recontrol") == "1",
              "KVA-005 expected unbind to release control while a later command retakes it")
        check(values.get("flag_written") == "-12.75" and
              values.get("flag_after_unbind") == "-12.75" and
              values.get("flag_after_recontrol") == "-12.75",
              "KVA-007 expected the fractional unit flag to survive unbind and recontrol")
        print("PASS KVA-005 retained @unit reference, unbind/recontrol lifecycle")
        print("PASS KVA-007 fractional unit flag assignment and retention")

        rotation = run_probe(
            str(unit_audit / "unit-ubind-rotation.mlog"), 20, "micro", args.java, args.jar,
            scratch, extra_args=["--units", "flare:2", "--unit-pos", "6,4",
                                 "--core-items", "copper:400"],
        )
        values = rotation.get("vars", {})
        check(values.get("second_is_first") == "0" and
              values.get("second_is_second") == "1" and
              values.get("third_is_first") == "1" and
              values.get("absent_is_null") == "1",
              "KVA-006 expected per-executor two-unit rotation and null for absent type")
        print("PASS KVA-006 per-executor ubind rotation and empty-type behavior")

        dead = run_death_probe(args.java, args.jar, scratch)
        values = dead.get("vars", {})
        check(values.get("dead_after_death") == "1" and
              values.get("unit_reference_is_null") == "0" and
              values.get("type_after_death") == "flare",
              "KVA-005 expected a dead unit object to remain referenced and report @dead=1")
        check(values.get("flag_after_invalid_control") == "0",
              "KVA-005 expected ucontrol on the invalid retained unit to be ignored")
        print("PASS KVA-005 dead retained reference and invalid-control no-op")

    print("Research-only runtime acceptance passed for KVA-001/002 and KVA-004/005/006/007.")
    print("KVA-003 remains source-only; client visuals, multiplayer, persistence, and AI-rule cases are not verified.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (AssertionError, RuntimeError) as exc:
        print(f"FAIL research runtime acceptance: {exc}", file=sys.stderr)
        raise SystemExit(1)
