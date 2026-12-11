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


def load_table_fixtures():
    tables = {}
    sizes = {}
    counts = {}
    for name in TABLES:
        path = DATA / f"{name}.json"
        rows = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(rows, list):
            raise AssertionError(f"{path.name} must contain a record list")
        tables[name] = rows
        sizes[path.name] = path.stat().st_size
        counts[name] = len(rows)
    return tables, sizes, counts


def render_readme(writer, tables, sizes, counts):
    with tempfile.TemporaryDirectory(prefix="extract-rt-readme-") as tmp:
        writer.write_readme(
            tmp,
            sizes,
            writer.compute_coverage(tables),
            counts,
            "2000-01-01 00:00:00",
            12.5,
        )
        return (Path(tmp) / "README.md").read_text(encoding="utf-8").rstrip("\n")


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
        tables, sizes, counts = load_table_fixtures()
        generated = render_readme(writer, tables, sizes, counts)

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

    def test_changed_source_record_makes_checked_in_coverage_stale(self) -> None:
        writer = load_writer()
        checked_in = README.read_text(encoding="utf-8-sig").rstrip("\n")
        tables, sizes, counts = load_table_fixtures()
        changed_tables = {
            name: [dict(record) for record in records]
            for name, records in tables.items()
        }
        original_coverage = writer.compute_coverage(tables)["blocks"]["health"]
        changed_record = next(record for record in changed_tables["blocks"] if record.get("health") is not None)
        changed_record["health"] = None

        changed_coverage = writer.compute_coverage(changed_tables)["blocks"]["health"]
        self.assertEqual((original_coverage[0] - 1, original_coverage[1]), changed_coverage)
        generated = render_readme(writer, changed_tables, sizes, counts)

        self.assertIn(
            f"| blocks | health | {changed_coverage[0]}/{changed_coverage[1]} |",
            generated,
        )
        self.assertNotEqual(
            normalized_dynamic_fields(generated),
            normalized_dynamic_fields(checked_in),
            "a changed JSON record must invalidate the checked-in coverage README",
        )


if __name__ == "__main__":
    unittest.main()
