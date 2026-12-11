"""Offline regression for the generated 00-data README writer."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "knowledge" / "00-data"
README = DATA / "README.md"
TABLES = ("blocks", "turrets", "bullets", "units", "items", "liquids", "status", "rules")


def load_writer():
    path = ROOT / "knowledge" / "tools" / "extract_rt.py"
    spec = importlib.util.spec_from_file_location("extract_rt_readme_fixture", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load extract_rt.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def coverage_from_readme(text: str) -> dict[str, dict[str, tuple[int, int]]]:
    coverage = {name: {} for name in TABLES}
    row_pattern = re.compile(r"\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*(\d+)\s*/\s*(\d+)\s*\|")
    type_row_pattern = re.compile(r"\|\s*([^|]+?)\s*\|\s*\d+\s*\|\s*(.*?)\s*\|")
    reading: str | None = None
    for line in text.splitlines():
        if line.strip() == "| Table | Field | Present / total |":
            reading = "tables"
            continue
        if line.strip() == "| Type | Records | Fields: present / total |":
            reading = "types"
            continue
        if reading and not line.startswith("|"):
            reading = None
            continue
        if not reading or set(line.strip()) <= {"|", "-", " "}:
            continue
        if reading == "tables":
            match = row_pattern.fullmatch(line.strip())
            if match:
                table, field, present, total = match.groups()
                if table in coverage:
                    coverage[table][field] = (int(present), int(total))
        else:
            match = type_row_pattern.fullmatch(line.strip())
            if not match:
                continue
            table_type, fields = match.groups()
            values: dict[str, tuple[int, int]] = {}
            for item in fields.split("; "):
                field_match = re.fullmatch(r"(.+?)\s+(\d+)\s*/\s*(\d+)", item.strip())
                if field_match:
                    field, present, total = field_match.groups()
                    values[field] = (int(present), int(total))
            coverage["blocks_" + table_type] = values
    if any(not rows for rows in coverage.values()):
        raise AssertionError("README fixture is missing one or more table coverage sections")
    return coverage


def normalized_dynamic_fields(text: str) -> str:
    text = re.sub(
        r"(?m)^(To regenerate: .*?this run: )\d+(?:\.\d+)?s\)\.$",
        r"\1<elapsed>s).",
        text,
    )
    return re.sub(
        r"(?m)^Generated: .*?; elapsed: \d+(?:\.\d+)?s$",
        "Generated: <timestamp>; elapsed: <elapsed>s",
        text,
    )


class ExtractRtReadmeTests(unittest.TestCase):
    def test_writer_matches_checked_in_tables_without_jvm(self) -> None:
        writer = load_writer()
        checked_in = README.read_text(encoding="utf-8-sig").rstrip("\n")
        sizes: dict[str, int] = {}
        counts: dict[str, int] = {}
        for name in TABLES:
            path = DATA / f"{name}.json"
            rows = json.loads(path.read_text(encoding="utf-8-sig"))
            self.assertIsInstance(rows, list, f"{path.name} must contain a record list")
            sizes[path.name] = path.stat().st_size
            counts[name] = len(rows)

        with tempfile.TemporaryDirectory(prefix="extract-rt-readme-") as tmp:
            writer.write_readme(
                tmp,
                sizes,
                coverage_from_readme(checked_in),
                counts,
                "2000-01-01 00:00:00",
                12.5,
            )
            generated = (Path(tmp) / "README.md").read_text(encoding="utf-8").rstrip("\n")

        self.assertEqual(normalized_dynamic_fields(generated), normalized_dynamic_fields(checked_in))
        self.assertIn("through `knowledge/tools/extract_rt.py`", generated)
        self.assertIn(
            "In the repository, `turret_shots.json` (28 records) is a separately generated companion table, "
            "not an output of `extract_rt.py`",
            generated,
        )
        for label in ("Item consumption/output", "Liquid consumption/output", "Pump output"):
            self.assertIn(f"| **{label}** |", generated)
        self.assertIn("regenerate the JAR-reflected tables and this README", generated)


if __name__ == "__main__":
    unittest.main()
