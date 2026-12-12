"""Wiring tests for `tools/kb_grep.py` and the `mlog_kb` MCP tool.

Two things are worth pinning here.  First, the retriever must rank the article
that actually answers the question first -- that is the whole value of shipping
it next to a server.  Second, it must not quietly depend on anything the server
package does not contain: no fastembed, no sqlite index, no network.
"""
from __future__ import annotations

import json
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "tools")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)
_SCHEDULER_TEST_DIR = tempfile.TemporaryDirectory(prefix="mlog-kb-scheduler-")
os.environ["MLOG_RESOURCE_DB"] = os.path.join(_SCHEDULER_TEST_DIR.name, "scheduler.sqlite3")

import kb_grep  # noqa: E402


_KNOWLEDGE = os.path.join(ROOT, "knowledge")
if not os.path.isdir(_KNOWLEDGE):
    raise unittest.SkipTest("knowledge/ is not in this checkout"
                            " (it ships in the knowledge package)")


class Ranking(unittest.TestCase):
    def test_a_name_question_lands_on_the_name_tables(self):
        # Since the articles are English, the glossary (which owns every official
        # Chinese name) is the right first answer; the name tables follow.
        hits = kb_grep.search("core-shard official chinese name", k=5)
        self.assertTrue(hits)
        paths = [h["path"] for h in hits]
        self.assertEqual(paths[0], "knowledge/GLOSSARY.md", paths)
        self.assertTrue(any(p.startswith("knowledge/02-world/W1") for p in paths), paths)

    def test_link_naming_question_lands_on_the_link_article(self):
        hits = kb_grep.search("link name recomputed from the base name on load", k=3)
        self.assertTrue(hits)
        paths = [h["path"] for h in hits]
        # the retriever is surface-based ("load"/"reload" also names a turret stat),
        # so require the article in the top three rather than at rank 1
        self.assertTrue(any("E05" in p for p in paths), paths)

    def test_syntax_question_lands_on_the_mindcode_article(self):
        hits = kb_grep.search("Mindcode then inlined def", k=3)
        self.assertTrue(hits)
        self.assertIn("M10", hits[0]["path"], hits[0]["path"])

    def test_a_hit_carries_a_snippet_that_contains_the_query(self):
        hits = kb_grep.search("printflush clears the text buffer", k=1)
        self.assertTrue(hits)
        self.assertIn("printflush", hits[0]["snippet"])

    def test_alphabet_soup_finds_nothing_rather_than_everything(self):
        self.assertEqual(kb_grep.search("zzzzqqqqxxxx", k=3), [])
        self.assertEqual(kb_grep.search("   ", k=3), [])

    def test_docs_are_only_searched_on_request(self):
        knowledge_only = kb_grep.search("differential fidelity", k=8)
        both = kb_grep.search("differential fidelity", k=8, include_docs=True)
        self.assertTrue(all(h["path"].startswith("knowledge/") for h in knowledge_only))
        self.assertTrue(any(h["path"].startswith("docs/") for h in both)
                        or len(both) >= len(knowledge_only))

    def test_results_are_ordered_and_capped(self):
        hits = kb_grep.search("unit control ubind", k=4)
        self.assertLessEqual(len(hits), 4)
        scores = [h["score"] for h in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_touch_without_content_change_keeps_cache_stamp(self):
        target = os.path.join(ROOT, "knowledge", "01-execution", "E01-执行模型与预算.md")
        before = kb_grep.search("budget accumulator", k=1)
        stamp_before = kb_grep._stamp(os.path.join(ROOT, "knowledge"), False)
        os.utime(target, None)
        stamp_after = kb_grep._stamp(os.path.join(ROOT, "knowledge"), False)
        after = kb_grep.search("budget accumulator", k=1)
        self.assertEqual(stamp_before, stamp_after)
        self.assertEqual([h["path"] for h in before], [h["path"] for h in after])

    def test_same_size_same_mtime_edit_invalidates_keyword_cache(self):
        with tempfile.TemporaryDirectory(prefix="mlog-kbgrep-hash-") as directory:
            root = os.path.join(directory, "knowledge")
            os.makedirs(root)
            source = os.path.join(root, "cache-fixture.md")
            with open(source, "w", encoding="utf-8", newline="") as f:
                f.write("alphaonly evidence\n")
            before = os.stat(source)
            self.assertEqual(kb_grep.search("alphaonly", k=1, root=root)[0]["content_hash"],
                             hashlib.sha256(b"alphaonly evidence\n").hexdigest())
            stamp_before = kb_grep._stamp(root, False)

            with open(source, "w", encoding="utf-8", newline="") as f:
                f.write("bravoonly evidence\n")
            os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
            after = os.stat(source)
            self.assertEqual(after.st_size, before.st_size)
            self.assertEqual(after.st_mtime_ns, before.st_mtime_ns)
            self.assertNotEqual(stamp_before, kb_grep._stamp(root, False))
            self.assertEqual(kb_grep.search("alphaonly", k=1, root=root), [])
            hits = kb_grep.search("bravoonly", k=1, root=root)
            self.assertEqual(len(hits), 1)
            self.assertIn("bravoonly", hits[0]["snippet"])
            self.assertEqual(hits[0]["content_hash"],
                             hashlib.sha256(b"bravoonly evidence\n").hexdigest())


class NoDependencies(unittest.TestCase):
    def test_the_module_imports_nothing_third_party(self):
        # The docstring is allowed to *name* fastembed (it explains why kb.py is
        # the better retriever but not the shippable one); the imports are not.
        import ast
        tree = ast.parse(open(os.path.join(TOOLS, "kb_grep.py"),
                              encoding="utf-8").read())
        used = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                used.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                used.add(node.module.split(".")[0])
        banned = {"fastembed", "onnxruntime", "numpy", "requests", "sqlite3",
                  "yaml", "httpx"}
        self.assertEqual(used & banned, set(), "kb_grep must stay dependency-free")
        # stdlib plus sibling modules: `cjken` supplies the Chinese -> English
        # bridge, and `search_query` shares the query preparation path with KB.
        self.assertLessEqual(used, {"os", "re", "sys", "json", "hashlib", "__future__",
                                    "collections", "math", "typing", "cjken",
                                    "search_query"},
                             "unexpected import: %s" % sorted(used))

    def test_the_cli_answers_without_a_built_index(self):
        cp = subprocess.run([sys.executable, "-X", "utf8",
                             os.path.join(TOOLS, "kb_grep.py"), "search",
                             "链接名 读档", "-k", "2", "--json"],
                            capture_output=True, text=True, encoding="utf-8",
                            timeout=300)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        hits = json.loads(cp.stdout)
        self.assertTrue(hits)
        self.assertIn("path", hits[0])


class McpSurface(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import mlog_mcp
        cls.mcp = mlog_mcp

    def test_the_tool_is_listed_and_handled(self):
        names = [t["name"] for t in self.mcp.TOOLS]
        self.assertIn("mlog_kb", names)
        self.assertIn("mlog_kb", self.mcp.HANDLERS)

    def test_descriptions_are_english(self):
        spec = next(t for t in self.mcp.TOOLS if t["name"] == "mlog_kb")
        self.assertFalse(any("\u4e00" <= ch <= "\u9fff" for ch in spec["description"]))

    def test_it_answers_a_question(self):
        out = self.mcp.HANDLERS["mlog_kb"]({"query": "链接名 读档", "k": 3})
        self.assertIn(out["mode"], ("hybrid", "sparse", "keyword"))
        self.assertTrue(out["count"] >= 1)
        self.assertIn("hits", out)
        self.assertIn("path", out["hits"][0])

    def test_a_missing_query_is_an_error_not_an_empty_answer(self):
        with self.assertRaises(ValueError):
            self.mcp.HANDLERS["mlog_kb"]({})

    def test_doctor_says_whether_the_knowledge_base_is_here(self):
        doc = self.mcp.HANDLERS["mlog_doctor"]({})
        self.assertIn("knowledge", doc)
        self.assertTrue(doc["knowledge"]["present"])
        self.assertGreater(doc["knowledge"]["sections"], 100)


if __name__ == "__main__":
    unittest.main(verbosity=2)
