#!/usr/bin/env python3
"""Read-only C2 runner for a deployed Mlogent HTTP MCP endpoint.

Set MLOG_MCP_URL and MLOG_MCP_TOKEN. This sends the frozen Calibration
development slice through legacy mlog_kb, compact Search, and evidence Read.
It records byte counts, latency, retrieval mode, index metadata, and evidence
readability; it never records queries, evidence text, answers, or credentials.
The default 2.1-second interval stays below the reader profile's 30 rpm quota.
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SLICE = ROOT / "tests/kbruntime/final_answer_quality_slice_v1.jsonl"
SLICE_MANIFEST = ROOT / "tests/kbruntime/final_answer_quality_slice_v1_manifest.json"
B2_MANIFEST = ROOT / "tests/kbruntime/knowledge_quality_b2_manifest.json"
FROZEN_SLICE_SHA256 = "4c3557cef88d1c97999fa4f3a77db674d019e4827bf682a0786ad4ecb90e3d1e"
FROZEN_B2_CORPUS_SHA256 = "6319a0a6bb8a73068c811074a972de7d37cb3182b7b4fa70a1b715b5aeb41e99"
FROZEN_SAMPLE_COUNT = 15
FROZEN_SAMPLE_IDS_SHA256 = "ffeac694fae1a89b2499e9aa31e86dda53d3d249018d4b0d4c68c1439fa07c72"
EXPECTED_MODE = "sparse"


class RemoteMCPError(RuntimeError):
    """Sanitized remote MCP failure."""


def normalize_mcp_url(value: str, *, allow_loopback_http: bool = False) -> str:
    parsed = urlsplit(value.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("MLOG_MCP_URL must be an absolute HTTP(S) URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("MLOG_MCP_URL must not contain credentials, query, or fragment")
    if parsed.scheme == "http":
        hostname = (parsed.hostname or "").lower()
        try:
            loopback = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            loopback = hostname == "localhost"
        if not loopback:
            raise ValueError("MLOG_MCP_URL must use HTTPS outside loopback")
        if not allow_loopback_http:
            raise ValueError("HTTP is allowed only for loopback with --allow-loopback-http")
    path = parsed.path.rstrip("/")
    if path in ("", "/"):
        path = "/mcp"
    elif not path.endswith("/mcp"):
        raise ValueError("MLOG_MCP_URL path must be empty, /, or end in /mcp")
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def decode_tool_result(reply: dict) -> dict:
    if not isinstance(reply, dict):
        raise RemoteMCPError("invalid JSON-RPC reply")
    if isinstance(reply.get("error"), dict):
        raise RemoteMCPError("JSON-RPC error code {}".format(reply["error"].get("code", "unknown")))
    result = reply.get("result")
    if not isinstance(result, dict):
        raise RemoteMCPError("JSON-RPC reply has no result")
    if result.get("isError"):
        raise RemoteMCPError("MCP tool returned isError")
    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            try:
                value = json.loads(block.get("text", ""))
            except (TypeError, ValueError):
                raise RemoteMCPError("mlog_kb returned non-JSON text") from None
            if isinstance(value, dict):
                return value
    raise RemoteMCPError("mlog_kb reply has no JSON text result")


def _read_sse_response(response, request_id) -> tuple[dict, int]:
    """Read SSE messages until the matching JSON-RPC response arrives."""
    size = 0
    data_lines = []

    def consume_event() -> dict | None:
        nonlocal data_lines
        if not data_lines:
            return None
        data = "\n".join(data_lines)
        data_lines = []
        try:
            message = json.loads(data)
        except ValueError:
            raise RemoteMCPError("SSE event contained invalid JSON") from None
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            raise RemoteMCPError("SSE event was not a JSON-RPC message")
        if (request_id is not None and message.get("id") == request_id
                and ("result" in message or "error" in message)):
            return message
        return None

    while True:
        raw_line = response.readline()
        if not raw_line:
            break
        size += len(raw_line)
        try:
            line = raw_line.decode("utf-8")
        except UnicodeDecodeError:
            raise RemoteMCPError("SSE response was not UTF-8") from None
        line = line.rstrip("\r\n")
        if line == "":
            message = consume_event()
            if message is not None:
                return message, size
            continue
        if line.startswith(":"):
            continue
        field, separator, value = line.partition(":")
        if field == "data":
            if separator and value.startswith(" "):
                value = value[1:]
            data_lines.append(value)

    message = consume_event()
    if message is not None:
        return message, size
    if request_id is None:
        return {}, size
    raise RemoteMCPError("SSE response omitted the matching JSON-RPC response")


def _valid_source_revision(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value) is not None


def _valid_sha256(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _source_line_bounds(value) -> tuple[int, int] | None:
    if not isinstance(value, dict):
        return None
    start, end = value.get("start"), value.get("end")
    if (type(start) is not int or type(end) is not int
            or start < 1 or end < start or value.get("unit") != "source_line"):
        return None
    return start, end


def _has_nonempty_content(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return any(_has_nonempty_content(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_nonempty_content(item) for item in value)
    return True


def _search_payload_issue(evidence: dict) -> str | None:
    selector = evidence.get("selector")
    if selector is not None:
        if (not isinstance(selector, str)
                or re.fullmatch(r"(?:id|name)=([A-Za-z0-9_.-]{1,128})", selector) is None):
            return "Search evidence selector was invalid"
        if evidence.get("line_range") is not None:
            return "Search evidence mixed a selector with a physical line range"
        return None
    if _source_line_bounds(evidence.get("line_range")) is None:
        return "Search evidence had no valid source line range or selector"
    return None


def _read_payload_issue(search_evidence: dict, read: dict) -> str | None:
    selector = search_evidence.get("selector")
    if selector is not None:
        match = re.fullmatch(r"(id|name)=([A-Za-z0-9_.-]{1,128})", selector)
        if match is None or read.get("selector") != selector:
            return "Read selector did not match Search evidence"
        record = read.get("record")
        if not isinstance(record, dict) or not record:
            return "Read record was missing or empty"
        field, value = match.groups()
        if str(record.get(field)) != value:
            return "Read record field did not match its selector"
        content = {key: value for key, value in record.items() if key != field}
        if not _has_nonempty_content(content):
            return "Read record had no non-empty content"
        return None

    text = read.get("text")
    if not isinstance(text, str) or not text.strip():
        return "Read text was missing or empty"
    expected = _source_line_bounds(search_evidence.get("line_range"))
    actual = _source_line_bounds(read.get("line_range"))
    if expected is None or actual is None:
        return "Read line range was missing or invalid"
    text_line_count = text.count("\n") + 1
    range_line_count = actual[1] - actual[0] + 1
    if text_line_count != range_line_count:
        return "Read text line count did not match its line range"
    if actual[0] != expected[0] or actual[1] > expected[1]:
        return "Read line range was outside Search evidence"
    if actual[1] < expected[1] and read.get("truncated") is not True:
        return "Read returned only part of the Search range without marking truncation"
    return None


def evidence_reference(result: dict) -> tuple[str | None, dict]:
    citation = result.get("citation")
    if isinstance(citation, dict) and isinstance(citation.get("evidence_ref"), str):
        return citation["evidence_ref"], citation
    for hit in result.get("hits") or []:
        if isinstance(hit, dict) and isinstance(hit.get("evidence_ref"), str):
            return hit["evidence_ref"], hit
    return None, {}


def _search_evidence_items(result: dict) -> list[dict]:
    """Return every Search citation that can be checked against a sample target."""
    items = []
    citation = result.get("citation")
    if isinstance(citation, dict):
        items.append(citation)
    hits = result.get("hits")
    if isinstance(hits, list):
        items.extend(hit for hit in hits if isinstance(hit, dict))
    return items


def _expected_evidence_references(sample: dict) -> list[dict]:
    refs = sample.get("evidence_refs")
    if not isinstance(refs, list):
        return []
    return [ref for ref in refs if isinstance(ref, dict)]


def _expected_evidence_match(evidence: dict, reference: dict) -> bool:
    """Match a result to an adjudicated path and range/selector.

    Direct support and interpretation references must overlap at least 80% of
    one reviewed source range. References explicitly labeled as partial or
    related context need only overlap the reviewed range; they remain context,
    not a claim that the query is answerable.
    """
    expected_path = reference.get("path")
    actual_path = evidence.get("path")
    if not isinstance(expected_path, str):
        return False

    expected_selector = reference.get("selector")
    if expected_selector is None and "#" in expected_path:
        _path, _separator, expected_selector = expected_path.partition("#")
        expected_path = _path
    if actual_path != expected_path:
        return False
    if expected_selector is not None:
        return evidence.get("selector") == expected_selector

    actual = _source_line_bounds(evidence.get("line_range"))
    ranges = reference.get("line_ranges")
    if actual is None or not isinstance(ranges, list):
        return False
    role = str(reference.get("evidence_role") or reference.get("role") or "")
    partial_context = any(label in role for label in ("partial", "related", "context"))
    for line_range in ranges:
        if (not isinstance(line_range, (list, tuple)) or len(line_range) != 2
                or type(line_range[0]) is not int or type(line_range[1]) is not int
                or line_range[0] < 1 or line_range[1] < line_range[0]):
            continue
        expected_start, expected_end = line_range
        overlap = max(0, min(actual[1], expected_end) - max(actual[0], expected_start) + 1)
        if overlap and (partial_context or
                        overlap / (expected_end - expected_start + 1) >= 0.8):
            return True
    return False


def _read_matches_expected_reference(read: dict, reference: dict) -> bool:
    """Verify that the payload actually returned by Read contains the reviewed evidence."""
    read_evidence = {
        "path": read.get("path"),
        "selector": read.get("selector"),
        "line_range": read.get("line_range"),
    }
    if not _expected_evidence_match(read_evidence, reference):
        return False

    expected_path = reference.get("path")
    expected_selector = reference.get("selector")
    if expected_selector is None and isinstance(expected_path, str) and "#" in expected_path:
        _path, _separator, expected_selector = expected_path.partition("#")
    if expected_selector is None:
        return True

    match = re.fullmatch(r"(id|name)=([A-Za-z0-9_.-]{1,128})", expected_selector)
    record = read.get("record")
    if match is None or not isinstance(record, dict) or not record:
        return False
    field, value = match.groups()
    if read.get("selector") != expected_selector or str(record.get(field)) != value:
        return False
    return _has_nonempty_content({key: value for key, value in record.items() if key != field})


def _has_search_hit(result: dict) -> bool:
    """Count unreferenced compact candidates as hits, not as a safe abstention."""
    if result.get("hits") or isinstance(result.get("citation"), dict):
        return True
    try:
        return int(result.get("unavailable_hits") or 0) > 0
    except (TypeError, ValueError):
        return False


def _expected_no_evidence(sample: dict, references: list[dict]) -> bool:
    if references or "evidence_refs" not in sample:
        return False
    if sample.get("knowledge_answerability") not in ("unsupported", "out_of_scope"):
        return False
    dispositions = sample.get("expected_dispositions")
    return isinstance(dispositions, list) and any(
        item in ("abstain", "clarify") for item in dispositions
    )


def mode_issue(result: dict, expected: str | None) -> str | None:
    expected = expected or EXPECTED_MODE
    mode = result.get("mode")
    if mode not in ("structured", expected):
        return "expected {}, got {}".format(expected, mode or "missing")
    if mode == "sparse":
        source = result.get("mode_source", "auto")
        if source not in ("explicit", "auto"):
            return "sparse mode has invalid mode_source"
        if source == "auto":
            if result.get("degraded") is not True:
                return "automatically selected sparse mode was not marked degraded"
            if result.get("degradation_reason") != "embedding_runtime_unavailable":
                return "automatically selected sparse mode did not report embedding_runtime_unavailable"
        elif result.get("degradation_reason") == "embedding_runtime_unavailable":
            return "explicit sparse mode falsely reported embedding_runtime_unavailable"
    if mode == "hybrid" and result.get("degraded") is True:
        return "hybrid mode was unexpectedly marked degraded"
    return None


class HTTPMCPClient:
    def __init__(self, url: str, token: str, timeout: float, interval: float,
                 *, allow_loopback_http: bool = False):
        self.url = normalize_mcp_url(url, allow_loopback_http=allow_loopback_http)
        if not token:
            raise ValueError("MLOG_MCP_TOKEN is required")
        self.token, self.timeout, self.interval = token, timeout, interval
        self.opener = build_opener(_NoRedirectHandler())
        self.request_id = 0
        self.session_id = None
        self.last_tool_call = 0.0

    def post(self, payload: dict) -> tuple[dict, int, float]:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {"Authorization": "Bearer " + self.token,
                   "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        started = time.monotonic()
        try:
            with self.opener.open(Request(self.url, data=body, headers=headers, method="POST"),
                                  timeout=self.timeout) as response:
                self.session_id = response.headers.get("Mcp-Session-Id") or self.session_id
                content_type = (response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if content_type == "text/event-stream":
                    reply, response_size = _read_sse_response(response, payload.get("id"))
                    raw = None
                else:
                    raw = response.read()
                    response_size = len(raw)
        except HTTPError as exc:
            raise RemoteMCPError("HTTP status {}".format(exc.code)) from None
        except URLError as exc:
            reason = getattr(exc, "reason", None)
            raise RemoteMCPError("HTTP transport failed ({})".format(
                type(reason).__name__ if reason is not None else "connection error")) from None
        elapsed = (time.monotonic() - started) * 1000
        if raw is None:
            return reply, response_size, elapsed
        if not raw:
            return {}, 0, elapsed
        if content_type != "application/json":
            raise RemoteMCPError("HTTP response Content-Type was unsupported")
        try:
            reply = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise RemoteMCPError("HTTP response was not JSON") from None
        if not isinstance(reply, dict):
            raise RemoteMCPError("HTTP response was not a JSON-RPC object")
        return reply, response_size, elapsed

    def next_id(self) -> int:
        self.request_id += 1
        return self.request_id

    def initialize(self) -> dict:
        rid = self.next_id()
        reply, _, _ = self.post({
            "jsonrpc": "2.0", "id": rid, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "mlogent-ecs-c2", "version": "1.0.0"}},
        })
        if reply.get("error") or not isinstance(reply.get("result"), dict):
            raise RemoteMCPError("MCP initialize failed")
        self.post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        return reply["result"]

    def tools_list(self) -> list[dict]:
        rid = self.next_id()
        reply, _, _ = self.post({"jsonrpc": "2.0", "id": rid, "method": "tools/list", "params": {}})
        tools = (reply.get("result") or {}).get("tools")
        if not isinstance(tools, list):
            raise RemoteMCPError("tools/list returned an invalid result")
        return tools

    def call_kb(self, arguments: dict) -> tuple[dict, int, float]:
        wait = self.interval - (time.monotonic() - self.last_tool_call)
        if self.last_tool_call and wait > 0:
            time.sleep(wait)
        rid = self.next_id()
        self.last_tool_call = time.monotonic()
        reply, size, elapsed = self.post({
            "jsonrpc": "2.0", "id": rid, "method": "tools/call",
            "params": {"name": "mlog_kb", "arguments": arguments},
        })
        if reply.get("id") != rid:
            raise RemoteMCPError("JSON-RPC response id mismatch")
        return decode_tool_result(reply), size, elapsed


class _NoRedirectHandler(HTTPRedirectHandler):
    """Never forward bearer-authenticated MCP requests through a redirect."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sample_ids_sha256(sample_ids: list[str]) -> str:
    return _sha256(("\n".join(sample_ids) + "\n").encode("utf-8"))


def _load_frozen_manifest() -> dict:
    try:
        manifest = json.loads(SLICE_MANIFEST.read_text(encoding="utf-8"))
        b2_manifest = json.loads(B2_MANIFEST.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ValueError("could not read frozen Calibration slice manifests") from exc
    if not isinstance(manifest, dict) or not isinstance(b2_manifest, dict):
        raise ValueError("frozen Calibration slice manifests must be JSON objects")
    b2_snapshot = b2_manifest.get("knowledge_snapshot")
    if not isinstance(b2_snapshot, dict):
        b2_snapshot = {}
    frozen_values = (
        (manifest.get("slice_sha256"), FROZEN_SLICE_SHA256, "slice SHA-256"),
        (manifest.get("parent_b2_corpus_sha256"), FROZEN_B2_CORPUS_SHA256,
         "parent B2 corpus SHA-256"),
        (manifest.get("sample_count"), FROZEN_SAMPLE_COUNT, "sample count"),
        (manifest.get("sample_ids_sha256"), FROZEN_SAMPLE_IDS_SHA256,
         "sample IDs SHA-256"),
        (b2_snapshot.get("corpus_sha256"),
         FROZEN_B2_CORPUS_SHA256, "B2 manifest corpus SHA-256"),
    )
    for actual, expected, label in frozen_values:
        if actual != expected:
            raise ValueError("frozen Calibration manifest has an unexpected " + label)
    return manifest


def load_samples(path: Path, limit: int) -> tuple[list[dict], bytes]:
    raw = path.read_bytes()
    manifest = _load_frozen_manifest()
    try:
        rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("Calibration slice is not valid UTF-8 JSONL") from exc
    if not rows:
        raise ValueError("Calibration slice is empty")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Calibration slice rows must be JSON objects")
        if row.get("source_split") != "calibration" or row.get("validation_used") is not False:
            raise ValueError("only Calibration rows with validation_used=false are accepted")
        if not isinstance(row.get("sample_id"), str) or not isinstance(row.get("query"), str):
            raise ValueError("Calibration row is missing sample_id or query")
        digest = row.get("b2_corpus_sha256")
        if digest != manifest["parent_b2_corpus_sha256"]:
            raise ValueError("Calibration row has the wrong parent B2 corpus SHA-256")
    if len({row["b2_corpus_sha256"] for row in rows}) != 1:
        raise ValueError("Calibration rows do not share one B2 corpus snapshot")
    sample_ids = [row["sample_id"] for row in rows]
    if len(set(sample_ids)) != len(sample_ids):
        raise ValueError("Calibration slice contains duplicate sample_id values")
    if len(rows) != manifest["sample_count"]:
        raise ValueError("Calibration slice sample count does not match the frozen manifest")
    if _sample_ids_sha256(sample_ids) != manifest["sample_ids_sha256"]:
        raise ValueError("Calibration sample IDs do not match the frozen manifest SHA-256")
    if _sha256(raw) != manifest["slice_sha256"]:
        raise ValueError("Calibration slice bytes do not match the frozen manifest SHA-256")
    if not 1 <= limit <= FROZEN_SAMPLE_COUNT:
        raise ValueError("sample limit must be between 1 and {}".format(FROZEN_SAMPLE_COUNT))
    return rows[:limit], raw


def med(values: list[float]) -> float | None:
    return round(statistics.median(values), 2) if values else None


def run(client: HTTPMCPClient, samples: list[dict], slice_bytes: bytes,
        expected_mode: str | None = EXPECTED_MODE) -> dict:
    expected_mode = expected_mode or EXPECTED_MODE
    if expected_mode != EXPECTED_MODE:
        raise ValueError("ECS Sparse acceptance requires expected_mode=sparse")
    if not samples:
        raise ValueError("ECS Sparse acceptance requires at least one Calibration sample")
    expected_corpus_sha256 = samples[0].get("b2_corpus_sha256")
    if any(sample.get("b2_corpus_sha256") != expected_corpus_sha256 for sample in samples):
        raise ValueError("Calibration rows do not share one B2 corpus snapshot")
    server = client.initialize()
    tools = client.tools_list()
    tool = next((item for item in tools if item.get("name") == "mlog_kb"), None)
    props = ((tool or {}).get("inputSchema") or {}).get("properties") or {}
    missing = {"action", "response_mode"} - set(props)
    if not tool or missing:
        raise RemoteMCPError("remote mlog_kb is missing Search/Read schema fields")

    rows, failures, modes = [], [], {}
    full_bytes = search_bytes = read_bytes = 0
    full_ms, search_ms, read_ms = [], [], []
    index_meta = None
    index_meta_signature = None
    index_meta_seen = False
    source_snapshot = None
    for sample in samples:
        sid, query = sample["sample_id"], sample["query"]
        try:
            legacy, n_full, t_full = client.call_kb({"query": query, "kind": "knowledge"})
            compact, n_search, t_search = client.call_kb({
                "query": query, "kind": "knowledge", "response_mode": "compact", "k": 3,
            })
        except RemoteMCPError as exc:
            failures.append({"sample_id": sid, "check": "search", "reason": str(exc)})
            continue
        full_bytes += n_full
        search_bytes += n_search
        full_ms.append(t_full)
        search_ms.append(t_search)

        mode = str(compact.get("mode") or "missing")
        modes[mode] = modes.get(mode, 0) + 1
        issue = mode_issue(compact, expected_mode)
        if issue:
            failures.append({"sample_id": sid, "check": "retrieval_mode", "reason": issue})
        if legacy.get("mode") != compact.get("mode"):
            failures.append({"sample_id": sid, "check": "legacy_compact_mode",
                             "reason": "legacy and compact modes differ"})

        snapshot = compact.get("snapshot") if isinstance(compact.get("snapshot"), dict) else {}
        raw_index = snapshot.get("index")
        index_identity = raw_index if isinstance(raw_index, dict) else None
        index = index_identity or {}
        identity = {
            "corpus_sha256": snapshot.get("corpus_sha256"),
            "source_revision": snapshot.get("source_revision"),
            "source_worktree_dirty": snapshot.get("source_worktree_dirty"),
        }
        if source_snapshot is None:
            source_snapshot = identity
        elif identity != source_snapshot:
            failures.append({"sample_id": sid, "check": "snapshot_consistency",
                             "reason": "source snapshot changed during the remote run"})
        if identity["corpus_sha256"] != expected_corpus_sha256:
            failures.append({"sample_id": sid, "check": "b2_corpus_binding",
                             "reason": "remote source corpus does not match the frozen B2 slice"})
        if identity["source_worktree_dirty"] is not False:
            failures.append({"sample_id": sid, "check": "source_worktree",
                             "reason": "remote source worktree cleanliness was not confirmed"})
        if not _valid_source_revision(identity["source_revision"]):
            failures.append({"sample_id": sid, "check": "source_revision",
                             "reason": "remote source revision is not a full Git object ID"})
        signature = json.dumps(index_identity, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":"))
        if not index_meta_seen:
            index_meta = dict(index_identity) if index_identity is not None else None
            index_meta_signature = signature
            index_meta_seen = True
        elif signature != index_meta_signature:
            failures.append({"sample_id": sid, "check": "index_metadata_stability",
                             "reason": "complete active index metadata changed during the remote run"})
        if mode != "structured" and index.get("state") != "available":
            failures.append({"sample_id": sid, "check": "active_index",
                             "reason": "indexed retrieval did not report an available index"})
        if mode != "structured" and not _valid_source_revision(index.get("source_revision")):
            failures.append({"sample_id": sid, "check": "index_source_revision",
                             "reason": "active index lacks a full Git build revision"})
        if mode != "structured" and index.get("source_worktree_dirty") != "0":
            failures.append({"sample_id": sid, "check": "index_source_worktree",
                             "reason": "active index build was not confirmed clean"})
        if mode != "structured" and index.get("corpus_sha256") != identity["corpus_sha256"]:
            failures.append({"sample_id": sid, "check": "index_corpus_binding",
                             "reason": "active index corpus does not match source snapshot"})
        try:
            dimensions = int(index.get("embedding_dimensions") or 0)
        except (TypeError, ValueError):
            dimensions = 0
        if mode != "structured" and (dimensions <= 0 or not index.get("embedding_model")):
            failures.append({"sample_id": sid, "check": "vector_metadata",
                             "reason": "index metadata lacks an embedding model or positive dimension"})

        expected_refs = _expected_evidence_references(sample)
        expected_no_evidence = _expected_no_evidence(sample, expected_refs)
        evidence_items = _search_evidence_items(compact)
        matching_items = [item for item in evidence_items
                          if any(_expected_evidence_match(item, target)
                                 for target in expected_refs)]
        preferred_items = matching_items + [item for item in evidence_items
                                             if item not in matching_items]
        evidence = next((item for item in preferred_items if item.get("evidence_ref")),
                        preferred_items[0] if preferred_items else {})
        ref = evidence.get("evidence_ref")
        read_status, n_read, t_read = "not_attempted", 0, None
        read_attempted = False
        read_truncated = None
        read_result = None
        read_matches_expected_reference = None
        read_path, line_range = evidence.get("path"), evidence.get("line_range")
        digest = evidence.get("content_sha256")
        no_evidence_status = None
        if expected_no_evidence:
            found_any_hit = _has_search_hit(legacy) or _has_search_hit(compact)
            no_evidence_status = "unadjudicated_hit" if found_any_hit else "expected_no_hit"
            if found_any_hit:
                failures.append({
                    "sample_id": sid, "check": "expected_no_evidence",
                    "reason": "sample expects abstention/clarification but retrieval returned an unadjudicated hit",
                })
        if not ref and expected_refs:
            failures.append({"sample_id": sid, "check": "evidence_ref",
                             "reason": "compact Search returned no readable evidence reference for an expected evidence sample"})
        elif ref and (not isinstance(read_path, str) or not read_path.strip()
              or not _valid_sha256(digest)):
            read_status = "invalid_search_evidence"
            failures.append({"sample_id": sid, "check": "evidence_identity",
                             "reason": "Search evidence lacks a path or valid content SHA-256"})
        elif ref and _search_payload_issue(evidence):
            read_status = "invalid_search_evidence"
            failures.append({"sample_id": sid, "check": "evidence_payload",
                             "reason": _search_payload_issue(evidence)})
        elif ref:
            try:
                read_attempted = True
                read, n_read, t_read = client.call_kb({"action": "read", "evidence_ref": ref})
                read_result = read
                read_status = str(read.get("status") or "missing")
                if read_status != "ok":
                    failures.append({"sample_id": sid, "check": "evidence_read",
                                     "reason": "Read status was " + read_status})
                read_path = read.get("path")
                line_range = read.get("line_range")
                digest = read.get("content_sha256")
                read_truncated = read.get("truncated") is True
                if read_status == "ok":
                    identity_mismatches = []
                    if read.get("evidence_ref") != ref:
                        identity_mismatches.append("evidence_ref")
                    if read_path != evidence["path"]:
                        identity_mismatches.append("path")
                    if digest != evidence["content_sha256"]:
                        identity_mismatches.append("content_sha256")
                    if identity_mismatches:
                        read_status = "identity_mismatch"
                        failures.append({
                            "sample_id": sid, "check": "evidence_read_identity",
                            "reason": "Read result did not match Search evidence fields: "
                                     + ", ".join(identity_mismatches),
                        })
                    else:
                        payload_issue = _read_payload_issue(evidence, read)
                        if payload_issue:
                            read_status = "invalid_payload"
                            failures.append({"sample_id": sid, "check": "evidence_payload",
                                             "reason": payload_issue})
                read_bytes += n_read
                if t_read is not None:
                    read_ms.append(t_read)
            except RemoteMCPError as exc:
                read_status = "error"
                failures.append({"sample_id": sid, "check": "evidence_read", "reason": str(exc)})

        if expected_refs and read_status == "ok":
            read_matches_expected_reference = any(
                _read_matches_expected_reference(read_result, target)
                for target in expected_refs)

        coverage_status = "not_required" if not expected_refs else "unmatched_search_evidence"
        matched_role = None
        if expected_refs:
            if not evidence_items:
                coverage_status = "no_search_hit"
            elif not matching_items:
                coverage_status = "path_or_range_mismatch"
            elif not ref or evidence not in matching_items:
                coverage_status = "matching_hit_without_evidence_ref"
            elif read_status != "ok":
                coverage_status = "read_integrity_failed"
            else:
                matched_reference = next(
                    (target for target in expected_refs
                     if (_expected_evidence_match(evidence, target)
                         and _read_matches_expected_reference(read_result, target))), None)
                if matched_reference is None:
                    coverage_status = "read_did_not_match_expected_reference"
                else:
                    coverage_status = "covered"
                    matched_role = (matched_reference.get("evidence_role")
                                    or matched_reference.get("role"))
            if coverage_status != "covered":
                failures.append({
                    "sample_id": sid, "check": "expected_evidence_coverage",
                    "reason": "no readable Search → Read result matched an adjudicated evidence path and range/selector",
                })

        try:
            unavailable_hits = max(0, int(compact.get("unavailable_hits") or 0))
        except (TypeError, ValueError):
            unavailable_hits = 0
        rows.append({
            "sample_id": sid, "mode": mode, "status": compact.get("status"),
            "degraded": compact.get("degraded"),
            "degradation_reason": compact.get("degradation_reason"),
            "hit_count": len(compact.get("hits") or []) + unavailable_hits,
            "index_state": index.get("state"),
            "embedding_model": index.get("embedding_model"),
            "embedding_dimensions": index.get("embedding_dimensions"),
            "expected_evidence_coverage": coverage_status,
            "matched_evidence_role": matched_role,
            "read_matches_expected_reference": read_matches_expected_reference,
            "expected_no_evidence": no_evidence_status,
            "read_attempted": read_attempted,
            "read_truncated": read_truncated,
            "read_completeness": ("not_attempted" if not read_attempted else
                                  "complete" if read_status == "ok" and not read_truncated else
                                  "truncated" if read_status == "ok" else "invalid"),
            "read_status": read_status, "evidence_path": read_path,
            "line_range": line_range, "content_sha256": digest,
            "legacy_response_bytes": n_full, "compact_search_bytes": n_search,
            "read_response_bytes": n_read,
            "legacy_latency_ms": round(t_full, 2),
            "compact_search_latency_ms": round(t_search, 2),
            "read_latency_ms": round(t_read, 2) if t_read is not None else None,
        })

    if modes.get(EXPECTED_MODE, 0) == 0:
        failures.append({"check": "expected_mode_exercised",
                         "reason": "no query exercised the expected retrieval mode"})
    compact_total = search_bytes + read_bytes
    savings = (full_bytes - compact_total) / full_bytes * 100 if full_bytes else None
    expected_evidence_samples = [sample for sample in samples
                                 if _expected_evidence_references(sample)]
    expected_no_evidence_samples = [sample for sample in samples
                                    if _expected_no_evidence(
                                        sample, _expected_evidence_references(sample))]
    evidence_rows = [row for row in rows if row["expected_evidence_coverage"] != "not_required"]
    covered_rows = [row for row in evidence_rows
                    if row["expected_evidence_coverage"] == "covered"]
    expected_no_evidence_rows = [row for row in rows if row["expected_no_evidence"] is not None]
    correct_no_hit_rows = [row for row in expected_no_evidence_rows
                           if row["expected_no_evidence"] == "expected_no_hit"]
    unadjudicated_hit_rows = [row for row in expected_no_evidence_rows
                              if row["expected_no_evidence"] == "unadjudicated_hit"]
    read_attempts = [row for row in rows if row["read_attempted"]]
    valid_reads = [row for row in read_attempts if row["read_status"] == "ok"]
    failed_reads = [row for row in read_attempts if row["read_status"] != "ok"]
    complete_reads = [row for row in valid_reads if row["read_completeness"] == "complete"]
    truncated_reads = [row for row in valid_reads if row["read_completeness"] == "truncated"]
    valid_reads_for_expected_evidence = [row for row in evidence_rows
                                         if row["read_status"] == "ok"]
    complete = len(rows) == len(samples)
    status = ("FAIL" if failures or not complete else
              "PASS" if len(samples) == 15 else "PARTIAL")
    return {
        "schema": "mlogent-remote-mcp-c2/v2",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "expected_mode": expected_mode,
        "expected_b2_corpus_sha256": expected_corpus_sha256,
        "observed_source_snapshot": source_snapshot,
        "scope": "real remote HTTP MCP retrieval only; no answer generation",
        "server": {"name": (server.get("serverInfo") or {}).get("name"),
                   "version": (server.get("serverInfo") or {}).get("version"),
                   "protocol_version": server.get("protocolVersion")},
        "slice": {
            "sha256": hashlib.sha256(slice_bytes).hexdigest(),
            "sample_count": len(samples),
            "sample_ids": [row["sample_id"] for row in samples],
            "sample_ids_sha256": _sample_ids_sha256([row["sample_id"] for row in samples]),
            "source_split": "calibration", "validation_used": False,
        },
        "index_metadata": index_meta, "retrieval_modes": modes,
        "totals": {
            "legacy_full_response_bytes": full_bytes,
            "compact_search_response_bytes": search_bytes,
            "read_response_bytes": read_bytes,
            "compact_search_plus_read_bytes": compact_total,
            "byte_savings_percent": round(savings, 2) if savings is not None else None,
            "legacy_full_median_latency_ms": med(full_ms),
            "compact_search_median_latency_ms": med(search_ms),
            "read_median_latency_ms": med(read_ms),
            "readable_evidence_count": sum(row["read_status"] == "ok" for row in rows),
            "completed_sample_count": len(rows),
        },
        "evidence_coverage": {
            "expected_sample_count": len(expected_evidence_samples),
            "covered_sample_count": len(covered_rows),
            "sample_coverage_rate": (len(covered_rows) / len(expected_evidence_samples)
                                     if expected_evidence_samples else None),
            "adjudicated_reference_entry_count": sum(
                len(_expected_evidence_references(sample)) for sample in samples),
        },
        "expected_no_evidence_handling": {
            "expected_sample_count": len(expected_no_evidence_samples),
            "correct_no_hit_count": len(correct_no_hit_rows),
            "unadjudicated_hit_count": len(unadjudicated_hit_rows),
            "unclassified_count": (len(expected_no_evidence_samples)
                                   - len(correct_no_hit_rows) - len(unadjudicated_hit_rows)),
            "expected_refusal_rate": (len(correct_no_hit_rows) / len(expected_no_evidence_samples)
                                      if expected_no_evidence_samples else None),
        },
        "read_integrity": {
            "attempted_count": len(read_attempts),
            "valid_count": len(valid_reads),
            "complete_count": len(complete_reads),
            "truncated_count": len(truncated_reads),
            "failed_count": len(failed_reads),
            "expected_evidence_valid_read_count": len(valid_reads_for_expected_evidence),
            "expected_evidence_without_valid_read_count": (
                len(expected_evidence_samples) - len(valid_reads_for_expected_evidence)),
        },
        "limitations": [
            "embedding_dimensions is index metadata, not a vector-row completeness check.",
            "Sparse mode validates the SQLite FTS5 query path, not Dense/Hybrid availability.",
            "This runner does not generate or grade final answers; final-answer quality remains NOT_RUN.",
        ],
        "failures": failures, "rows": rows,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read-only remote ECS MCP Search → Read acceptance")
    parser.add_argument("--url", default=os.environ.get("MLOG_MCP_URL"))
    parser.add_argument("--slice", type=Path, default=DEFAULT_SLICE)
    parser.add_argument("--max-samples", type=int, default=15)
    parser.add_argument("--interval-seconds", type=float, default=2.1)
    parser.add_argument("--timeout-seconds", type=float, default=30.0)
    parser.add_argument("--expected-mode", choices=(EXPECTED_MODE,), default=EXPECTED_MODE)
    parser.add_argument("--allow-loopback-http", action="store_true",
                        help="allow plain HTTP only for localhost or a loopback IP (local tests)")
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    token = os.environ.get("MLOG_MCP_TOKEN", "")
    if not args.url:
        parser.error("set MLOG_MCP_URL or pass --url")
    if not token:
        parser.error("set MLOG_MCP_TOKEN in the environment; do not put credentials on the command line")
    if not 1 <= args.max_samples <= 15:
        parser.error("--max-samples must be between 1 and 15")
    if args.interval_seconds < 2.0:
        parser.error("--interval-seconds must be at least 2.0 for the reader profile's 30 rpm quota")
    if args.timeout_seconds <= 0:
        parser.error("--timeout-seconds must be positive")
    try:
        samples, raw = load_samples(args.slice, args.max_samples)
        report = run(HTTPMCPClient(args.url, token, args.timeout_seconds, args.interval_seconds,
                                   allow_loopback_http=args.allow_loopback_http),
                     samples, raw, args.expected_mode)
    except (OSError, ValueError, RemoteMCPError) as exc:
        print("remote C2 acceptance failed: {}".format(exc), file=sys.stderr)
        return 1
    output = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)
    return 0 if report["status"] in ("PASS", "PARTIAL") else 1


if __name__ == "__main__":
    raise SystemExit(main())
