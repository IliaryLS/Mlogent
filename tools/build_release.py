"""Build the release assets: four packages plus a checksum file.

Why packages instead of one zip
-------------------------------
The audiences do not overlap.  An agent harness wants the *skills* (a drop-in
directory).  A person writing mlog wants the *toolchain* (pure Python, runs
offline).  Someone quoting a fact wants the *knowledge* base (mother document +
data tables + evidence).  Someone deploying the MCP server wants neither tests
nor docs, but does want the service files.  Shipping one 6 MB zip makes all four
people download the other three audiences' files.

What is deliberately not in any package
---------------------------------------
* `logic-corpus/` (12.8 MB) and the vendored `Mindustry-Source/` / `Arc-Source/`
  trees: they are reference material for the anchors, and the toolchain works
  without them (`claims.py` treats them as external and only checks the shape).
* The Mindustry server jar and a JRE: licensing plus 150 MB.  `mlogsim` explains
  how to point at your own (`MLOGSIM_JAR` / `MLOGSIM_JAVA`).
* Private notes and personal data (`docs/联机调试世界.md`, `Mlog辅助-*`,
  `maps/大肥鱼的调试世界.msav`): not ours to publish.

Every file comes from `git ls-files`, so a package can never contain an
untracked leftover, and zips are written with a fixed timestamp so two builds of
the same commit produce the same bytes.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist", "release")
EPOCH = (2026, 11, 18, 0, 0, 0)


def tracked() -> list[str]:
    out = subprocess.run(["git", "-C", ROOT, "ls-files", "-z"],
                         stdout=subprocess.PIPE, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def keep_dev(rel: str) -> bool:
    """`tools/dev/` holds one-off probes; only the tools that ship are kept."""
    if not rel.startswith("tools/dev/"):
        return True
    return rel in ("tools/dev/README.md", "tools/dev/dump_game.py",
                   "tools/dev/bench.py", "tools/dev/fix_skill_links.py")


PACKAGES = {
    "toolchain": {
        "title": "mlog toolchain (pure Python)",
        "summary": "Static analysis, decoding, generation, scenario runs, differential "
                   "checks and the benchmark harness. No game install, no jar, no "
                   "third-party packages: `python gate.py` should pass everything that "
                   "does not need the Java executor.",
        "pick": lambda rel: (
            rel.startswith(("tools/", "rules/", "data/", "tests/", "docs/",
                            "scenes/", "bench/", "deploy/"))
            or rel in ("README.md", "README.zh-CN.md", "LICENSE", "CHANGELOG.md", "gate.py",
                       "MANIFEST.repo.sha256", ".gitattributes", ".dockerignore")
        ) and keep_dev(rel),
    },
    "knowledge": {
        "title": "mlog knowledge base",
        "summary": "The mother document for Mindustry mlog facts: 130+ articles, 12 "
                   "canonical data tables, 85 claims with anchored evidence, plus the "
                   "game data tables the generators read. Point `tools/kb.py` at this "
                   "directory to build a local index.",
        "pick": lambda rel: rel.startswith(("knowledge/", "data/game/")),
    },
    "skills": {
        "title": "agent skills (drop-in)",
        "summary": "Two skill packs for a DSH-style harness. Copy `mlog-agentskill/` "
                   "and `mindustry-blueprint/` into `~/.dsh/skills/` and the tools "
                   "inside each are self-contained.",
        "pick": lambda rel: rel.startswith(".dsh/skills/"),
        "strip": ".dsh/skills/",
    },
    "mcp": {
        "title": "MCP server (deployable)",
        "summary": "The HTTP form of the MCP server plus everything it reads: `tools/`, "
                   "`rules/`, `data/`, `knowledge/` (for `mlog_kb`), and the systemd "
                   "unit / Dockerfile / reverse-proxy notes under `deploy/`. No tests: a "
                   "server needs the interpreter and its data, and `mlog_doctor` says "
                   "what is missing. "
                   "Start with `python tools/mlog_mcp_http.py --port 8765 --token ...`.",
        # knowledge/ is here because `mlog_kb` reads it: a server that answers
        # "what is core-shard called in Chinese" needs the articles, and the
        # whole base is 1.35 MB -- cheaper than a tool that always returns zero.
        "pick": lambda rel: (
            rel.startswith(("tools/", "rules/", "data/", "deploy/", "knowledge/", "docs/",
                            "Logic/", "dsh-preset-mlog/", "mindustry-blueprint/"))
            or rel in ("README.md", "README.zh-CN.md", "LICENSE", "CHANGELOG.md", "SECURITY.md",
                       "docs/MCP部署.md", ".dockerignore")
        ) and keep_dev(rel),
    },
}


SCRUB = [
    ("F:\\OneDrive\\桌面\\AtomicStates", "<repo>"),
    ("F:/OneDrive/桌面/AtomicStates", "<repo>"),
    ("F:\\OneDrive\\文档\\deepseek-harness\\default-workspace\\kb-stage", "<stage>"),
    ("F:/OneDrive/文档/deepseek-harness/default-workspace/kb-stage", "<stage>"),
    ("F:\\\\OneDrive\\\\桌面\\\\AtomicStates", "<repo>"),
    ("F:\\\\OneDrive\\\\文档\\\\deepseek-harness\\\\default-workspace\\\\kb-stage",
     "<stage>"),
    ("C:\\\\Users\\\\lliary", "<home>"),
    ("F:/nonexistent-corpus", "<no-corpus>"),
    ("C:\\Users\\lliary", "<home>"),
    ("C:/Users/lliary", "<home>"),
]


def scrub(text: str) -> str:
    for old, new in SCRUB:
        text = text.replace(old, new)
    return text


def write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _selected_corpus_version(corpus_version: str | None = None, root: Path | None = None) -> str:
    import knowledge_corpus

    if corpus_version is not None:
        knowledge_corpus.select(corpus_version)
        return corpus_version
    source = Path(ROOT) if root is None else root
    return knowledge_corpus.source_version(source) or knowledge_corpus.LEGACY_VERSION


def knowledge_source_records(corpus_version: str | None = None) -> list[tuple[str, str]]:
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import kb
    import knowledge_corpus

    corpus_version = _selected_corpus_version(corpus_version)
    records = kb.corpus_records(Path(ROOT))
    pin = knowledge_corpus.select(corpus_version)
    pin.validate(records)
    pin.validate_retrieval_inputs(Path(ROOT))
    return records


def write_knowledge_manifest(stage: str, records: list[tuple[str, str]],
                             expected_snapshot: str, corpus_version: str | None = None) -> str:
    import knowledge_corpus
    corpus_version = _selected_corpus_version(corpus_version, Path(stage))
    pin = knowledge_corpus.select(corpus_version)
    snapshot = pin.validate(records)
    if snapshot != expected_snapshot:
        raise ValueError("packaged source corpus differs from the selected snapshot")
    lines = [f"{digest}  {path}" for path, digest in sorted(records)]
    manifest = "\n".join(lines) + "\n"
    binding = (f"frozen_b2_sha256 {snapshot}" if corpus_version == knowledge_corpus.LEGACY_VERSION
               else f"corpus_version {corpus_version}")
    write(os.path.join(stage, "KNOWLEDGE-CORPUS.sha256"),
          f"corpus_sha256 {snapshot}\nfile_count {len(records)}\n{binding}\n\n{manifest}")
    return snapshot


def source_revision() -> tuple[str, bool]:
    revision = subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"],
                              check=True, capture_output=True, text=True,
                              encoding="utf-8", errors="replace").stdout.strip()
    dirty = bool(subprocess.run(["git", "-C", ROOT, "status", "--porcelain"],
                                check=True, capture_output=True, text=True,
                                encoding="utf-8", errors="replace").stdout.strip())
    if len(revision) != 40 or any(ch not in "0123456789abcdef" for ch in revision.lower()):
        raise SystemExit(f"release source revision is not a full Git object ID: {revision!r}")
    return revision, dirty


def write_release_metadata(stage: str, revision: str, dirty: bool, corpus_sha256: str,
                           corpus_version: str | None = None) -> None:
    corpus_version = _selected_corpus_version(corpus_version)
    metadata = {
        "schema": "mlogent-release-metadata/v1",
        "source_revision": revision,
        "source_worktree_dirty": dirty,
        "knowledge_corpus_sha256": corpus_sha256,
        "knowledge_corpus_version": corpus_version,
    }
    write(os.path.join(stage, "RELEASE-METADATA.json"),
          json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")


def verify_knowledge_tree(root: str, records: list[tuple[str, str]], expected_snapshot: str,
                          corpus_version: str | None = None) -> None:
    """Check manifest hashes and every file/directory reference in index.json."""
    base = Path(root).resolve()
    corpus_version = _selected_corpus_version(corpus_version, base)
    expected = dict(records)
    from verify_knowledge_corpus import verify
    if verify(base, corpus_version) != (expected_snapshot, len(records)):
        raise SystemExit("MCP extracted corpus does not match the selected source snapshot")
    index_path = base / "knowledge/index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    articles = [article.get("path") for domain in index.get("domains", [])
                for article in domain.get("articles", []) if isinstance(article.get("path"), str)]
    data_paths = [entry.get("path") for entry in index.get("data", [])
                  if isinstance(entry.get("path"), str)]
    for rel in articles + data_paths:
        if rel not in expected or not (base / rel).is_file():
            raise SystemExit(f"MCP package has a missing or unmanifested index reference: {rel}")
    for key in ("evidence",):
        for entry in index.get(key, []):
            rel = entry.get("path") if isinstance(entry, dict) else None
            if isinstance(rel, str) and not (base / rel).is_file():
                raise SystemExit(f"MCP package has a missing {key} reference: {rel}")
    for entry in index.get("evidence_dirs", []):
        rel = entry.get("path") if isinstance(entry, dict) else None
        if isinstance(rel, str) and not (base / rel).is_dir():
            raise SystemExit(f"MCP package has a missing evidence directory: {rel}")


def verify_mcp_archive(archive: str, records: list[tuple[str, str]], expected_snapshot: str,
                       corpus_version: str | None = None) -> None:
    """Verify archive names, UTF-8 entries, source hashes, and extracted paths."""
    expected = dict(records)
    with tempfile.TemporaryDirectory(prefix="mcp-archive-verify-") as tmp:
        with zipfile.ZipFile(archive) as zf:
            bad = zf.testzip()
            if bad:
                raise SystemExit(f"MCP archive CRC failure: {bad}")
            names = set(zf.namelist())
            absent = sorted(set(expected) - names)
            if absent:
                raise SystemExit(f"MCP archive is missing corpus files: {absent[:8]}")
            for name, digest in records:
                info = zf.getinfo(name)
                if any(ord(char) > 127 for char in name) and not (info.flag_bits & 0x800):
                    raise SystemExit(f"MCP archive lacks UTF-8 filename flag: {name!r}")
                if hashlib.sha256(zf.read(info)).hexdigest() != digest:
                    raise SystemExit(f"MCP archive corpus hash mismatch: {name}")
            zf.extractall(tmp)
        for name, digest in records:
            path = Path(tmp, name)
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise SystemExit(f"MCP extracted corpus mismatch: {name}")
        verify_knowledge_tree(tmp, records, expected_snapshot, corpus_version)


def build(name: str, spec: dict, version: str, vdir: str, files: list[str], *,
          corpus_version: str | None = None) -> str:
    corpus_version = _selected_corpus_version(corpus_version)
    picked = [f for f in files if spec["pick"](f)]
    if not picked:
        raise SystemExit("package %s is empty -- the filter is wrong" % name)
    stage = tempfile.mkdtemp(prefix="rel-%s-" % name)
    try:
        corpus_records = knowledge_source_records(corpus_version) if name == "mcp" else []
        corpus_paths = {path for path, _digest in corpus_records}
        if name == "skills":
            sys.path.insert(0, os.path.join(ROOT, "tools"))
            import build_skills
            generated = Path(stage) / "generated"
            build_skills.build(generated)
            build_skills.verify(generated)
            for child in generated.iterdir():
                shutil.move(str(child), os.path.join(stage, child.name))
            generated.rmdir()
            picked = []
        prefix = spec.get("strip", "")
        for rel in picked:
            src = os.path.join(ROOT, rel)
            dst = os.path.join(stage, rel[len(prefix):] if prefix and rel.startswith(prefix) else rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            data = Path(src).read_bytes()
            if b"\0" not in data[:4096]:
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    pass
                else:
                    # Source manifests are content-addressed. Rewriting a path
                    # inside a corpus document would make the packaged corpus
                    # disagree with its SQLite index.
                    fixed = text if rel in corpus_paths else scrub(text)
                    if fixed != text:
                        data = fixed.encode("utf-8")
            with open(dst, "wb") as fh:
                fh.write(data)
        # Path scrubbing changes exported bytes; its integrity manifest must
        # describe the exported tree, rather than the original source checkout.
        if os.path.isfile(os.path.join(stage, 'MANIFEST.repo.sha256')):
            sys.path.insert(0, os.path.join(ROOT, 'tools'))
            import check_manifest
            write(os.path.join(stage, 'MANIFEST.repo.sha256'),
                  check_manifest.build(Path(stage)))
        expected_snapshot = None
        if name == "mcp":
            import knowledge_corpus
            expected_snapshot = knowledge_corpus.select(corpus_version).sha256
            write_knowledge_manifest(stage, corpus_records, expected_snapshot, corpus_version)
            revision, dirty = source_revision()
            write_release_metadata(stage, revision, dirty, expected_snapshot, corpus_version)
            verify_knowledge_tree(stage, corpus_records, expected_snapshot, corpus_version)
        file_count = sum(len(names) for _, _, names in os.walk(stage))
        write(os.path.join(stage, "PACKAGE.txt"),
              "package : %s\nversion : %s\ntitle   : %s\nfiles   : %d\n\n%s\n\n"
              "verify  : sha256sum -c SHA256SUMS.txt   (from the download directory)\n"
              "note    : local paths in the evidence logs are rewritten to <repo>/<home>/<stage>\n"
              "repo    : https://github.com/EnernalIliary/Mlogent\n"
              % (name, version, spec["title"], file_count, spec["summary"]))
        out = os.path.join(vdir, "mlog-agent-%s-%s.zip" % (version, name))
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for dirpath, _dirs, names in os.walk(stage):
                _dirs.sort()
                for fn in sorted(names):
                    full = os.path.join(dirpath, fn)
                    rel = os.path.relpath(full, stage).replace("\\", "/")
                    info = zipfile.ZipInfo(rel, date_time=EPOCH)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = 0o644 << 16
                    with open(full, "rb") as fh:
                        zf.writestr(info, fh.read())
        if name == "mcp":
            verify_mcp_archive(out, corpus_records, expected_snapshot, corpus_version)
        return out
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def main(argv: list[str]) -> int:
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import check_manifest
    if check_manifest.verify(Path(ROOT)):
        return 1
    revision, dirty = source_revision()
    if dirty:
        print("refusing to build release from a dirty worktree", file=sys.stderr)
        return 1
    import argparse
    import knowledge_corpus
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("version", nargs="?", default="0.0.0")
    parser.add_argument("--corpus-version",
                        choices=sorted(knowledge_corpus.PINS))
    args = parser.parse_args(argv[1:])
    version = args.version
    corpus_version = _selected_corpus_version(args.corpus_version)
    vdir = os.path.join(DIST, "v%s" % version)
    os.makedirs(vdir, exist_ok=True)
    files = tracked()
    built = []
    for name, spec in PACKAGES.items():
        path = build(name, spec, version, vdir, files, corpus_version=corpus_version)
        built.append(path)
        print("%-40s %8.1f KB" % (os.path.basename(path), os.path.getsize(path) / 1024.0))
    lines = []
    for path in built:
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        lines.append("%s  %s" % (digest, os.path.basename(path)))
    write(os.path.join(vdir, "SHA256SUMS.txt"), "\n".join(lines) + "\n")
    print("wrote", os.path.join(vdir, "SHA256SUMS.txt"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
