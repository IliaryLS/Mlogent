#!/usr/bin/env python3
"""Build and query a local knowledge base over this repository's docs and tools.

Retrieval is hybrid: dense embeddings (bge-small-zh-v1.5, ONNX) + SQLite FTS5
trigram BM25, fused with reciprocal-rank fusion, and optionally reranked with a
cross-encoder (bge-reranker-base; off by default — it is weak on short
Chinese keyword queries). Everything runs locally through
``fastembed``/onnxruntime; no network is needed after the models are cached.

    python tools/kb.py build                 # build a separate staging index
    python tools/kb.py search "jump 标签" -k 6
    python tools/kb.py search "read @this" --kind doc
    python tools/kb.py serve                 # MCP server on stdio
    python tools/kb.py stats

Corpus = 旧的固定文档清单 + tools/*.py + tools/mlogent/**/*.py + **knowledge/ 全库**
（knowledge/**/*.md 文章、00-data/*.json 的 schema 摘要、KB.md/CONVENTIONS.md/
VERSION.md 契约文档）。knowledge 根可用 KB_KNOWLEDGE 覆盖（默认 <repo>/knowledge）。

Models and libraries are looked up in ``out/_kblibs`` and ``out/_kbmodels``;
override with ``KB_LIBS`` / ``KB_MODELS``. On first build set
``HF_ENDPOINT=https://hf-mirror.com`` if huggingface.co is unreachable.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import threading
import uuid

import knowledge_corpus
from pathlib import Path

for _s in (sys.stdin, sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("KB_ROOT", HERE.parent))

try:                          # Chinese question -> its English names
    import cjken
except Exception:             # used as a single file
    cjken = None
KB_DIR = Path(os.environ.get("KB_DIR", ROOT / "out" / "_kb"))
DB_PATH = KB_DIR / "kb.sqlite3"
_LIBS_DEFAULT = ROOT / "out" / ("_kblibs311" if sys.version_info < (3, 12) else "_kblibs")
LIBS = Path(os.environ.get("KB_LIBS", _LIBS_DEFAULT))
MODELS = Path(os.environ.get("KB_MODELS", ROOT / "out" / "_kbmodels"))
EMB_MODEL = os.environ.get("KB_EMB_MODEL", "BAAI/bge-small-zh-v1.5")
RERANK_MODEL = os.environ.get("KB_RERANK_MODEL", "BAAI/bge-reranker-base")
# knowledge/ 全库（文章 + 00-data）。KB_KNOWLEDGE 便于在别处试跑而不动仓库。
KNOWLEDGE_DIR = Path(os.environ.get("KB_KNOWLEDGE", ROOT / "knowledge"))
DATA_DIR = KNOWLEDGE_DIR / "00-data"
KNOWLEDGE_TOOLS_DIR = KNOWLEDGE_DIR / "tools"

DOC_FILES = [
    "README.md",
    "Logic/逻辑代码规范.md",
    "mindustry-blueprint/SKILL.md",
    "mindustry-blueprint/REFERENCE.md",
    "mindustry-blueprint/EMULATOR-CROSSCHECK.md",
    "tools/README.md",
    "dsh-preset-mlog/README.md",
    "rules/README.md",
    # Truth-source docs: what was actually run and what got refuted. Without
    # these, "is L2-07 still ✅?" is unanswerable from the KB (found 2026-10-24
    # when a rebuilt snapshot could not find 「已推翻」 anywhere).
    "docs/断言表.md",
    "docs/验证记录.md",
    # knowledge/ 的入口与契约（文章正文由 KNOWLEDGE_DIR 递归扫描，见 _corpus）
    "knowledge/KB.md",
    "knowledge/CONVENTIONS.md",
    "knowledge/VERSION.md",
    "knowledge/GLOSSARY.md",
]
# Repository code is indexed separately. Keep this empty: code must never leak
# into the Knowledge Runtime's corpus or its FTS/vector candidate lists.
CODE_GLOBS: list[str] = []
# Reviewed technical documents outside knowledge/ remain an explicit allowlist.
DOC_GLOBS: list[str] = []
EXCLUDE_DIRS = {"__pycache__", "out", ".git", "assetsraw", "Mindustry-Source", "Arc-Source"}
# 语料权重（20 题确定性样本对照实验，见 knowledge/_report/bench20_*.md）：
# knowledge 文章是权威答案；tools/*.py 是原始实现，mlog 题上常抢 top1。
# knowledge ×1.25 + tools ×0.8 ⇒ A@1 9→14/20、A@3 12→15/20、top1 落在 knowledge 外 10→1。
KNOWLEDGE_BOOST = float(os.environ.get("KB_KNOWLEDGE_BOOST", "1.25"))
CODE_PENALTY = float(os.environ.get("KB_CODE_PENALTY", "0.8"))


def _path_weight(path: str) -> float:
    if path.startswith("knowledge/"):
        return KNOWLEDGE_BOOST
    if path.startswith("tools/") or path.startswith("tests/"):
        return CODE_PENALTY
    return 1.0


def _row_weight(row) -> float:
    """Keep primary articles ahead of evidence records and table summaries."""
    if row[4] == "evidence":
        return 0.55
    if row[4] == "data":
        return 0.9
    return _path_weight(row[1])


def _version_matches(requested: str, versions) -> bool:
    """Match a release tag exactly, allowing evidence suffixes such as _rt/_src."""
    wanted = requested.casefold().removeprefix("v")
    if isinstance(versions, str):
        versions = [versions]
    for value in versions or []:
        actual = str(value).casefold().removeprefix("v")
        if actual == wanted or actual.startswith((wanted + "_", wanted + "-")):
            return True
    return False


# ---------------------------------------------------------------- 检索策略 A/B/C
# 依据 08-evidence/bench/README.md §10.5（冻结快照 300 题，k=6，candidates=40）：
#   基线 67.5% → +A 73.5% → +A+B 78.2% → +A+B+C 85.6%（hit@6），库外槽位 18.5% → 0%。
# 三项默认全开，各自可用环境变量置 0 回退（便于对照实验，不影响 CLI/MCP 签名）。
#   A KB_ONLY_KNOWLEDGE=1（默认）只检索 knowledge/（00-data 摘要仍保留）；=0 放行全库
#     （docs/ 与 tools/*.py 一并可召回）；显式 kind= 时无论开关都放行全库。
#     注意：工具/文档类问题在默认档下**根本召回不到源码**，题面一变换就只见近义词——CLI 会
#     在最高 sim < 0.45 时提示改用 --kind 或置 0。
#   B Search 始终返回独立 Chunk；KB_DEDUPE_FILE 仅为旧环境兼容保留，不再合并范围。
#   C KB_ASCII_BOOST=0     FTS 标识符加权（×2）+ dense 权重下调（0.7）
def _flag(name: str, default: str = "1") -> bool:
    return os.environ.get(name, default).strip().lower() not in ("0", "false", "no", "off", "")


ONLY_KNOWLEDGE = _flag("KB_ONLY_KNOWLEDGE")
# Deprecated compatibility flag. Search results always preserve one exact Chunk per hit.
DEDUPE_FILE = False
ASCII_BOOST = _flag("KB_ASCII_BOOST")
ASCII_DENSE_WEIGHT = float(os.environ.get("KB_ASCII_DENSE_WEIGHT", "0.7"))
CANDIDATES = int(os.environ.get("KB_CANDIDATES", "40"))
# Which retrieval legs to fuse.  `hybrid` is the shipped default; `dense` and
# `sparse` exist so the four candidate engines (BM25 / semantic / semantic+
# rerank / hybrid) can be compared on one corpus and one chunker instead of
# comparing two different programs.  Sparse never loads a model, so it also
# works on a machine without fastembed.
_SUPPORTED_MODES = ("hybrid", "dense", "sparse")
if "KB_MODE" in os.environ:
    MODE = os.environ["KB_MODE"].strip().lower()
    if MODE not in _SUPPORTED_MODES:
        raise ValueError(f"invalid KB_MODE {os.environ['KB_MODE']!r}; expected one of: "
                         + ", ".join(_SUPPORTED_MODES))
else:
    MODE = "hybrid"
_CORPUS_META_CACHE: tuple[int, dict[str, dict]] | None = None


_EMB = None
_RR = None
_MODEL_LOCK = threading.Lock()


def _ensure_libs() -> None:
    if LIBS.is_dir() and str(LIBS) not in sys.path:
        sys.path.insert(0, str(LIBS))


def _embedder():
    global _EMB
    if _EMB is None:
        with _MODEL_LOCK:
            if _EMB is None:
                _ensure_libs()
                from fastembed import TextEmbedding
                _EMB = TextEmbedding(model_name=EMB_MODEL, cache_dir=str(MODELS))
    return _EMB


def _reranker():
    global _RR
    if _RR is None:
        with _MODEL_LOCK:
            if _RR is None:
                _ensure_libs()
                from fastembed.rerank.cross_encoder import TextCrossEncoder
                _RR = TextCrossEncoder(model_name=RERANK_MODEL, cache_dir=str(MODELS))
    return _RR


# ---------------------------------------------------------------- chunking
def _section_chunks(text: str, path: str, kind: str,
                    *, chunker_version: str = "kb-chunker-v4") -> list[dict]:
    """Split markdown, source blocks, or generated data summaries into chunks."""
    out: list[dict] = []
    if kind == "data":
        section_heading = ""
        section_metadata: list[str] = []
        for line_no, line in enumerate(text.splitlines(), 1):
            if re.match(r"^#{1,4} ", line):
                section_heading = line.lstrip("# ").strip()
                section_metadata = []
            elif line.startswith("- meta:"):
                section_metadata.append(line[2:].strip())
            elif _is_data_record_summary_line(line):
                heading_parts = [section_heading, *section_metadata]
                out.append({"path": path, "start": line_no, "end": line_no,
                            "kind": kind,
                            "heading": "\n".join(part for part in heading_parts if part),
                            "text": line})
        return out

    if kind == "code":
        lines = text.splitlines()
        starts = [i for i, l in enumerate(lines, 1)
                  if re.match(r"^(?:def |class |@)", l)]
        if not starts or starts[0] != 1:
            starts = [1] + starts
        bounds = list(zip(starts, starts[1:] + [len(lines) + 1]))
        for s, e in bounds:
            body = "\n".join(lines[s - 1:e - 1])
            for piece, ps, pe in _split_long(body, s, 120):
                out.append({"path": path, "start": ps, "end": pe, "kind": kind,
                            "heading": "", "text": piece})
        return out

    lines = text.splitlines()
    heading = ""
    cur: list[str] = []
    cur_start = 1

    def flush(end_line: int):
        nonlocal cur, cur_start
        if chunker_version == "kb-chunker-v3":
            # Keep v1-v5 chunk bytes reproducible. Their historical heading
            # normalization is intentionally isolated to their pinned v3.
            body = "\n".join(cur).strip()
            if body:
                lines = body.splitlines()
                if lines and re.match(r"^#{1,4} ", lines[0]):
                    body = "\n".join(lines[1:]).strip()
                prefix = f"# {heading}\n" if heading else ""
                if body:
                    for piece, ps, pe in _split_long(prefix + body, cur_start, 1400):
                        out.append({"path": path, "start": ps, "end": pe, "kind": kind,
                                    "heading": heading, "text": piece})
        elif chunker_version == "kb-chunker-v4":
            # Keep original physical lines so Search evidence remains addressable
            # by Read at the same source lines.
            body = "\n".join(cur)
            if body.strip():
                for piece, ps, pe in _split_long(body, cur_start, 1400):
                    out.append({"path": path, "start": ps, "end": pe, "kind": kind,
                                "heading": heading, "text": piece})
        else:
            raise ValueError(f"unsupported chunker version: {chunker_version}")
        cur = []

    for i, line in enumerate(lines, 1):
        if re.match(r"^#{1,4} ", line):
            flush(i)
            heading = line.lstrip("# ").strip()
            cur_start = i
        cur.append(line)
    flush(len(lines) + 1)
    return out


_SENT_RE = re.compile(r"[。！？；!?;]")


def _atoms(lines: list[str], limit: int) -> list[tuple[str, int, bool]]:
    """(text, 源行下标, 是否上一块的续行)：把超长单行先按句末标点、再硬切。

    只有「一行本身超过 limit」时才产生续行块（cont=True）；块文本拼起来永远等于源文本。
    """
    out: list[tuple[str, int, bool]] = []
    for idx, line in enumerate(lines):
        if len(line) <= limit:
            out.append((line, idx, False))
            continue
        rest, cont = line, False
        while len(rest) > limit:
            cut = limit
            last = None
            for m in _SENT_RE.finditer(rest[:limit]):
                last = m
            # 断点太靠前就宁可硬切：切出半句话比切短更糟
            if last is not None and last.end() >= limit // 3:
                cut = last.end()
            out.append((rest[:cut], idx, cont))
            rest, cont = rest[cut:], True
        if rest:
            out.append((rest, idx, cont))
    return out


def _join(atoms: list[tuple[str, int, bool]]) -> str:
    parts = []
    for i, (text, _idx, cont) in enumerate(atoms):
        if i and not cont:
            parts.append("\n")
        parts.append(text)
    return "".join(parts)


def _split_long(body: str, start: int, limit: int) -> list[tuple[str, int, int]]:
    """Split oversized text on paragraph boundaries, then sentences; returns (text, start, end).

    2026-11-15：旧实现是「一行行往里塞、塞满就切」，长段落会在句子中间断开，两半各是
    半句话 —— 向量更泛，检索报告里点过这种半句块会抢 top1。现在两级退让：
    1) 放不下时优先回退到最近的自然段边界（空行，且回退量不超过块的 40%）；
    2) 单行本身超长时按句末标点切，标点太靠前（<1/3）才硬切。
    行号仍按源行累加，块文本拼起来与源文本一致。
    """
    if len(body) <= limit:
        return [(body, start, start + body.count("\n"))]
    if limit < 400:
        # 代码块（120）与 00-data 摘要（120）保持旧行为不动：那里「一行 = 一条记录 / 一行
        # 代码」，按更小的格子重排只会把记录撕碎（实测块数会 +58%），收益为零、风险不小。
        chunks, cur, cur_start = [], [], start
        for line in body.splitlines():
            cur.append(line)
            if sum(len(x) + 1 for x in cur) >= limit:
                chunks.append(("\n".join(cur), cur_start, cur_start + len(cur) - 1))
                cur_start += len(cur)
                cur = []
        if cur:
            chunks.append(("\n".join(cur), cur_start, cur_start + len(cur) - 1))
        return chunks
    lines = body.splitlines()
    items = _atoms(lines, limit)
    chunks: list[tuple[str, int, int]] = []
    cur: list[tuple[str, int, bool]] = []
    cur_len = 0

    def flush() -> None:
        nonlocal cur, cur_len
        if cur:
            chunks.append((_join(cur), start + cur[0][1], start + cur[-1][1]))
        cur, cur_len = [], 0

    for atom in items:
        text = atom[0]
        add = len(text) + (0 if (cur and atom[2]) else 1)
        if cur and cur_len + add > limit:
            # 回退到最近的自然段边界：只回退最后 40%，否则等于把整块搬走
            keep = len(cur)
            for j in range(len(cur) - 1, 0, -1):
                if not cur[j][0].strip():
                    tail_len = sum(len(t) + 1 for t, _i, _c in cur[j:])
                    if tail_len <= limit * 0.4:
                        keep = j
                    break
            if keep < len(cur):
                head, tail = cur[:keep], cur[keep:]
                chunks.append((_join(head), start + head[0][1], start + head[-1][1]))
                cur = tail
                cur_len = sum(len(t) + 1 for t, _i, _c in cur)
            else:
                flush()
            add = len(text) + (0 if (cur and atom[2]) else 1)
        cur.append(atom)
        cur_len += add
    flush()
    return chunks


def _rel(p: Path) -> str:
    """path 列统一成仓库相对路径；knowledge 根不在 ROOT 下时补 knowledge/ 前缀。"""
    try:
        return p.relative_to(ROOT).as_posix()
    except ValueError:
        try:
            return "knowledge/" + p.relative_to(KNOWLEDGE_DIR).as_posix()
        except ValueError:
            return p.name


def _knowledge_files(*, allow_missing: bool = False, directory: Path | None = None) -> list[Path]:
    """Return article sources listed in the checked-in knowledge index only."""
    directory = KNOWLEDGE_DIR if directory is None else directory
    if not directory.is_dir():
        return []
    index_path = directory / "index.json"
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SystemExit("knowledge/index.json is missing or invalid; rebuild and validate it first")
    out = []
    for domain in index.get("domains", []):
        for article in domain.get("articles", []):
            rel = article.get("path")
            if not isinstance(rel, str) or not rel.startswith("knowledge/") or not rel.endswith(".md"):
                continue
            if any(part.startswith("_") or part == "__pycache__" for part in Path(rel).parts):
                continue
            path = directory / Path(rel).relative_to("knowledge")
            if path.is_file():
                out.append(path)
            elif not allow_missing:
                raise SystemExit(f"knowledge index points at missing article: {rel}")
    return sorted(set(out))


def _escape_data_line_separators(text: str) -> str:
    """Escape Unicode line separators JSON leaves literal under ensure_ascii=False."""
    for separator in ("\u0085", "\u2028", "\u2029"):
        text = text.replace(separator, f"\\u{ord(separator):04x}")
    return text


def _fmt_val(v) -> str:
    """Format a JSON value without allowing it to create summary lines."""
    if isinstance(v, dict):
        if "v" in v:
            u = v.get("unit") or ""
            value = json.dumps(f"{v.get('v')}{u}", ensure_ascii=False)[1:-1]
            return _escape_data_line_separators(value)
        return _escape_data_line_separators(json.dumps(v, ensure_ascii=False)[:60])
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, str):
        return _escape_data_line_separators(json.dumps(v, ensure_ascii=False)[1:-1])
    return _escape_data_line_separators(json.dumps(v, ensure_ascii=False)[:60])


def _data_summaries() -> list[tuple[str, str]]:
    """把 00-data/*.json 压成可按关键词检索的条目摘要（一条记录一行）。"""
    out: list[tuple[str, str]] = []
    if not DATA_DIR.is_dir():
        return out
    for p in sorted(DATA_DIR.glob("*.json")):
        try:
            obj = json.loads(p.read_text(encoding="utf-8-sig", errors="replace"))
        except Exception:
            continue
        recs = []
        if isinstance(obj, dict):
            for k in ("records", "items", "entries", "rows", "data"):
                if isinstance(obj.get(k), list):
                    recs = obj[k]
                    break
            if not recs:
                recs = [dict(v, id=k) for k, v in obj.items() if isinstance(v, dict)]
        elif isinstance(obj, list):
            recs = obj
        lines = [f"## 00-data/{_fmt_val(p.name)}（{len(recs)} 条）"]
        if isinstance(obj, dict) and isinstance(obj.get("meta"), dict):
            lines.append("- meta: " + ", ".join(
                f"{_fmt_val(k)}={_fmt_val(v)}"
                for k, v in list(obj["meta"].items())[:12]))
        for r in recs[:400]:
            if not isinstance(r, dict):
                continue
            raw_id = r.get("id")
            raw_name = r.get("name")
            if raw_id is not None and str(raw_id) != "":
                identity_field, identity_value = "id", str(raw_id)
            elif raw_name is not None and str(raw_name) != "":
                identity_field, identity_value = "name", str(raw_name)
            else:
                identity_field, identity_value = None, "?"
            if (identity_field is not None
                    and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", identity_value)):
                identity = f"{identity_field}={identity_value}"
            else:
                identity = "?"
            name = _fmt_val(r.get("name") or "")
            kv = [f"{_fmt_val(k)}={_fmt_val(v)}" for k, v in r.items()
                  if k not in ("id", "name", "src", "ver", "tags", "notes", "meta")]
            line = f"- {identity} {name}: " + ", ".join(kv[:8])
            if r.get("src"):
                line += f" [src: {_fmt_val(r.get('src'))}]"
            if r.get("ver"):
                line += f" ver={_fmt_val(r.get('ver'))}"
            lines.append(line)
        if len(recs) > 400:
            lines.append(f"- … 其余 {len(recs) - 400} 条略")
        out.append(("00-data/" + p.name, "\n".join(lines)))
    return out


def _is_data_record_summary_line(line: str) -> bool:
    """Return whether a generated data-summary line represents a source row."""
    return (line.startswith("- ")
            and not line.startswith(("- meta:", "- …")))


def _data_summary_index_fields(chunk: dict) -> tuple[str, str]:
    """Separate record text from file-level summary metadata before indexing."""
    lines = str(chunk.get("text") or "").splitlines()
    record_lines = [line for line in lines if _is_data_record_summary_line(line)]
    metadata_lines = []
    for line in lines:
        if _is_data_record_summary_line(line):
            continue
        value = line[2:] if line.startswith(("# ", "- ")) else line
        if value.strip():
            metadata_lines.append(value.strip())
    if not metadata_lines and chunk.get("heading"):
        metadata_lines.append(str(chunk["heading"]))
    return "\n".join(record_lines), "\n".join(metadata_lines)


def _corpus(*, allow_missing_articles: bool = False,
            root: Path | None = None, directory: Path | None = None) -> list[tuple[Path, str]]:
    root = ROOT if root is None else root
    directory = KNOWLEDGE_DIR if directory is None else directory
    files: list[tuple[Path, str]] = []
    for rel in DOC_FILES:
        p = root / rel
        if p.is_file():
            files.append((p, "doc"))
    for pattern in DOC_GLOBS:
        for p in sorted(root.glob(pattern)):
            if p.is_file() and not any(part in EXCLUDE_DIRS for part in p.parts):
                files.append((p, "doc"))
    for p in _knowledge_files(allow_missing=allow_missing_articles, directory=directory):
        files.append((p, "doc"))
    claims = directory / "08-evidence" / "claims.jsonl"
    if claims.is_file():
        files.append((claims, "evidence"))
    # Contract docs are also listed in DOC_FILES; dedupe paths before chunking.
    unique: dict[str, tuple[Path, str]] = {}
    for path, kind in files:
        unique.setdefault(str(path.resolve()), (path, kind))
    return list(unique.values())


def corpus_records(root: Path | None = None, *, strict: bool = True) -> list[tuple[str, str]]:
    """Hash the same allowlisted inputs used for chunking and structured data."""
    if root is None:
        sources = [(_rel(path), path) for path, _ in _corpus()]
        root, directory = ROOT, KNOWLEDGE_DIR
    else:
        directory = root / "knowledge"
        sources = [(path.relative_to(root).as_posix(), path)
                   for path, _ in _corpus(root=root, directory=directory)]
    index = json.loads((directory / "index.json").read_text(encoding="utf-8"))
    for entry in index.get("data", []):
        rel = entry["path"]
        knowledge_corpus.validate_path(rel)
        path = root / rel
        if rel.startswith("knowledge/"):
            path = directory / Path(rel).relative_to("knowledge")
        sources.append((rel, path))
    if strict:
        if any(path.absolute() != path.resolve() for _, path in sources):
            raise ValueError("corpus source uses a filesystem alias")
        roots = (root.resolve(), directory.resolve())
        if any(not any(path.resolve().is_relative_to(base) for base in roots) for _, path in sources):
            raise ValueError("corpus source path escapes the allowed source roots")
    declared = {path for _, path in sources}
    extra_data = sorted((directory / "00-data").glob("*.json"))
    if strict and any(path not in declared for path in extra_data):
        raise ValueError("corpus includes a runtime data file absent from knowledge/index.json")
    return sorted((rel, hashlib.sha256(path.read_bytes()).hexdigest())
                  for rel, path in sources)


def _corpus_metadata() -> dict[str, dict]:
    """Read source metadata from the checked-in knowledge index and frontmatter."""
    global _CORPUS_META_CACHE
    index_path = KNOWLEDGE_DIR / "index.json"
    stamp = index_path.stat().st_mtime_ns if index_path.exists() else 0
    if _CORPUS_META_CACHE is not None and _CORPUS_META_CACHE[0] == stamp:
        return _CORPUS_META_CACHE[1]
    index = json.loads(index_path.read_text(encoding="utf-8"))
    out: dict[str, dict] = {}
    for domain in index.get("domains", []):
        for article in domain.get("articles", []):
            rel = article.get("path")
            if not isinstance(rel, str):
                continue
            path = ROOT / rel
            meta = {
                "document_id": article.get("id"),
                "title": article.get("title"),
                "domain": article.get("domain") or domain.get("code", "").lower(),
                "document_type": "mechanism_article",
                "status": article.get("status"),
                "confidence": article.get("conf"),
                "game_version": article.get("ver", []),
            }
            # Keep source/dependency fields from actual frontmatter, not a lossy
            # reconstruction from the navigation index.
            try:
                tools_dir = str(KNOWLEDGE_TOOLS_DIR)
                if tools_dir not in sys.path:
                    sys.path.insert(0, tools_dir)
                from check_kb import parse_frontmatter
                source_meta, _, _ = parse_frontmatter(path.read_text(encoding="utf-8-sig"))
            except (OSError, ImportError, ValueError):
                source_meta = None
            if isinstance(source_meta, dict):
                for key in ("src", "depends", "data", "tags"):
                    if key in source_meta:
                        meta[key] = source_meta[key]
            out[rel] = meta
    for entry in index.get("data", []):
        rel = entry.get("path")
        if isinstance(rel, str):
            versions = set()
            try:
                data_obj = json.loads((ROOT / rel).read_text(encoding="utf-8-sig"))
                recs = data_obj if isinstance(data_obj, list) else []
                if isinstance(data_obj, dict):
                    recs = next((data_obj.get(key) for key in
                                 ("records", "items", "entries", "rows", "data")
                                 if isinstance(data_obj.get(key), list)), [])
                if isinstance(recs, list):
                    for rec in recs[:2000]:
                        value = rec.get("ver") if isinstance(rec, dict) else None
                        if isinstance(value, str):
                            versions.add(value)
                        elif isinstance(value, list):
                            versions.update(str(v) for v in value)
            except (OSError, ValueError):
                pass
            out[rel] = {"document_id": None, "title": Path(rel).name,
                        "domain": "data", "document_type": "structured_data",
                        "status": "active", "confidence": "S",
                        "game_version": sorted(versions), "table_kind": entry.get("kind"),
                        "record_count": entry.get("records"),
                        "source": rel}
            if rel.startswith("knowledge/"):
                out[rel[len("knowledge/"):]] = out[rel]
    for entry in index.get("evidence", []):
        rel = entry.get("path")
        if isinstance(rel, str):
            out[rel] = {"document_id": None, "title": Path(rel).name,
                        "domain": "evidence", "document_type": entry.get("kind", "evidence"),
                        "status": "active", "confidence": "E",
                        "game_version": [], "source": rel}
    _CORPUS_META_CACHE = (stamp, out)
    return out


def _metadata_for(path: Path, rel: str, source_hash: str,
                  metadata: dict[str, dict]) -> dict:
    meta = dict(metadata.get(rel, {}))
    meta.setdefault("document_id", None)
    meta.setdefault("title", Path(rel).name)
    meta.setdefault("domain", "technical_reference")
    meta.setdefault("document_type", "reviewed_technical_document")
    meta.setdefault("status", "active")
    meta.setdefault("confidence", "U")
    meta.setdefault("game_version", [])
    meta["content_hash"] = source_hash
    return meta


# ---------------------------------------------------------------- index
def _build_unlocked(quiet: bool = False, output: Path | None = None,
                   *, corpus_version: str | None = None) -> dict:
    if corpus_version is not None:
        knowledge_corpus.select(corpus_version)
    selected = knowledge_corpus.source_version(ROOT)
    if selected is not None and corpus_version is not None and selected != corpus_version:
        raise ValueError("requested corpus version differs from the source version")
    version = corpus_version if corpus_version is not None else selected
    if version is None and not knowledge_corpus.legacy_only():
        version = knowledge_corpus.LEGACY_VERSION
    pin = knowledge_corpus.select(version) if version is not None else None
    if pin:
        revision = validate_corpus_source(pin)
        if pin.version == knowledge_corpus.LEGACY_VERSION:
            # B2 pins corpus bytes only; it is evaluated with the current runtime
            # chunker, while canonical v1-v5 retain their explicit v3 settings.
            chunker_version = "kb-chunker-v4"
        else:
            chunker_version = dict(pin.index_settings).get("chunker_version", "kb-chunker-v4")
    else:
        chunker_version = "kb-chunker-v4"
    KB_DIR.mkdir(parents=True, exist_ok=True)
    output = Path(output) if output is not None else KB_DIR / "staging" / "kb.sqlite3"
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.resolve() == DB_PATH.resolve():
        raise ValueError("building directly over the active KB is forbidden; use a staging path")
    building = output.with_name(output.name + ".building")
    for stale in (building, Path(str(building) + "-wal"), Path(str(building) + "-shm")):
        stale.unlink(missing_ok=True)
    conn = sqlite3.connect(building)
    try:
        stats = _build_index(conn, output, quiet, chunker_version=chunker_version)
        if pin:
            if validate_corpus_source(pin) != revision:
                raise ValueError("source revision changed during index build")
            if (ROOT / "RELEASE-METADATA.json").is_file():
                stats.update(source_revision=revision, source_worktree_dirty=False)
                conn.executemany("UPDATE index_meta SET value=? WHERE key=?",
                                 [(revision, "source_revision"), ("0", "source_worktree_dirty")])
            conn.execute("INSERT INTO index_meta VALUES (?, ?)", ("corpus_version", pin.version))
            pin.validate_index(dict(conn.execute("SELECT key,value FROM index_meta")), revision)
            conn.commit()
            stats["corpus_version"] = pin.version
        conn.close()
        conn = None
        os.replace(building, output)
    except BaseException:
        if conn is not None:
            conn.close()
        for partial in (building, Path(str(building) + "-wal"), Path(str(building) + "-shm")):
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    if not quiet:
        print(json.dumps(stats, ensure_ascii=False))
    return stats


def _build_index(conn: sqlite3.Connection, output: Path, quiet: bool = False,
                 *, chunker_version: str = "kb-chunker-v4") -> dict:
    conn.executescript(
        """CREATE TABLE chunks(
               id INTEGER PRIMARY KEY, path TEXT, start INTEGER, end INTEGER,
               kind TEXT, heading TEXT, text TEXT, vec BLOB,
               meta_json TEXT NOT NULL DEFAULT '{}', content_hash TEXT NOT NULL);
           CREATE VIRTUAL TABLE fts USING fts5(
               text, heading, path, content='chunks', content_rowid='id',
               tokenize='trigram');
           CREATE TABLE index_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);"""
    )
    rows: list[tuple] = []
    seen: set[str] = set()
    metadata = _corpus_metadata()
    data_summaries = _data_summaries()
    for path, kind in _corpus():
        try:
            raw = path.read_bytes()
            source_hash = hashlib.sha256(raw).hexdigest()
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            continue
        rel = _rel(path)
        doc_meta = _metadata_for(path, rel, source_hash, metadata)
        if path.suffix.lower() == ".jsonl":
            for line_no, line in enumerate(text.splitlines(), 1):
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict) or record.get("verdict") in ("❌", "excluded"):
                    continue
                claim_text = "\n".join(str(record.get(key, "")) for key in
                                        ("claim", "expect", "how", "evidence") if record.get(key))
                if len(re.sub(r"\s+", "", claim_text)) < 24:
                    continue
                row_meta = dict(doc_meta)
                row_meta.update({"document_id": record.get("id"),
                                 "domain": record.get("area", "evidence"),
                                 "status": "validated" if str(record.get("verdict", "")).startswith("✅") else "unverified",
                                 "confidence": record.get("conf", "U"),
                                 "game_version": record.get("ver", []),
                                 "source": record.get("src", []),
                                 "verdict": record.get("verdict")})
                rows.append((rel, line_no, line_no, "evidence", record.get("id", ""),
                             claim_text, json.dumps(row_meta, ensure_ascii=False), source_hash))
            continue
        for ch in _section_chunks(text, rel, kind, chunker_version=chunker_version):
            norm = re.sub(r"\s+", "", ch["text"])
            if len(norm) < 24 or norm in seen:
                continue  # 同一段文字在 SKILL/README 等文档里重复出现时只留第一份
            seen.add(norm)
            rows.append((ch["path"], ch["start"], ch["end"], ch["kind"],
                         ch["heading"], ch["text"], json.dumps(doc_meta, ensure_ascii=False), source_hash))
    for rel, text in data_summaries:  # 00-data 摘要按 data 类型入库，便于精确查数值
        for ch in _section_chunks(text, rel, "data", chunker_version=chunker_version):
            norm = re.sub(r"\s+", "", ch["text"])
            if len(norm) < 24 or norm in seen:
                continue
            seen.add(norm)
            record_text, metadata_text = _data_summary_index_fields(ch)
            if not record_text.strip():
                continue
            raw_path = KNOWLEDGE_DIR / rel
            try:
                source_hash = hashlib.sha256(raw_path.read_bytes()).hexdigest()
            except OSError:
                source_hash = ""
            data_meta = _metadata_for(raw_path, "knowledge/" + rel, source_hash, metadata)
            rows.append(("knowledge/" + ch["path"], ch["start"], ch["end"], "data",
                         metadata_text, record_text,
                         json.dumps(data_meta, ensure_ascii=False), source_hash))
    if not rows:
        raise SystemExit("no corpus files found")

    model = _embedder()
    vecs = []
    B = 32
    for i in range(0, len(rows), B):
        batch = [r[5] for r in rows[i:i + B]]
        vecs.extend(model.embed(batch))
    import numpy as np
    conn.executemany(
        "INSERT INTO chunks(path,start,end,kind,heading,text,vec,meta_json,content_hash) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        [(r[0], r[1], r[2], r[3], r[4], r[5],
          np.asarray(v, dtype="float32").tobytes(), r[6], r[7])
         for r, v in zip(rows, vecs)])
    conn.execute("INSERT INTO fts(rowid,text,heading,path) SELECT id,text,heading,path FROM chunks")
    corpus_manifest = knowledge_corpus.digest(corpus_records(strict=False))
    try:
        import subprocess
        revision = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                                  check=True, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace").stdout.strip()
        dirty = bool(subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain"],
                                    check=True, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace").stdout.strip())
    except Exception:
        revision = "unknown"
        dirty = True
    conn.executemany("INSERT INTO index_meta(key,value) VALUES (?,?)", [
        ("schema_version", "2"), ("chunker_version", chunker_version),
        ("embedding_model", EMB_MODEL), ("embedding_dimensions", str(len(vecs[0]))),
        ("corpus_manifest_sha256", corpus_manifest), ("source_revision", revision),
        ("source_worktree_dirty", "1" if dirty else "0"),
        ("data_record_text_version", "record-content-v2"),
    ])
    conn.commit()
    n = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
    stats = {"chunks": n, "files": len({r[0] for r in rows}),
             "data_tables": len(data_summaries), "output": str(output),
             "corpus_manifest_sha256": corpus_manifest, "source_revision": revision,
             "source_worktree_dirty": dirty}
    return stats


def _knowledge_request(operation, *, timeout):
    from mlog_resource_scheduler import ResourceRequest, current_resource_principal
    return ResourceRequest(task_id="kb-" + uuid.uuid4().hex,
                           principal=current_resource_principal() or "knowledge-service",
                           resource_type="knowledge", resource_id=str(DB_PATH.resolve()),
                           operation=operation, timeout=timeout,
                           capacity=4 if operation == "read" else 1, queue_limit=8)


def build(quiet: bool = False, output: Path | None = None,
                   *, corpus_version: str | None = None) -> dict:
    from mlog_resource_scheduler import SCHEDULER
    with SCHEDULER.hold(_knowledge_request("write", timeout=120)):
        if corpus_version is None:
            return _build_unlocked(quiet, output)
        return _build_unlocked(quiet, output, corpus_version=corpus_version)


def validate_corpus_source(pin: knowledge_corpus.CorpusPin) -> str:
    declared = knowledge_corpus.source_version(ROOT)
    if declared is not None and declared != pin.version:
        raise ValueError("selected corpus does not match the source version")
    if (ROOT / "RELEASE-METADATA.json").is_file():
        from verify_knowledge_corpus import verify
        verify(ROOT, pin.version)
        return json.loads((ROOT / "RELEASE-METADATA.json").read_text(encoding="utf-8"))["source_revision"]
    pin.validate(corpus_records())
    pin.validate_retrieval_inputs(ROOT)
    return knowledge_corpus.clean_revision(ROOT)


def admit_index(conn: sqlite3.Connection) -> str | None:
    """Validate on the same read transaction used to retrieve rows."""
    try:
        declared = knowledge_corpus.source_version(ROOT)
        has_metadata = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='index_meta'").fetchone()
        meta = dict(conn.execute("SELECT key,value FROM index_meta")) if has_metadata else {}
        version = meta.get("corpus_version")
        if declared is None and version is None and knowledge_corpus.legacy_only():
            return None  # Explicit compatibility for pre-versioned source and indexes.
        selected = declared or version or knowledge_corpus.LEGACY_VERSION
        pin = knowledge_corpus.select(selected)
        pin.validate_index(meta, validate_corpus_source(pin))
        return pin.version
    except (OSError, ValueError, TypeError, KeyError, AttributeError, SystemExit, sqlite3.Error) as exc:
        raise knowledge_corpus.CorpusIntegrityError(str(exc)) from exc


def _open() -> sqlite3.Connection:
    if not DB_PATH.exists():
        if knowledge_corpus.source_version(ROOT) is not None or not knowledge_corpus.legacy_only():
            raise knowledge_corpus.CorpusIntegrityError("versioned corpus requires a verified index")
        raise SystemExit("no index yet: python tools/kb.py build")
    conn = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        conn.execute("BEGIN")
        admit_index(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _fts_query(q: str) -> str:
    """Make a trigram-FTS disjunction from query terms, not one exact sentence.

    The previous implementation quoted the entire natural-language question;
    SQLite then required that exact character sequence in one chunk, which made
    sparse retrieval nearly useless for paraphrases. Three-character CJK grams
    match the FTS tokenizer; longer ASCII identifiers remain whole terms.
    """
    q = q.strip()
    if not q:
        return ""
    terms: list[str] = []
    for run in re.findall(r"[\u3400-\u9fff]+", q):
        if len(run) >= 3:
            terms.extend(run[i:i + 3] for i in range(len(run) - 2))
    terms.extend(t for t in re.findall(r"[@A-Za-z_][@A-Za-z0-9_.:-]*", q) if len(t) >= 3)
    unique = []
    seen = set()
    for term in terms:
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            unique.append(term)
    if not unique:
        return ""
    return " OR ".join('"' + term.replace('"', '""') + '"' for term in unique[:48])


_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*(?::\d+(?:-\d+)?)?")


def _ident_terms(q: str) -> list[str]:
    """题面里的 ASCII 标识符（LExecutor.java / ConsumePower.java:10 / powerProduction）。

    trigram FTS 能精确匹配这些 token，dense 向量会把它们稀释 —— C 开关就是给它们加权。
    """
    out = []
    for m in _IDENT.finditer(q):
        t = m.group(0)
        if len(t) < 3 or not (t[0].isalpha() or t[0] == "_"):
            continue
        if ("." in t) or (":" in t) or ("_" in t) or re.search(r"[a-z][A-Z]", t) or t[0].isupper():
            out.append(t)
    seen, res = set(), []
    for t in out:
        if t.lower() not in seen:
            seen.add(t.lower())
            res.append(t)
    return res[:6]


def _scope_clause(kind: str | None, scope: str = "knowledge") -> tuple[str, tuple]:
    """Select only the knowledge corpus; repository code has its own index."""
    conds, args = [], []
    if kind:
        conds.append("kind = ?")
        args.append(kind)
    if ONLY_KNOWLEDGE and not kind and scope == "knowledge":
        conds.append("(path LIKE 'knowledge/%' OR path LIKE '00-data/%')")
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    return where, tuple(args)


def _fts_column_match_ids(conn: sqlite3.Connection, query: str,
                          column: str, candidate_ids: set[int]) -> set[int]:
    """Return candidate chunks with a lexical match in one FTS column."""
    if column != "text" or not candidate_ids:
        return set()
    fq = _fts_query(query)
    if not fq:
        return set()
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS kb_match_candidate_ids (id INTEGER PRIMARY KEY)")
    conn.execute("DELETE FROM kb_match_candidate_ids")
    conn.executemany("INSERT INTO kb_match_candidate_ids(id) VALUES (?)",
                     ((int(cid),) for cid in candidate_ids))
    try:
        return {int(row[0]) for row in conn.execute(
            "SELECT fts.rowid FROM fts JOIN kb_match_candidate_ids c ON c.id=fts.rowid "
            "WHERE fts MATCH ?", (f"{column} : ({fq})",))}
    except sqlite3.Error:
        # Failure to prove a content-column match must never authorize a ref.
        return set()


def _sparse(conn, query: str, candidates: int,
            allowed_ids: set[int] | None = None,
            boost_queries: list[tuple[str, ...]] | None = None) -> list[tuple[int, float]]:
    """Run FTS ranking within the already-filtered corpus candidate set.

    Filtering after LIMIT is incorrect: out-of-scope code can consume all sparse
    slots before Python drops it. A temp scope table makes SQLite apply the same
    scope before ranking and LIMIT, without a giant IN (...) placeholder list.
    """
    if allowed_ids is not None:
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS kb_scope_ids(id INTEGER PRIMARY KEY)")
        conn.execute("DELETE FROM kb_scope_ids")
        conn.executemany("INSERT INTO kb_scope_ids(id) VALUES (?)",
                         ((int(cid),) for cid in allowed_ids))
        join = " JOIN kb_scope_ids s ON s.id=fts.rowid"
    else:
        join = ""
    got: dict[int, tuple[float, float]] = {}
    fq = _fts_query(query)
    if fq:
        try:
            for rid, s in conn.execute(
                    "SELECT fts.rowid, bm25(fts) FROM fts" + join +
                    " WHERE fts MATCH ? ORDER BY bm25(fts) LIMIT ?",
                    (fq, candidates)):
                got[rid] = (1.0, float(s))
        except sqlite3.OperationalError:
            pass
    if ASCII_BOOST:  # C：标识符单独再查一次，权重 ×2（加权 bm25 取更负者）
        ids = _ident_terms(query)
        if ids:
            sub = " OR ".join('"' + t.replace('"', '""') + '"' for t in ids)
            try:
                for rid, s in conn.execute(
                        "SELECT fts.rowid, bm25(fts) FROM fts" + join +
                        " WHERE fts MATCH ? ORDER BY bm25(fts) LIMIT ?",
                        (sub, candidates)):
                    if rid in got:
                        got[rid] = (2.0, min(got[rid][1], float(s)))
                    else:
                        got[rid] = (2.0, float(s))
            except sqlite3.OperationalError:
                pass
    for terms in boost_queries or []:
        tokens = [term for term in terms if isinstance(term, str) and len(term) >= 3]
        if len(tokens) < 2:
            continue
        conjunction = " AND ".join('"' + term.replace('"', '""') + '"'
                                    for term in tokens)
        try:
            for rid, score in conn.execute(
                    "SELECT fts.rowid, bm25(fts) FROM fts" + join +
                    " WHERE fts MATCH ? ORDER BY bm25(fts) LIMIT ?",
                    (conjunction, candidates)):
                if rid in got:
                    got[rid] = (2.0, min(got[rid][1], float(score)))
                else:
                    got[rid] = (2.0, float(score))
        except sqlite3.OperationalError:
            pass
    best: dict[int, float] = {}
    weight: dict[int, float] = {}
    for rid, (w, s) in got.items():
        sc = w * s
        if rid not in best or sc < best[rid]:
            best[rid] = sc
            weight[rid] = w
    ordered = sorted(best, key=lambda r: best[r])[:candidates]
    return [(rid, weight[rid]) for rid in ordered]


def _search_unlocked(query: str, k: int = 6, kind: str | None = None,
                     rerank: bool = False, candidates: int | None = None,
                     *, scope: str = "knowledge", version: str | None = None,
                     domain: str | None = None, status: str | None = None,
                     mode: str | None = None) -> list[dict]:
    """A/B/C 策略：限定知识域、保留独立 Chunk、对标识符加权。

    返回项里的 score 是 RRF 融合分（名次派生，区分度天生只有百分之几），sim 是与问题的
    余弦相似度（可读的相关性），二者用途不同：排序看 score，判断「像不像」看 sim。
    """
    conjunctive_boosts = []
    if cjken is not None:
        conjunctive_boosts = [terms for _phrase, terms in
                              cjken.conjunctive_matches(query)]
        query = cjken.expand(query)[0]
    if scope not in ("knowledge", "all"):
        raise ValueError("scope must be knowledge or all")
    retrieval_mode = mode or MODE
    if candidates is None:
        candidates = CANDIDATES
    conn = _open()
    try:
        index_features = dict(conn.execute("SELECT key,value FROM index_meta"))
    except sqlite3.Error:
        index_features = {}
    where, args = _scope_clause(kind, scope)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(chunks)")}
    select_meta = ",meta_json,content_hash" if {"meta_json", "content_hash"} <= columns else ",NULL,NULL"
    rows = conn.execute(f"SELECT id,path,start,end,kind,heading,text,vec{select_meta} FROM chunks{where}",
                        args).fetchall()
    meta_map = _corpus_metadata()
    filtered = []
    for row in rows:
        try:
            row_meta = json.loads(row[8]) if row[8] else {}
        except (TypeError, ValueError):
            row_meta = {}
        source_meta = meta_map.get(row[1], {})
        merged = {**source_meta, **row_meta}
        if scope == "knowledge" and not (row[1].startswith("knowledge/") or row[1].startswith("00-data/")):
            continue
        if scope == "all" and row[4] == "code":
            continue
        versions = merged.get("game_version") or merged.get("ver", [])
        if isinstance(versions, str):
            versions = [versions]
        if version and not _version_matches(version, versions):
            continue
        if domain and str(merged.get("domain", "")).casefold() != domain.casefold():
            continue
        if status and str(merged.get("status", "")).casefold() != status.casefold():
            continue
        filtered.append(row)
    rows = filtered
    if not rows:
        conn.close()
        return []
    if retrieval_mode == "sparse":
        rows = [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], b"", r[8], r[9])
                for r in rows]
    by_id = {r[0]: r for r in rows}
    dense: list[int] = []
    sparse: list[tuple[int, float]] = []
    sims = None
    if retrieval_mode in ("hybrid", "dense"):
        import numpy as np
        qv = np.asarray(next(iter(_embedder().embed([query]))), dtype="float32")
        mat = np.frombuffer(b"".join(r[7] for r in rows), dtype="float32").reshape(len(rows), -1)
        sims = mat @ qv / (np.linalg.norm(mat, axis=1) * np.linalg.norm(qv) + 1e-9)
        dense = list(np.argsort(-sims)[:candidates])
    if retrieval_mode in ("hybrid", "sparse"):
        sparse = _sparse(conn, query, candidates,
                         allowed_ids={r[0] for r in rows},
                         boost_queries=conjunctive_boosts)
    candidate_ids = {rows[i][0] for i in dense}
    candidate_ids.update(cid for cid, _weight in sparse if cid in by_id)
    data_candidate_ids = {cid for cid in candidate_ids if by_id[cid][4] == "data"}
    record_content_match_ids = (
        _fts_column_match_ids(conn, query, "text", data_candidate_ids)
        if index_features.get("data_record_text_version") == "record-content-v2"
        else set())
    conn.close()
    # RRF 的分数是「名次倒数」(1/(60+rank))，同分区分度必然只有百分之几 —— 报告里那串
    # 0.0159/0.0167 就是名次 60 前后的倒数，不是置信度。真要一个能读的数字，得看余弦：
    # 这里顺手把每条命中块与问题的余弦相似度捎出来（只用于显示，不参与排序）。
    sim_by_id = ({rows[i][0]: float(sims[i]) for i in range(len(rows))}
                 if sims is not None else {})

    wd = ASCII_DENSE_WEIGHT if ASCII_BOOST else 1.0
    fused: dict[int, float] = {}
    for rank, i in enumerate(dense):
        cid = rows[i][0]
        fused[cid] = fused.get(cid, 0.0) + wd / (60 + rank)
    for rank, (cid, w) in enumerate(sparse):
        if cid in by_id:
            fused[cid] = fused.get(cid, 0.0) + w / (60 + rank)

    def _score(cid: int) -> float:
        return fused[cid] * _row_weight(by_id[cid])

    scores = {cid: _score(cid) for cid in fused}
    if rerank and fused:
        try:
            rr = _reranker()
            ids = sorted(fused, key=lambda c: -scores[c])[:candidates]
            vals = list(rr.rerank(query, [by_id[c][6] for c in ids]))
            for cid, v in zip(ids, vals):
                scores[cid] = float(v) * _row_weight(by_id[cid])
        except Exception as exc:  # rerank is optional
            print(f"rerank skipped: {exc}", file=sys.stderr)

    ordered = sorted(fused, key=lambda c: -scores[c])[:k]
    out = []
    for cid in ordered:
        r = by_id[cid]
        item = {"path": r[1], "start": r[2], "end": r[3], "kind": r[4],
                "heading": r[5], "text": r[6], "score": round(scores[cid], 4),
                "sim": round(sim_by_id.get(cid, 0.0), 3),
                **_result_metadata(r)}
        if r[4] == "data":
            item["record_content_match"] = cid in record_content_match_ids
        out.append(item)
    return out


def _result_metadata(row) -> dict:
    try:
        meta = json.loads(row[8]) if row[8] else {}
    except (TypeError, ValueError):
        meta = {}
    base = _corpus_metadata().get(row[1], {})
    merged = {**base, **meta}
    return {"title": merged.get("title"), "document_id": merged.get("document_id"),
            "domain": merged.get("domain"), "status": merged.get("status"),
            "confidence": merged.get("confidence"),
            "game_version": merged.get("game_version", merged.get("ver", [])),
            "source": merged.get("src", merged.get("source")),
            "content_hash": merged.get("content_hash") or row[9]}


def search(query: str, k: int = 6, kind: str | None = None,
           rerank: bool = False, candidates: int | None = None, *,
           scope: str = "knowledge", version: str | None = None,
           domain: str | None = None, status: str | None = None,
           mode: str | None = None) -> list[dict]:
    if kind == "code":
        # Backward-compatible CLI path, now backed by the independent Python
        # AST repository index instead of the Knowledge DB.
        import repo_index
        return repo_index.search(query, k=k, root=ROOT)
    from mlog_resource_scheduler import SCHEDULER
    request = _knowledge_request("read", timeout=30)
    if mode is not None and mode not in ("hybrid", "dense", "sparse"):
        raise ValueError("mode must be hybrid, dense or sparse")
    if SCHEDULER.owns_current_resource("knowledge", request.resource_id):
        return _search_unlocked(query, k, kind, rerank, candidates,
                                scope=scope, version=version, domain=domain, status=status,
                                mode=mode)
    with SCHEDULER.hold(request):
        return _search_unlocked(query, k, kind, rerank, candidates,
                                scope=scope, version=version, domain=domain, status=status,
                                mode=mode)


def _format(results: list[dict]) -> str:
    lines = []
    for i, r in enumerate(results, 1):
        snippet = " ".join(r["text"].split())
        if len(snippet) > 420:
            snippet = snippet[:420] + "…"
        head = f" — {r['heading']}" if r["heading"] else ""
        # score 是名次派生的（RRF），sim 才是余弦：看相关性读后者。
        lines.append(f"[{i}] {r['path']}:{r['start']}-{r['end']}{head}"
                     f"  score={r['score']} sim={r.get('sim', 0.0):.3f}")
        lines.append(f"    {snippet}")
    return "\n".join(lines) if lines else "(no results)"


# ---------------------------------------------------------------- MCP
def serve() -> None:
    """Minimal MCP stdio server exposing the kb_search tool."""
    _embedder()  # warm up before answering
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            method = msg.get("method")
            mid = msg.get("id")
            if method == "initialize":
                result = {"protocolVersion": "2024-11-05",
                          "capabilities": {"tools": {}},
                          "serverInfo": {"name": "mlog-kb", "version": "0.1.0"}}
            elif method == "tools/list":
                result = {"tools": [{
                    "name": "kb_search",
                    "description": "Search this repo's mlog docs and tool sources (hybrid dense+BM25; optional cross-encoder rerank).",
                    "inputSchema": {"type": "object", "properties": {
                        "query": {"type": "string"},
                        "k": {"type": "integer", "default": 6},
                        "kind": {"type": "string", "enum": ["doc", "data", "code"]}},
                        "required": ["query"]}}]}
            elif method == "tools/call":
                params = msg.get("params", {})
                if params.get("name") != "kb_search":
                    raise ValueError(f"unknown tool: {params.get('name')}")
                args = params.get("arguments", {})
                res = search(str(args.get("query", "")), int(args.get("k", 6)),
                             args.get("kind"), rerank=bool(args.get("rerank", False)))
                result = {"content": [{"type": "text", "text": _format(res)}],
                          "isError": False}
            elif method in ("notifications/initialized", "notifications/cancelled"):
                continue
            else:
                result = {}
            if mid is not None:
                print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": result},
                                 ensure_ascii=False), flush=True)
        except Exception as exc:
            msg = str(exc)
            if os.environ.get("KB_DEBUG"):
                import traceback
                msg = traceback.format_exc()
            print(json.dumps({"jsonrpc": "2.0", "id": locals().get("mid"),
                              "error": {"code": -32000, "message": msg}},
                             ensure_ascii=False), flush=True)


# ---------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    bp = sub.add_parser("build")
    bp.add_argument("--output", type=Path, default=None,
                    help="staging database path (defaults to out/_kb/staging/kb.sqlite3)")
    bp.add_argument("--corpus-version", help="validate against a reviewed corpus version")
    sp = sub.add_parser("search")
    sp.add_argument("query")
    sp.add_argument("-k", type=int, default=6)
    sp.add_argument("--kind", choices=["doc", "data", "code"])
    sp.add_argument("--version", help="filter knowledge by game version")
    sp.add_argument("--domain", help="filter knowledge by domain")
    sp.add_argument("--status", help="filter knowledge by document status")
    sp.add_argument("--rerank", action="store_true",
                    help="cross-encoder rerank (off by default: bge-reranker-base is weak on short Chinese queries)")
    sub.add_parser("serve")
    sub.add_parser("stats")
    args = ap.parse_args(argv)

    if args.cmd == "build":
        build(output=args.output, corpus_version=args.corpus_version)
        return 0
    if args.cmd == "serve":
        serve()
        return 0
    if args.cmd == "stats":
        if not DB_PATH.exists():
            print("no index yet: run `python tools/kb.py build` first")
            return 1
        with sqlite3.connect(DB_PATH) as cx:
            n = cx.execute("select count(*) from chunks").fetchone()[0]
            files = cx.execute("select count(distinct path) from chunks").fetchone()[0]
            kinds = dict(cx.execute("select kind, count(*) from chunks group by kind").fetchall())
            files_by_kind = {k: cx.execute("select count(distinct path) from chunks where kind=?",
                                           (k,)).fetchone()[0] for k in kinds}
            try:
                metadata = dict(cx.execute("select key, value from index_meta"))
            except sqlite3.OperationalError:
                metadata = {"schema": "legacy", "provenance": "unavailable"}
        print(json.dumps({"chunks": n, "files": files, "kinds": kinds,
                          "files_by_kind": files_by_kind,
                          "data_tables": files_by_kind.get("data", 0),
                          "index_meta": metadata}, ensure_ascii=False))
        return 0
    res = search(args.query, args.k, args.kind, rerank=args.rerank,
                 version=args.version, domain=args.domain, status=args.status)
    print(_format(res))
    # 默认只检索 knowledge/：像「Server abspath」「mirror 同步」这类问工具实现的问题，
    # 在这个档下最高余弦也只有 0.4 上下，返回的全是近义词邻居 —— 与其让人以为库里没写，
    # 不如直接提示怎么放开范围。
    if ONLY_KNOWLEDGE and not args.kind:
        top = max((r.get("sim", 0.0) for r in res), default=0.0)
        if top < 0.45:
            print("  (hint: 默认只检索 knowledge/；问 Python 实现请用独立的 --kind code，"
                  "外部技术文档可用 --kind doc)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
