"""Knowledge retrieval and simulator capability queries for MCP."""

from __future__ import annotations

from collections import OrderedDict, deque
from contextlib import closing, nullcontext
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import sqlite3
import subprocess
import threading
import time

_EVIDENCE_REFS: OrderedDict[str, dict] = OrderedDict()
_EVIDENCE_REFS_LOCK = threading.Lock()
_EVIDENCE_REF_TTL_SECONDS = 30 * 60
_EVIDENCE_REF_LIMIT = 256
_COMPACT_BUDGET_DEFAULT = 8192
_COMPACT_BUDGET_MAX = 32768
_READ_LINE_LIMIT = 120
_READ_BYTE_LIMIT = 32768
_READ_BYTE_DEFAULT = 4096


def _json_bytes(value) -> int:
    # Match the encoding used in mlog_mcp.handle's content.text.
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))

def fidelity(args):
    import fidelity as _fid
    action = args.get("action") or "list"
    if action == "show":
        name = args.get("capability")
        got = _fid.lookup(name or "")
        if got is None:
            raise ValueError("unknown capability %r (action=list shows the names)" % name)
        return got
    if action == "explain":
        diff = args.get("difference") or {}
        if not isinstance(diff, dict):
            raise ValueError("difference must be an object {path,left,right}")
        line = _fid.annotate(diff)
        if line is None:
            return {"capability": None, "explained": False,
                    "note": "no known boundary covers this difference: treat it as real"}
        name = str(line).split(" (", 1)[0]
        return {"capability": name, "explained": True, "line": line,
                "detail": _fid.lookup(name)}
    table = _fid.load()
    rows = table.get("entries") or []
    counts: dict[str, int] = {}
    for row in rows:
        v = row.get("verdict") or "unknown"
        counts[v] = counts.get(v, 0) + 1
    return {"count": len(rows), "counts": counts,
            "capabilities": [{"name": r.get("id"), "verdict": r.get("verdict"),
                              "scope": r.get("scope"), "note": r.get("note")}
                             for r in rows]}


_NOT_LOOKED_UP = object()


class _IndexChanged(RuntimeError):
    def __init__(self, current):
        super().__init__("Knowledge index changed before ranking")
        self.current = current


def _index_info(meta, corpus_sha):
    if meta is None:
        return {"state": "invalid", "corpus_sha256": None,
                "source_revision": None, "schema_version": None,
                "chunker_version": None, "embedding_model": None,
                "embedding_dimensions": None, "source_worktree_dirty": None}
    return {
        "state": "available" if meta.get("corpus_manifest_sha256") == corpus_sha else "stale",
        "corpus_sha256": meta.get("corpus_manifest_sha256"),
        "source_revision": meta.get("source_revision"),
        "schema_version": meta.get("schema_version"),
        "chunker_version": meta.get("chunker_version"),
        "embedding_model": meta.get("embedding_model"),
        "embedding_dimensions": meta.get("embedding_dimensions"),
        "source_worktree_dirty": meta.get("source_worktree_dirty"),
    }


def _check_index(snapshot, meta):
    current = _index_info(meta, snapshot.get("corpus_sha256"))
    if current != snapshot["index"]:
        raise _IndexChanged(current)


def _knowledge_legacy(args, *, structured_fact=_NOT_LOOKED_UP, checked_snapshot=None):
    """Use exact structured facts first, then the unified knowledge retriever."""
    import json
    from pathlib import Path
    import kb_mode
    import official_terms
    # Validate before structured lookup or the optional-runtime fallback can
    # turn an invalid explicit setting into a successful keyword response.
    requested_mode = kb_mode.configured_mode()
    query = (args.get("query") or "").strip()
    if not query:
        raise ValueError("query is required")
    k = max(1, min(int(args.get("k") or 6), 20))
    kind = args.get("kind") or "knowledge"
    version = args.get("version")
    domain = args.get("domain")
    status = args.get("status")
    rerank = args.get("rerank", False)
    if version is not None and (not isinstance(version, str) or not version.strip()):
        raise ValueError("version must be a non-empty string")
    if domain is not None and (not isinstance(domain, str) or not domain.strip()):
        raise ValueError("domain must be a non-empty string")
    if status is not None and (not isinstance(status, str) or not status.strip()):
        raise ValueError("status must be a non-empty string")
    if type(rerank) is not bool:
        raise ValueError("rerank must be a boolean")

    # Compact search already checked for a fact before gating the index.
    # A miss is also a result. Never take that result from client input.
    fact = (_structured_lookup(query, version)
            if structured_fact is _NOT_LOOKED_UP else structured_fact)
    if fact is not None:
        if domain and domain.casefold() != fact.get("domain", "data").casefold():
            return {"mode": "structured", "status": "unknown", "entity": fact.get("entity"),
                    "field": fact.get("field"), "message": "精确数值属于 data 域，不符合请求的领域过滤。"}
        if status and status.casefold() != "active":
            return {"mode": "structured", "status": "unknown", "entity": fact.get("entity"),
                    "field": fact.get("field"), "message": "精确数值数据状态为 active，不符合请求的状态过滤。"}
        return fact

    names = official_terms.lookup(query, include_turrets=any(w in query for w in ("炮台", "炮塔")))
    extra_ids = [row['id'] for row in names if row['id'] in query or row['zh_CN'] in query]
    expanded = " ".join([query, *extra_ids])

    # The product path uses the same scoped dense + FTS + RRF runtime as the
    # CLI whenever a built index is installed. Bare packages keep a stdlib-only
    # lexical fallback; absence of optional models degrades to indexed FTS.
    try:
        import kb
        index_available = kb.DB_PATH.is_file()
        options = {}
        if checked_snapshot is not None:
            if not index_available and checked_snapshot["index"]["state"] != "missing":
                raise _IndexChanged({"state": "missing"})
            options["_index_guard"] = lambda meta: _check_index(checked_snapshot, meta)
        if requested_mode is not None and not index_available:
            raise FileNotFoundError(
                f"KB_MODE={requested_mode} requires a built SQLite index; not found at {kb.DB_PATH}")
        if index_available:
            from mlog_resource_scheduler import ResourceError
            mode = requested_mode
            if mode is None:
                mode = "sparse"
                cached_model = any(kb.MODELS.glob("models--*bge-small-zh*"))
                if cached_model and kb.LIBS.is_dir():
                    mode = "hybrid"
            try:
                hits = kb.search(expanded, k=k, scope=kind, version=version,
                                 domain=domain, status=status, mode=mode, rerank=rerank, **options)
            except (_IndexChanged, ResourceError):
                raise
            except Exception:
                if requested_mode is not None or mode != "hybrid":
                    raise
                mode = "sparse"
                hits = kb.search(expanded, k=k, scope=kind, version=version,
                                 domain=domain, status=status, mode=mode, rerank=rerank, **options)
            return {"count": len(hits), "mode": mode,
                    "mode_source": "explicit" if requested_mode is not None else "auto",
                    "note": ("Dense + SQLite FTS5 fused with RRF." if mode == "hybrid" else
                             "Dense embedding retrieval only; scores are rank-derived and sim is cosine similarity."
                             if mode == "dense" else
                             "SQLite FTS5 only; explicitly configured sparse retrieval."
                             if requested_mode == "sparse" else
                             "SQLite FTS5 only; embedding runtime is unavailable."),
                    "hits": hits,
                    "official_terms": names,
                    "terminology_source": official_terms.SOURCE,
                    "terminology_policy": "Use zh_CN for vanilla prose; preserve IDs in code. "
                                          "Aliases are search aids, not official translations. "
                                          "Mod content needs its own matching locale bundle."}
    except (ImportError, OSError, ValueError, SystemExit):
        if requested_mode is not None:
            raise
        # A dependency-free Keyword fallback is valid only when the caller
        # left engine selection to automatic detection.

    import kb_grep
    hits = kb_grep.search(expanded, k=max(k, 20), include_docs=(kind == "all"))
    # Apply the same version/domain/status filters to the no-index fallback.
    try:
        import kb
        metadata = kb._corpus_metadata()
    except Exception:
        metadata = {}
    filtered = []
    for hit in hits:
        meta = metadata.get(hit.get("path", ""), {})
        versions = meta.get("game_version", [])
        if isinstance(versions, str):
            versions = [versions]
        if version and not kb._version_matches(version, versions):
            continue
        if domain and str(meta.get("domain", "")).casefold() != domain.casefold():
            continue
        if status and str(meta.get("status", "")).casefold() != status.casefold():
            continue
        filtered.append({**hit, **{k: meta.get(k) for k in
                                   ("document_id", "title", "domain", "status",
                                    "confidence", "game_version", "src")}})
        if len(filtered) >= k:
            break
    return {"count": len(filtered), "mode": "keyword", "mode_source": "auto",
            "note": "Dependency-free lexical fallback; indexed hybrid retrieval is not installed.",
            "hits": filtered,
            "official_terms": names,
            "terminology_source": official_terms.SOURCE,
            "terminology_policy": "Use zh_CN for vanilla prose; preserve IDs in code. "
                                  "Aliases are search aids, not official translations. "
                                  "Mod content needs its own matching locale bundle."}


def _may_have_git(root: Path) -> bool:
    # Do not spawn a Git process on every Windows release lookup.
    # Any override, worktree marker, bare repository or uncertainty
    # leaves discovery to Git. Never infer a clean revision here.
    if os.name != "nt" or not root.is_absolute() or any(k.startswith("GIT_") for k in os.environ):
        return True
    try:
        root = root.resolve(strict=True)
    except (OSError, RuntimeError):
        return True
    for base in (root, *root.parents):
        for marker in (".git", "HEAD"):
            try:
                (base / marker).lstat()
                return True
            except FileNotFoundError:
                continue
            except OSError:
                return True
    return False


def _checkout_status(root: Path) -> tuple[str, bool]:
    # A single Git process reports both HEAD and dirtiness. Do not cache
    # across requests, skip untracked paths, or read loose refs directly.
    command = ["git", "-C", str(root)]
    # A cancelled process tree may not get to remove index.lock. Keep
    # status read-only, including the fallback, without changing the caller.
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    result = subprocess.run(command + ["status", "--porcelain=v2", "--branch",
                                       "--no-ahead-behind", "-z"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if not result.returncode:
        records = result.stdout.split(b"\0")
        if records and records[-1] == b"" and re.fullmatch(
                rb"# branch[.]oid ([0-9a-f]{40}|[0-9a-f]{64})", records[0]):
            revision = records[0].split()[-1].decode("ascii")
            return revision, any(row and not row.startswith(b"# ") for row in records)
    # Older Git versions and unborn branches keep the original behavior.
    revision = subprocess.run(command + ["rev-parse", "HEAD"], env=env, check=True,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    status = subprocess.run(command + ["status", "--porcelain"], env=env,
                            check=True, capture_output=True)
    return revision.stdout.strip(), bool(status.stdout.strip())


def _git_identity(root: Path) -> tuple[str, bool]:
    if _may_have_git(root):
        try:
            return _checkout_status(root)
        except (OSError, subprocess.CalledProcessError):
            pass
    # Release ZIPs intentionally omit .git. The release builder writes
    # this provenance only after checking a clean, full Git revision and
    # binding the payload to its verified knowledge-corpus manifest.
    try:
        metadata = json.loads((root / "RELEASE-METADATA.json").read_text(encoding="utf-8"))
        revision = metadata.get("source_revision")
        if (metadata.get("schema") == "mlogent-release-metadata/v1"
                and isinstance(revision, str) and len(revision) == 40
                and all(ch in "0123456789abcdef" for ch in revision.lower())
                and metadata.get("source_worktree_dirty") is False):
            return revision, False
    except (OSError, ValueError, TypeError):
        pass
    return "unknown", True


def _manifest_sha256(records: list[tuple[str, str]]) -> str:
    payload = "\n".join(f"{path} {digest}" for path, digest in sorted(records))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _structured_lookup(query, version=None):
    """Look up exact structured facts without consulting the active SQLite index."""
    if not isinstance(query, str) or not query.strip():
        return None
    if version is not None and (not isinstance(version, str) or not version.strip()):
        return None
    try:
        import structured_query
        return structured_query.lookup(query, version=version)
    except (ImportError, OSError, TypeError, ValueError):
        return None


def _safe_source_path(path: Path, roots: list[Path]) -> Path | None:
    return _safe_source_under(path, tuple(root.resolve() for root in roots))


def _safe_source_under(path: Path, allowed_roots: tuple[Path, ...],
                       checked_dirs: set[str] | None = None,
                       seen_sources: set[str] | None = None) -> Path | None:
    resolved = _resolve_source(path)
    if resolved is None:
        return None
    # As in kb._corpus, the first spelling wins before checking links.
    # A rejected alias must never be replaced by a later candidate.
    if seen_sources is not None:
        key = str(resolved)
        if key in seen_sources:
            return None
        seen_sources.add(key)
    return _checked_path(path, resolved, allowed_roots, checked_dirs)


def _resolve_source(path):
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None


def _checked_path(path, resolved, allowed_roots, checked_dirs):
    raw = path.absolute()
    if raw.is_symlink() or not any(resolved == root or root in resolved.parents for root in allowed_roots):
        return None
    # Only canonical paths share parent checks within this snapshot.
    # Strict resolution still detects redirection between two checks.
    if str(raw) != str(resolved):
        checked_dirs = None
    for parent in raw.parents:
        if checked_dirs is not None and str(parent) in checked_dirs:
            break
        if parent.is_symlink():
            return None
    if checked_dirs is not None and str(raw.parent) not in checked_dirs:
        checked_dirs.update(map(str, raw.parents))
    return resolved


def _snapshot_io():
    # On Windows metadata I/O can dominate the first search after restart.
    # Scope both the pool and its directory checks to exactly one request.
    if os.name == "nt":
        from concurrent.futures import ThreadPoolExecutor
        return ThreadPoolExecutor(max_workers=16, thread_name_prefix="kb-source")
    return nullcontext()


def _ordered_source_map(pool, fn, items):
    """Bound work in flight and replenish the queue in input order."""
    if not pool:
        yield from map(fn, items)
        return
    pending = deque()

    def take_first():
        # A consumer can be interrupted while the first job is still
        # queued. Keep it in the cancellation set until the wait succeeds.
        result = pending[0].result()
        pending.popleft()
        return result

    try:
        for item in items:
            pending.append(pool.submit(fn, item))
            if len(pending) >= 32:
                yield take_first()
        while pending:
            yield take_first()
    finally:
        for job in pending:
            job.cancel()


def _source_hashes(sources, roots, pool):
    """Strictly resolve and hash live files. Only the caller handles aliases."""
    import kb

    seen = set()

    def fingerprint(item):
        path, rel, resolved = item
        # Resolution and reading are separate stages. A directory can
        # change between them, even between two reads on the same worker.
        if pool:
            live = _resolve_source(path)
            if live is None or str(live) != str(resolved):
                return None
        safe = _checked_path(path, resolved, roots, checked_dirs=None)
        if safe is None or (rel is not None and not safe.is_file()):
            return None
        digest = hashlib.sha256(safe.read_bytes()).hexdigest()
        return (kb._rel(safe) if rel is None else rel, safe, digest)

    def reserve(resolved_paths):
        # Reserve each canonical spelling on the caller before its read,
        # even if the link check later rejects it. Data names are independent.
        for (path, rel), resolved in zip(sources, resolved_paths):
            if resolved is None:
                continue
            if rel is None:
                key = str(resolved)
                if key in seen:
                    continue
                seen.add(key)
            yield path, rel, resolved

    # Close both generators explicitly. A read exception can retain the
    # reservation iterator in its traceback while the pool waits for work.
    with (
        closing(_ordered_source_map(pool, _resolve_source, (p for p, _ in sources))) as resolved_paths,
        closing(_ordered_source_map(pool, fingerprint, reserve(resolved_paths))) as rows,
    ):
        for row in rows:
            if row is not None:
                yield row

def _source_index_current(source_index: tuple[Path, str] | None) -> bool:
    """Repository code has no knowledge manifest. Knowledge reads must recheck theirs."""
    if source_index is None:
        return True
    path, expected = source_index
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest() == expected
    except OSError:
        return False


def _knowledge_snapshot(*, search_pool=None) -> dict:
    """Return the same source manifest identity recorded by the KB builder."""
    import kb

    records = []
    allowed_paths = {}
    # Resolve fixed roots once per snapshot. Each candidate still needs
    # its own link check, strict resolution, containment check and live hash.
    roots = (kb.ROOT.resolve(), kb.KNOWLEDGE_DIR.resolve())
    with (nullcontext(search_pool) if search_pool is not None else _snapshot_io()) as pool:
        # Use one manifest for both article and data membership. Git alone
        # cannot detect a second edit in an already dirty or unpacked tree.
        index_path = kb.KNOWLEDGE_DIR / "index.json"
        index_bytes = index_path.read_bytes()
        knowledge_index_sha256 = hashlib.sha256(index_bytes).hexdigest()
        index = json.loads(index_bytes.decode("utf-8"))
        partial_source_snapshot = False
        try:
            corpus = kb._corpus(resolve_aliases=False, pool=pool, knowledge_index=index)
        except SystemExit:
            # An extracted release can have an incomplete Unicode filename set.
            # Keep Compact Search usable for intact files, but mark its source view
            # partial; hit-level hashes below decide whether a reference is safe.
            corpus = kb._corpus(allow_missing_articles=True, resolve_aliases=False,
                                pool=pool, knowledge_index=index)
            partial_source_snapshot = True
        sources = [(path, None) for path, _kind in corpus]
        for entry in index.get("data", []):
            rel = entry.get("path")
            if isinstance(rel, str):
                sources.append((kb.ROOT / rel, rel))
        # A short manifest stays on the caller thread. Only queued
        # batches have a scheduling gap between resolution and use.
        reads = pool if len(sources) >= 12 else None
        for rel, path, digest in _source_hashes(sources, roots, reads):
            allowed_paths[rel] = path
            records.append((rel, digest))
    # Sample Git after the live reads so an edit included in this manifest
    # cannot be paired with a clean status captured before hashing.
    if search_pool is None:
        revision, dirty = _git_identity(kb.ROOT)
        source = {"source_revision": revision, "source_worktree_dirty": dirty}
    else:
        # Only compact search supplies a request-scoped pool. Keep the caller
        # on its own thread for SQLite, resource ownership and cancellation.
        source = {"_pending_git": search_pool.submit(_git_identity, kb.ROOT)}
    corpus_sha = _manifest_sha256(records)
    index_info = {"state": "missing", "corpus_sha256": None,
                  "source_revision": None, "schema_version": None,
                  "chunker_version": None}
    if kb.DB_PATH.is_file():
        try:
            uri = kb.DB_PATH.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=1)) as conn:
                meta = dict(conn.execute("SELECT key, value FROM index_meta"))
        except (OSError, sqlite3.Error, ValueError):
            meta = None
        index_info = _index_info(meta, corpus_sha)
    return {"scope": "knowledge", "corpus_sha256": corpus_sha, **source,
            "_source_index": (index_path, knowledge_index_sha256),
            "knowledge_index_sha256": knowledge_index_sha256,
            "index": index_info, "source_snapshot_partial": partial_source_snapshot,
            "_allowed_paths": allowed_paths}


def _code_snapshot() -> tuple[dict, dict[str, Path]]:
    import kb
    import repo_index

    root = kb.ROOT.resolve()
    files = {}
    records = []
    for path in repo_index._files(root):
        safe_path = _safe_source_path(path, [root])
        if safe_path is None:
            continue
        rel = safe_path.relative_to(root).as_posix()
        files[rel] = safe_path
        records.append((rel, hashlib.sha256(safe_path.read_bytes()).hexdigest()))
    revision, dirty = _git_identity(root)
    return ({"scope": "repo_python_ast", "corpus_sha256": _manifest_sha256(records),
             "source_revision": revision, "source_worktree_dirty": dirty,
             "index": {"state": "available", "kind": "python-ast",
                       "version": "repo-index-ast/v1"}}, files)


def _keyword_snapshot(kind: str) -> tuple[dict, dict[str, Path]]:
    """Identify the exact Markdown source set used by the existing fallback."""
    import kb_grep

    include_docs = kind == "all"
    allowed = {}
    content_hashes = {}
    for section in kb_grep.load(root=kb_grep.DEFAULT_KNOWLEDGE,
                                include_docs=include_docs):
        rel = section.get("path")
        if not isinstance(rel, str):
            continue
        if rel.startswith("knowledge/"):
            path = Path(kb_grep.DEFAULT_KNOWLEDGE) / rel[len("knowledge/"):]
            roots = [Path(kb_grep.DEFAULT_KNOWLEDGE)]
        elif include_docs and rel.startswith("docs/"):
            path = Path(kb_grep.ROOT) / rel
            roots = [Path(kb_grep.ROOT) / "docs"]
        else:
            continue
        safe_path = _safe_source_path(path, roots)
        if safe_path is not None and safe_path.is_file():
            allowed[rel] = safe_path
            content_hash = section.get("content_hash")
            if isinstance(content_hash, str):
                previous = content_hashes.setdefault(rel, content_hash)
                if previous != content_hash:
                    raise OSError("keyword source changed while building snapshot")
    records = [(rel, content_hashes[rel]) for rel in sorted(allowed)
               if rel in content_hashes]
    scope = "keyword_all" if include_docs else "keyword_knowledge"
    return ({"scope": scope, "corpus_sha256": _manifest_sha256(records)}, allowed)


def _trusted_path(path_text: str, *, scope: str,
                  allowed_paths: dict[str, Path] | None = None) -> Path:
    """Resolve a reference only through the current explicit corpus allowlist."""
    import kb

    rel = PurePosixPath(path_text)
    if (not path_text or "\\" in path_text or rel.is_absolute()
            or any(part in ("", ".", "..") for part in rel.parts)):
        raise ValueError("invalid_path")
    if scope == "repo_python_ast":
        if allowed_paths is None:
            _snapshot, allowed = _code_snapshot()
        else:
            allowed = allowed_paths
        candidate = allowed.get(path_text)
        roots = [kb.ROOT.resolve()]
    elif scope == "knowledge":
        if allowed_paths is None:
            allowed = {kb._rel(path): path for path, _kind in kb._corpus()}
            try:
                index = json.loads((kb.KNOWLEDGE_DIR / "index.json").read_text(encoding="utf-8"))
                for item in index.get("data", []):
                    rel = item.get("path")
                    if isinstance(rel, str):
                        data_path = kb.ROOT / rel
                        if data_path.is_file():
                            allowed[rel] = data_path
            except (OSError, ValueError):
                pass
        else:
            allowed = allowed_paths
        candidate = allowed.get(path_text)
        roots = [kb.ROOT.resolve(), kb.KNOWLEDGE_DIR.resolve()]
    elif scope in ("keyword_knowledge", "keyword_all"):
        if allowed_paths is None:
            _snapshot, allowed = _keyword_snapshot("all" if scope == "keyword_all" else "knowledge")
        else:
            allowed = allowed_paths
        candidate = allowed.get(path_text)
        import kb_grep
        roots = [Path(kb_grep.DEFAULT_KNOWLEDGE).resolve()]
        if scope == "keyword_all":
            roots.append((Path(kb_grep.ROOT) / "docs").resolve())
    else:
        raise ValueError("invalid_reference_scope")
    if candidate is None or not candidate.is_file():
        raise ValueError("reference_expired")
    # Reject a symlink at any component, including a configured knowledge root
    # that resolves outside its declared base.
    raw = candidate.absolute()
    if any(part.is_symlink() for part in (raw, *raw.parents)):
        raise ValueError("invalid_path")
    resolved = candidate.resolve(strict=True)
    if not any(resolved == root or root in resolved.parents for root in roots):
        raise ValueError("invalid_path")
    return resolved


def _check_cancellation() -> None:
    from mlog_resource_scheduler import ResourceCancelled, current_cancellation_token

    cancellation = current_cancellation_token()
    if cancellation is not None and cancellation.is_set():
        raise ResourceCancelled("resource request was cancelled")


def _publish_references(entries: dict[str, dict]) -> None:
    # No cache mutation (even LRU eviction) until the entire reply is ready.
    with _EVIDENCE_REFS_LOCK:
        _check_cancellation()
        if not entries:
            return
        now = time.monotonic()
        for old_ref, old_entry in list(_EVIDENCE_REFS.items()):
            if now - old_entry["issued_at"] > _EVIDENCE_REF_TTL_SECONDS:
                _EVIDENCE_REFS.pop(old_ref, None)
        for ref, entry in entries.items():
            while len(_EVIDENCE_REFS) >= _EVIDENCE_REF_LIMIT:
                _EVIDENCE_REFS.popitem(last=False)
            _EVIDENCE_REFS[ref] = {**entry, "issued_at": now}


def _issue_reference(*, path: str, scope: str, snapshot: dict,
                     content_sha256: str, start: int | None = None,
                     end: int | None = None, selector: str | None = None,
                     allowed_paths: dict[str, Path] | None = None,
                     trusted_path: Path | None = None,
                     source_index: tuple[Path, str] | None = None,
                     pending_refs: dict[str, dict] | None = None) -> str | None:
    try:
        if trusted_path is None:
            _trusted_path(path, scope=scope, allowed_paths=allowed_paths)
    except (OSError, ValueError):
        return None
    source_index = source_index or snapshot.get("_source_index")
    ref = "ev1_" + secrets.token_urlsafe(24)
    entry = {"scope": scope, "path": path, "content_sha256": content_sha256,
             "snapshot": snapshot, "source_index": source_index,
             "start": start, "end": end, "selector": selector}
    if pending_refs is not None:
        pending_refs[ref] = entry
    elif _source_index_current(source_index):
        _publish_references({ref: entry})
    else:
        return None
    return ref


def _lookup_reference(ref: str) -> dict | None:
    with _EVIDENCE_REFS_LOCK:
        entry = _EVIDENCE_REFS.get(ref)
        if entry is None:
            return None
        if time.monotonic() - entry["issued_at"] > _EVIDENCE_REF_TTL_SECONDS:
            _EVIDENCE_REFS.pop(ref, None)
            return None
        _EVIDENCE_REFS.move_to_end(ref)
        return dict(entry)


def evidence_scope(ref: str | None) -> str | None:
    """Return only the scope of a live evidence ref for authorization checks."""
    if not isinstance(ref, str):
        return None
    entry = _lookup_reference(ref)
    return entry.get("scope") if entry else None


def _selector_value(selector: str | None) -> str | None:
    if selector is None:
        return None
    match = re.fullmatch(r"(?:id|name)=([A-Za-z0-9_.-]{1,128})", selector)
    if not match:
        raise ValueError("invalid_selector")
    return match.group(1)


def _selector_records(data) -> list[dict]:
    """Return JSON records using the same shapes supported by data summaries."""
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if not isinstance(data, dict):
        return []
    for key in ("records", "items", "entries", "rows", "data"):
        if isinstance(data.get(key), list):
            return [row for row in data[key] if isinstance(row, dict)]
    if "id" in data or "name" in data:
        return [data]
    return [dict(value, id=key) for key, value in data.items()
            if isinstance(value, dict)]


def _data_summary_selector(hit: dict, path: str, raw: bytes) -> str | None:
    """Map a single-record JSON summary chunk back to its source record."""
    start, end = hit.get("start"), hit.get("end")
    if type(start) is not int or type(end) is not int or start < 1 or end < start:
        return None
    try:
        import kb
        source_rel = path.removeprefix("knowledge/")
        summary = next((text for rel, text in kb._data_summaries() if rel == source_rel), None)
        if not isinstance(summary, str):
            return None
        data = json.loads(raw.decode("utf-8-sig"))
    except (ImportError, OSError, UnicodeError, ValueError):
        return None
    records = _selector_records(data)
    lines = summary.splitlines()
    chunk_lines = lines[start - 1:min(end, len(lines))]
    # A chunk can contain several generated record summaries. FTS only proves
    # that the chunk matched; it cannot prove which row matched. Refuse to
    # point at one addressable row when another row in the same chunk could
    # have been the retrieval target. The "?" placeholder is still counted.
    record_lines = [line for line in chunk_lines
                    if kb._is_data_record_summary_line(line)]
    if len(record_lines) != 1:
        return None
    if hit.get("text") != "\n".join(record_lines):
        return None
    match = re.match(
        r"^-\s+(id|name)=([A-Za-z0-9_.-]{1,128})(?:\s|:)", record_lines[0])
    if not match:
        return None
    field, value = match.groups()
    matches = [row for row in records if str(row.get(field)) == value]
    if len(matches) != 1:
        return None
    return f"{field}={value}"


def _read_reference(args: dict) -> dict:
    allowed = {"action", "response_mode", "evidence_ref", "start_line", "end_line", "max_bytes"}
    if set(args) - allowed:
        return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                "error": {"code": "invalid_request", "message": "read accepts only an evidence_ref and a bounded line window."}}
    ref = args.get("evidence_ref")
    if not isinstance(ref, str) or not re.fullmatch(r"ev1_[A-Za-z0-9_-]{24,40}", ref):
        return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                "error": {"code": "reference_expired", "message": "Evidence reference is unknown or expired; search again."}}
    entry = _lookup_reference(ref)
    if entry is None:
        return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                "error": {"code": "reference_expired", "message": "Evidence reference is unknown or expired; search again."}}
    max_bytes = args.get("max_bytes", _READ_BYTE_DEFAULT)
    if type(max_bytes) is not int or not 1024 <= max_bytes <= _READ_BYTE_LIMIT:
        return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                "error": {"code": "invalid_budget", "message": "max_bytes must be an integer from 1024 to 32768."}}
    start, end = args.get("start_line"), args.get("end_line")
    if (start is None) != (end is None):
        return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                "error": {"code": "invalid_range", "message": "start_line and end_line must be supplied together."}}
    selector = entry.get("selector")
    if selector and (start is not None or end is not None):
        return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                "error": {"code": "invalid_range", "message": "Structured records use their selector and have no physical line range."}}
    if not selector:
        if start is None:
            start = entry.get("start") or 1
            end = min(entry.get("end") or start, start + _READ_LINE_LIMIT - 1)
        if (type(start) is not int or type(end) is not int or start < 1 or end < start
                or end - start + 1 > _READ_LINE_LIMIT):
            return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                    "error": {"code": "invalid_range", "message": "Line range must be positive and contain at most 120 lines."}}
    try:
        if entry["scope"] == "knowledge":
            live = _knowledge_snapshot()
            allowed_paths = live.pop("_allowed_paths", None)
        elif entry["scope"] in ("keyword_knowledge", "keyword_all"):
            live = _knowledge_snapshot()
            _active_paths = live.pop("_allowed_paths", None)
            retrieval, allowed_paths = _keyword_snapshot(
                "all" if entry["scope"] == "keyword_all" else "knowledge")
            live["retrieval_corpus"] = retrieval
        else:
            live, allowed_paths = _code_snapshot()
        if (live.get("corpus_sha256") != entry["snapshot"].get("corpus_sha256")
                or live.get("source_revision") != entry["snapshot"].get("source_revision")
                or live.get("source_worktree_dirty") != entry["snapshot"].get("source_worktree_dirty")
                or live.get("knowledge_index_sha256") != entry["snapshot"].get("knowledge_index_sha256")
                or live.get("index") != entry["snapshot"].get("index")):
            return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                    "error": {"code": "stale_evidence", "message": "Knowledge source or index changed; run Search again."}}
        if (entry["scope"] in ("keyword_knowledge", "keyword_all")
                and live.get("retrieval_corpus") != entry["snapshot"].get("retrieval_corpus")):
            return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                    "error": {"code": "stale_evidence", "message": "Keyword retrieval sources changed; run Search again."}}
        path = _trusted_path(entry["path"], scope=entry["scope"],
                             allowed_paths=allowed_paths)
        raw = path.read_bytes()
        file_sha = hashlib.sha256(raw).hexdigest()
        manifest = live.get("_source_index")
        if (file_sha != entry["content_sha256"]
                or (entry.get("source_index") is not None and manifest != entry["source_index"])
                or not _source_index_current(manifest)):
            return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                    "error": {"code": "stale_evidence", "message": "Evidence source changed; run Search again."}}
        source = raw.decode("utf-8-sig")
        base = {"schema": "mlog-kb-read/v1", "action": "read", "status": "ok",
                "evidence_ref": ref, "path": entry["path"],
                "content_sha256": file_sha, "corpus_sha256": live["corpus_sha256"],
                "source_revision": live["source_revision"], "mode": entry["scope"]}
        if selector:
            wanted = _selector_value(selector)
            data = json.loads(source)
            field = selector.split("=", 1)[0]
            rows = _selector_records(data)
            matches = [row for row in rows if str(row.get(field)) == wanted]
            if len(matches) != 1:
                return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                        "error": {"code": "stale_evidence", "message": "Structured record no longer matches; run Search again."}}
            record_bytes = json.dumps(matches[0], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            out = {**base, "selector": selector, "line_range": None,
                   "record_sha256": hashlib.sha256(record_bytes).hexdigest(), "record": matches[0],
                   "response_bytes": 0, "budget_bytes": max_bytes, "truncated": False}
            for _ in range(3):
                size = _json_bytes(out)
                if out["response_bytes"] == size:
                    break
                out["response_bytes"] = size
            if out["response_bytes"] > max_bytes:
                return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                        "error": {"code": "record_exceeds_budget", "message": "Structured record exceeds max_bytes; the record cannot be split safely."}}
            return out
        lines = source.splitlines()
        if start > len(lines) or end > len(lines):
            return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                    "error": {"code": "invalid_range", "message": "Line range exceeds the source file."}}
        selected = lines[start - 1:end]
        body_lines = []
        next_line = None
        for line_no, line in enumerate(selected, start):
            trial = "\n".join(body_lines + [line])
            response = {**base, "line_range": {"start": start, "end": line_no, "unit": "source_line"},
                        "text": trial, "budget_bytes": max_bytes, "response_bytes": 0,
                        "truncated": False, "next_start_line": None}
            if _json_bytes(response) > max_bytes:
                next_line = line_no
                if not body_lines:
                    return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                            "error": {"code": "line_exceeds_budget", "message": "A source line exceeds max_bytes; increase the bound."}}
                break
            body_lines.append(line)
        actual_end = start + len(body_lines) - 1
        text_value = "\n".join(body_lines)
        out = {**base, "line_range": {"start": start, "end": actual_end, "unit": "source_line"},
               "text": text_value, "budget_bytes": max_bytes,
               "truncated": next_line is not None or actual_end < end,
               "next_start_line": next_line if next_line is not None else (actual_end + 1 if actual_end < end else None),
               "response_bytes": 0}
        for _ in range(3):
            size = _json_bytes(out)
            if out["response_bytes"] == size:
                break
            out["response_bytes"] = size
        return out
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        code = str(exc) if str(exc) in {"invalid_path", "invalid_selector", "reference_expired"} else "read_error"
        return {"schema": "mlog-kb-read/v1", "action": "read", "status": "error",
                "error": {"code": code, "message": "Evidence could not be read safely; run Search again."}}


def _compact_terms(result: dict) -> list[dict]:
    values = []
    for item in result.get("official_terms", []):
        if not isinstance(item, dict):
            continue
        row = {key: item[key] for key in ("id", "zh_CN") if item.get(key) is not None}
        if row:
            values.append(row)
    return values


def _stale_search(snapshot: dict, *, changed: bool) -> dict:
    message = ("Knowledge sources or index changed during search; retry with a fresh snapshot." if changed else
               "Active index corpus does not match current sources; rebuild or publish a matching index.")
    return {"schema": "mlog-kb-compact/v1", "action": "search", "mode": "unavailable",
            "status": "stale_index", "degraded": True, "snapshot": snapshot,
            "hits": [], "official_terms": [], "truncated": False,
            "error": {"code": "stale_index", "message": message}}


def _finish_compact(result: dict, total_hits: int, args: dict, pending_refs: dict[str, dict],
                    source_index: tuple[Path, str] | None = None) -> dict:
    reply = _fit_budget(result, total_hits, args)
    visible = {hit.get("evidence_ref") for hit in reply.get("hits", [])}
    visible.add(reply.get("citation", {}).get("evidence_ref"))
    # The manifest may change during any source read, including the last one.
    # Keep file I/O outside the lock shared with independent readers.
    if not _source_index_current(source_index):
        _check_cancellation()
        result["snapshot"]["index"]["state"] = "stale"
        return _stale_search(result["snapshot"], changed=True)
    _publish_references({ref: entry for ref, entry in pending_refs.items() if ref in visible})
    return reply


def _compact_hit(hit: dict, *, scope: str, snapshot: dict, rank: int,
                 allowed_paths: dict[str, Path],
                 pending_refs: dict[str, dict] | None = None,
                 source_index: tuple[Path, str] | None = None,
                 require_indexed_hash: bool = False) -> dict:
    path = str(hit.get("path") or "")
    start, end = hit.get("start"), hit.get("end")
    if type(start) is not int or type(end) is not int or start < 1 or end < start:
        start = end = None
    trusted = None
    try:
        trusted = _trusted_path(path, scope=scope, allowed_paths=allowed_paths)
        raw = trusted.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError):
        raw = None
        digest = None
    indexed_hash = hit.get("content_hash")
    if require_indexed_hash and (not isinstance(indexed_hash, str)
                                 or re.fullmatch(r"[0-9a-f]{64}", indexed_hash) is None):
        digest = None
    elif indexed_hash and digest != indexed_hash:
        digest = None
    selector = None
    if scope == "knowledge" and hit.get("kind") == "data":
        # The indexer keeps file metadata in heading/path, apart from the
        # record-only text column. A broad FTS hit on metadata must not be
        # promoted into a citation for an unrelated JSON row.
        selector = (_data_summary_selector(hit, path, raw)
                    if raw is not None and hit.get("record_content_match") is True
                    else None)
        start = end = None
        if selector is None:
            digest = None
    evidence_ref = (_issue_reference(path=path, scope=scope, snapshot=snapshot,
                                     content_sha256=digest, start=start, end=end,
                                     selector=selector,
                                     allowed_paths=allowed_paths, trusted_path=trusted,
                                     source_index=source_index, pending_refs=pending_refs)
                    if digest and trusted is not None else None)
    excerpt = hit.get("text") or hit.get("snippet") or ""
    excerpt = " ".join(str(excerpt).split())
    if len(excerpt) > 120:
        excerpt = excerpt[:119] + "…"
    game_version = hit.get("game_version", hit.get("ver"))
    item = {"rank": rank, "title": hit.get("title") or hit.get("heading"),
            "document_id": hit.get("document_id"), "path": path,
            "line_range": ({"start": start, "end": end, "unit": "source_line"}
                           if start is not None else None),
            "selector": selector,
            "content_sha256": digest, "game_version": game_version,
            "domain": hit.get("domain"), "status": hit.get("status"),
            "evidence_ref": evidence_ref,
            "excerpt": excerpt,
            "score": hit.get("score"),
            "score_semantics": "ranking_only_not_confidence"}
    if hit.get("sim") is not None:
        item["similarity"] = hit["sim"]
        item["similarity_semantics"] = "cosine_similarity_not_confidence"
    return {key: value for key, value in item.items() if value is not None}


def _matches_structured_fact(result: dict, selector: str, raw: bytes) -> bool:
    """Check the bytes about to be cited, not another read or a second lookup."""
    data = json.loads(raw.decode("utf-8-sig"))
    rows = _selector_records(data)
    wanted = _selector_value(selector)
    matches = [row for row in rows if str(row.get("id")) == wanted]
    if len(matches) != 1 or result.get("entity") != wanted:
        return False
    row = matches[0]
    version = row.get("ver")
    value = row
    for key in result["field"].split("."):
        if not isinstance(value, dict) or key not in value:
            return False
        value = value[key]
    return (result.get("game_version") == (None if version is None else str(version))
            and type(result.get("value")) is type(value) and value == result.get("value")
            and result.get("source_anchor") == row.get("src"))


def _structured_compact(result: dict, snapshot: dict,
                        allowed_paths: dict[str, Path], *,
                        pending_refs: dict[str, dict] | None = None,
                        source_index: tuple[Path, str] | None = None) -> dict:
    source_index = source_index or snapshot.get("_source_index")
    snapshot = {key: value for key, value in snapshot.items() if key not in ("_allowed_paths", "_source_index")}
    out = {"schema": "mlog-kb-compact/v1", "action": "search", "mode": "structured",
           "status": result.get("status", "ok"), "structured": result,
           "snapshot": snapshot, "hits": [], "official_terms": [], "truncated": False}
    source = result.get("source")
    if isinstance(source, str):
        path_text, separator, selector = source.partition("#")
        if separator and _selector_value(selector):
            try:
                file_path = _trusted_path(path_text, scope="knowledge",
                                          allowed_paths=allowed_paths)
                raw = file_path.read_bytes()
                if result.get("status") == "found" and not _matches_structured_fact(result, selector, raw):
                    return _stale_search(snapshot, changed=True)
                digest = hashlib.sha256(raw).hexdigest()
                ref = _issue_reference(path=path_text, scope="knowledge", snapshot=snapshot,
                                       content_sha256=digest, selector=selector,
                                       allowed_paths=allowed_paths, trusted_path=file_path,
                                       source_index=source_index, pending_refs=pending_refs)
            except (OSError, ValueError):
                if result.get("status") == "found":
                    return _stale_search(snapshot, changed=True)
                ref = None
            out["citation"] = {"path": path_text, "selector": selector,
                               "line_range": None, "content_sha256": digest if ref else None,
                               "game_version": result.get("game_version", result.get("version")),
                               "evidence_ref": ref}
    return out


def _code_search(args: dict, response_mode: str) -> dict:
    import kb
    import repo_index

    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query is required")
    if any(args.get(key) is not None for key in ("version", "domain", "status")) or args.get("rerank"):
        raise ValueError("kind=code supports only query and k filters")
    k = args.get("k", 3 if response_mode == "compact" else 6)
    if type(k) is not int or not 1 <= k <= 50:
        raise ValueError("k must be an integer from 1 to 50 for kind=code")
    offset = args.get("offset", 0)
    if response_mode == "compact" and (type(offset) is not int or not 0 <= offset <= 20):
        raise ValueError("offset must be an integer from 0 to 20")
    snapshot, files = _code_snapshot()
    fetch_k = min(50, k + offset) if response_mode == "compact" else k
    hits = repo_index.search(query, k=fetch_k, root=kb.ROOT)
    trusted_hits = []
    for hit in hits:
        if not isinstance(hit, dict) or not isinstance(hit.get("path"), str):
            continue
        try:
            _trusted_path(hit["path"], scope="repo_python_ast", allowed_paths=files)
        except (OSError, ValueError):
            continue
        trusted_hits.append(hit)
    hits = trusted_hits
    if response_mode != "compact":
        return {"count": len(hits), "mode": "repo_ast", "status": "ok" if hits else "no_hits",
                "note": "Tracked Python AST symbols only; no Mindcode/mlog call graph is implied.",
                "hits": hits}
    page = hits[offset:offset + k]
    compact = []
    pending_refs: dict[str, dict] = {}
    for i, hit in enumerate(page, 1):
        _check_cancellation()
        item = _compact_hit(hit, scope="repo_python_ast", snapshot=snapshot,
                            rank=offset + i, allowed_paths=files, pending_refs=pending_refs)
        if item.get("evidence_ref"):
            compact.append(item)
    base = {"schema": "mlog-kb-compact/v1", "action": "search", "mode": "repo_ast",
            "status": "ok" if compact else "no_evidence_ref" if page else "no_hits",
            "degraded": False,
            "snapshot": snapshot, "hits": compact, "official_terms": [],
            "unavailable_hits": len(page) - len(compact),
            "truncation": {"hits_omitted": 0, "official_terms_omitted": 0,
                           "next_offset": None},
            "budget": {"limit_bytes": _budget(args), "response_bytes": 0,
                       "token_estimate": {"method": "ceil(UTF-8 bytes / 3), heuristic only", "value": 0}}}
    return _finish_compact(base, len(compact), {**args, "offset": offset}, pending_refs)


def _budget(args: dict) -> int:
    budget = args.get("budget_bytes", _COMPACT_BUDGET_DEFAULT)
    if type(budget) is not int or not 1024 <= budget <= _COMPACT_BUDGET_MAX:
        raise ValueError("budget_bytes must be an integer from 1024 to 32768")
    return budget


def _fit_budget(result: dict, total_hits: int, args: dict) -> dict:
    budget = result["budget"]["limit_bytes"]
    requested_offset = args.get("offset", 0)
    if type(requested_offset) is not int or not 0 <= requested_offset <= 20:
        raise ValueError("offset must be an integer from 0 to 20")
    hits = result["hits"]
    terms = result.get("official_terms", [])
    original_terms = list(terms)
    result["offset"] = requested_offset
    result["truncated"] = False
    result["truncation"] = {"hits_omitted": 0, "official_terms_omitted": 0,
                            "next_offset": None}

    def measure() -> int:
        for _ in range(4):
            size = _json_bytes(result)
            if result["budget"]["response_bytes"] == size:
                return size
            result["budget"]["response_bytes"] = size
            result["budget"]["token_estimate"]["value"] = (size + 2) // 3
        return _json_bytes(result)

    while measure() > budget and result["hits"]:
        result["hits"].pop()
        result["truncated"] = True
    while measure() > budget and result["official_terms"]:
        result["official_terms"].pop()
        result["truncated"] = True
    if measure() > budget:
        error = {"schema": result["schema"], "action": "search", "mode": result["mode"],
                 "status": "error", "error": {"code": "budget_too_small",
                                                 "message": "Result metadata exceeds budget_bytes."},
                 "budget": {"limit_bytes": budget, "response_bytes": 0}}
        error["budget"]["response_bytes"] = _json_bytes(error)
        return error
    omitted = max(0, total_hits - len(result["hits"]))
    terms_omitted = len(original_terms) - len(result["official_terms"])
    result["truncation"] = {"hits_omitted": omitted,
                            "official_terms_omitted": terms_omitted,
                            "next_offset": (requested_offset + len(result["hits"])
                                            if omitted else None)}
    if omitted or terms_omitted:
        result["truncated"] = True
    final_size = measure()
    # The last bookkeeping fields are also included in the hard byte budget.
    while final_size > budget and result["hits"]:
        result["hits"].pop()
        omitted = max(0, total_hits - len(result["hits"]))
        result["truncation"]["hits_omitted"] = omitted
        result["truncation"]["next_offset"] = requested_offset + len(result["hits"])
        result["truncated"] = True
        final_size = measure()
    return result


def _compact_search(args: dict) -> dict:
    import kb_mode
    kb_mode.configured_mode()  # Reject invalid explicit settings before early returns.
    kind = args.get("kind", "knowledge")
    if kind not in ("knowledge", "all"):
        raise ValueError("compact search kind must be knowledge, all or code")
    # Exact structured facts do not depend on the searchable SQLite index.
    # Check them before gating index-backed retrieval so a stale index cannot
    # suppress a versioned fact such as duo's range.
    query = args.get("query")
    structured_fact = _structured_lookup(query.strip() if isinstance(query, str) else query,
                                         args.get("version"))
    # Start Git only after live hashing. Index eligibility still gates the
    # lookup. Join Git before emitting any snapshot, error or evidence ref.
    with _snapshot_io() as pool:
        snapshot = _knowledge_snapshot(search_pool=pool)
        allowed_paths = snapshot.pop("_allowed_paths", {})
        source_index = snapshot.pop("_source_index", None)
        index_state = snapshot["index"]["state"]
        partial_source_snapshot = bool(snapshot.get("source_snapshot_partial"))
        stale = index_state == "stale" and structured_fact is None and not partial_source_snapshot
        invalid = index_state == "invalid" and structured_fact is None
        changed = False
        if not stale and not invalid:
            requested_offset = args.get("offset", 0)
            if type(requested_offset) is not int or not 0 <= requested_offset <= 20:
                raise ValueError("offset must be an integer from 0 to 20")
            k = args.get("k", 3)
            if type(k) is not int or not 1 <= k <= 20:
                raise ValueError("k must be an integer from 1 to 20")
            fetch_args = dict(args)
            fetch_args["k"] = min(20, k + requested_offset)
            try:
                result = _knowledge_legacy(fetch_args, structured_fact=structured_fact,
                                           checked_snapshot=snapshot)
            except _IndexChanged as error:
                changed = True
                snapshot["index"] = error.current
                invalid = error.current["state"] == "invalid"
                stale = not invalid
                if error.current["state"] == "available":
                    # The corpus can be identical across two distinct revisions.
                    snapshot["index"]["state"] = "stale"
        pending = snapshot.pop("_pending_git", None)
        if pending is not None:
            snapshot["source_revision"], snapshot["source_worktree_dirty"] = pending.result()
    if not _source_index_current(source_index):
        changed = stale = True
        snapshot["index"]["state"] = "stale"
    _check_cancellation()
    if stale:
        return _stale_search(snapshot, changed=changed)
    if invalid:
        return {"schema": "mlog-kb-compact/v1", "action": "search", "mode": "unavailable",
                "status": "index_error", "degraded": True, "snapshot": snapshot,
                "hits": [], "official_terms": [], "truncated": False,
                "error": {"code": "index_error", "message": "Active index metadata cannot be read safely."}}
    pending_refs: dict[str, dict] = {}
    if result.get("mode") == "structured":
        structured = _structured_compact(result, snapshot, allowed_paths, source_index=source_index,
                                         pending_refs=pending_refs)
        if structured.get("status") == "stale_index":
            _check_cancellation()
            return structured
        structured["budget"] = {"limit_bytes": _budget(args), "response_bytes": 0,
                                "token_estimate": {"method": "ceil(UTF-8 bytes / 3), heuristic only", "value": 0}}
        structured["truncation"] = {"hits_omitted": 0, "official_terms_omitted": 0,
                                    "next_offset": None}
        return _finish_compact(structured, 0, {**args, "offset": requested_offset},
                               pending_refs, source_index)
    mode = result.get("mode", "keyword")
    hit_scope = "knowledge"
    if mode == "keyword":
        retrieval, allowed_paths = _keyword_snapshot(kind)
        snapshot["retrieval_corpus"] = retrieval
        hit_scope = retrieval["scope"]
    raw_hits = result.get("hits", [])[requested_offset:requested_offset + k]
    compact = []
    for i, hit in enumerate(raw_hits, 1):
        _check_cancellation()
        item = _compact_hit(hit, scope=hit_scope, snapshot=snapshot,
                            rank=requested_offset + i, allowed_paths=allowed_paths,
                            pending_refs=pending_refs,
                            source_index=source_index,
                            require_indexed_hash=(hit_scope.startswith("keyword_")
                                                  or (partial_source_snapshot
                                                      and hit_scope == "knowledge")))
        if item.get("evidence_ref"):
            compact.append(item)
    unavailable_hits = len(raw_hits) - len(compact)
    mode_source = result.get("mode_source", "auto")
    degradation_reason = ("partial_source_snapshot" if partial_source_snapshot else
                          "index_stale" if index_state == "stale" else
                          "index_missing" if index_state == "missing" else
                          "embedding_runtime_unavailable" if mode == "sparse" and mode_source == "auto" else
                          "lexical_fallback" if mode == "keyword" else None)
    degraded = degradation_reason is not None
    status = ("ok" if compact else "no_evidence_ref" if raw_hits else "no_hits")
    base = {"schema": "mlog-kb-compact/v1", "action": "search", "mode": mode,
            "status": status, "degraded": degraded,
            "degradation_reason": degradation_reason,
            "mode_source": mode_source,
            "snapshot": snapshot,
            "hits": compact, "unavailable_hits": unavailable_hits,
            "official_terms": _compact_terms(result),
            "terminology_source": result.get("terminology_source"),
            "score_semantics": ("Dense reciprocal-rank score; sim is cosine similarity; score is not calibrated confidence"
                                if mode == "dense" else
                                "RRF rank; not calibrated confidence" if mode in ("hybrid", "sparse") else
                                "lexical rank; not calibrated confidence"),
            "truncation": {"hits_omitted": 0, "official_terms_omitted": 0,
                           "next_offset": None},
            "budget": {"limit_bytes": _budget(args), "response_bytes": 0,
                       "token_estimate": {"method": "ceil(UTF-8 bytes / 3), heuristic only", "value": 0}}}
    base = {key: value for key, value in base.items() if value is not None}
    return _finish_compact(base, len(compact), {**args, "offset": requested_offset},
                           pending_refs, source_index)


def knowledge(args):
    """Backward-compatible mlog_kb plus opt-in compact Search → Read access."""
    action = args.get("action", "search")
    response_mode = args.get("response_mode", "full")
    if action == "read":
        return _read_reference(args)
    if action != "search":
        raise ValueError("action must be search or read")
    if response_mode not in ("full", "compact"):
        raise ValueError("response_mode must be full or compact")
    if args.get("kind") == "code":
        return _code_search(args, response_mode)
    if response_mode == "compact":
        return _compact_search(args)
    return _knowledge_legacy(args)


