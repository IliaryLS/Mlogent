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
sys.path.insert(0, str(ROOT / "tools"))
try:
    import knowledge_corpus
except ModuleNotFoundError:  # main can precede the reviewed version registry PR
    knowledge_corpus = None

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


def _search_overlaps_expected_reference(evidence: dict, reference: dict) -> bool:
    """Match a Search chunk that contributes any reviewed source lines.

    A multi-chunk answer may need several independent Search references. Keep
    the original per-reference coverage threshold for final acceptance, but do
    not discard a relevant chunk merely because it covers less than 80% alone.
    """
    expected_path = reference.get("path")
    expected_selector = reference.get("selector")
    if expected_selector is None and isinstance(expected_path, str) and "#" in expected_path:
        expected_path, _separator, expected_selector = expected_path.partition("#")
    if not isinstance(expected_path, str) or evidence.get("path") != expected_path:
        return False
    if expected_selector is not None:
        return evidence.get("selector") == expected_selector
    actual = _source_line_bounds(evidence.get("line_range"))
    ranges = reference.get("line_ranges")
    if actual is None or not isinstance(ranges, list):
        return False
    for line_range in ranges:
        if (not isinstance(line_range, (list, tuple)) or len(line_range) != 2
                or type(line_range[0]) is not int or type(line_range[1]) is not int
                or line_range[0] < 1 or line_range[1] < line_range[0]):
            continue
        if max(0, min(actual[1], line_range[1]) - max(actual[0], line_range[0]) + 1):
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


def _read_union_matches_expected_reference(reads: list[dict], reference: dict) -> bool:
    """Check frozen evidence coverage from a union of individually read chunks."""
    expected_path = reference.get("path")
    expected_selector = reference.get("selector")
    if expected_selector is None and isinstance(expected_path, str) and "#" in expected_path:
        expected_path, _separator, expected_selector = expected_path.partition("#")
    if expected_selector is not None:
        return any(_read_matches_expected_reference(read, reference) for read in reads)
    ranges = reference.get("line_ranges")
    if not isinstance(expected_path, str) or not isinstance(ranges, list):
        return False
    actual_ranges = []
    for read in reads:
        if read.get("path") != expected_path:
            continue
        bounds = _source_line_bounds(read.get("line_range"))
        if bounds is not None and _has_nonempty_content(read.get("text")):
            actual_ranges.append(bounds)
    role = str(reference.get("evidence_role") or reference.get("role") or "")
    partial_context = any(label in role for label in ("partial", "related", "context"))
    for line_range in ranges:
        if (not isinstance(line_range, (list, tuple)) or len(line_range) != 2
                or type(line_range[0]) is not int or type(line_range[1]) is not int
                or line_range[0] < 1 or line_range[1] < line_range[0]):
            continue
        start, end = line_range
        intervals = sorted((max(start, low), min(end, high)) for low, high in actual_ranges
                           if max(start, low) <= min(end, high))
        covered = 0
        cursor = None
        for low, high in intervals:
            if cursor is None or low > cursor + 1:
                covered += high - low + 1
                cursor = high
            elif high > cursor:
                covered += high - cursor
                cursor = high
        if covered and (partial_context or covered / (end - start + 1) >= 0.8):
            return True
    return False


_READ_PAGE_LINE_LIMIT = 120


def _read_full_reference(client, evidence: dict) -> dict:
    """Read and validate every page for one Search-issued Evidence Reference."""
    ref = evidence.get("evidence_ref")
    expected_path = evidence.get("path")
    expected_digest = evidence.get("content_sha256")
    selector = evidence.get("selector")
    if (not isinstance(ref, str) or not isinstance(expected_path, str)
            or not _valid_sha256(expected_digest)):
        return {"status": "invalid_search_evidence", "result": None, "pages": [],
                "page_count": 0, "response_bytes": 0, "latency_ms": 0.0,
                "fully_read": False, "issue": "Search evidence lacks a valid identity"}

    base_args = {"action": "read", "evidence_ref": ref}
    if selector is not None:
        read, response_bytes, latency_ms = client.call_kb(base_args)
        page = {
            "line_range": read.get("line_range"),
            "evidence_ref_matches": read.get("evidence_ref") == ref,
            "path_matches": read.get("path") == expected_path,
            "content_sha256_matches": read.get("content_sha256") == expected_digest,
            "complete": False,
        }
        issue = None
        failure_check = None
        if read.get("status") != "ok":
            issue = "Read status was " + str(read.get("status") or "missing")
            failure_check = "evidence_read"
        elif not page["evidence_ref_matches"] or not page["path_matches"] or not page["content_sha256_matches"]:
            issue = "Read identity changed for the Evidence Reference"
            failure_check = "evidence_read_identity"
        else:
            issue = _read_payload_issue(evidence, read)
            failure_check = "evidence_payload" if issue else None
        page["complete"] = issue is None
        status = ("ok" if issue is None else
                  "identity_mismatch" if failure_check == "evidence_read_identity" else
                  "invalid_payload")
        return {"status": status, "result": read, "pages": [page], "page_count": 1,
                "response_bytes": response_bytes, "latency_ms": latency_ms,
                "fully_read": issue is None, "issue": issue,
                "failure_check": failure_check}

    expected = _source_line_bounds(evidence.get("line_range"))
    if expected is None:
        return {"status": "invalid_search_evidence", "result": None, "pages": [],
                "page_count": 0, "response_bytes": 0, "latency_ms": 0.0,
                "fully_read": False, "issue": "Search evidence has no valid source line range"}
    expected_start, expected_end = expected
    next_start = expected_start
    page_results = []
    page_manifest = []
    response_bytes = 0
    latency_ms = 0.0
    issue = None
    failure_check = None
    failure_status = "invalid_payload"
    first = True
    max_pages = min(10001, expected_end - expected_start + 1)
    for _ in range(max_pages):
        arguments = dict(base_args)
        requested_end = min(expected_end, next_start + _READ_PAGE_LINE_LIMIT - 1)
        if not first:
            arguments.update({"start_line": next_start, "end_line": requested_end})
        read, size, elapsed = client.call_kb(arguments)
        response_bytes += size
        latency_ms += elapsed
        first = False
        if not isinstance(read, dict) or read.get("status") != "ok":
            issue = "Read page status was " + str(read.get("status") if isinstance(read, dict) else "missing")
            failure_check = "evidence_read"
            break
        page = {
            "line_range": read.get("line_range"),
            "evidence_ref_matches": read.get("evidence_ref") == ref,
            "path_matches": read.get("path") == expected_path,
            "content_sha256_matches": read.get("content_sha256") == expected_digest,
            "complete": False,
        }
        page_manifest.append(page)
        if not page["evidence_ref_matches"] or not page["path_matches"] or not page["content_sha256_matches"]:
            issue = "Read page identity changed for the Evidence Reference"
            failure_check = "evidence_read_identity"
            failure_status = "identity_mismatch"
            break
        actual = _source_line_bounds(read.get("line_range"))
        text_value = read.get("text")
        if actual is None or not isinstance(text_value, str) or not text_value.strip():
            issue = "Read page omitted source lines or text"
            failure_check = "evidence_payload"
            break
        actual_start, actual_end = actual
        page_line_count = text_value.count("\n") + 1
        if (actual_start != next_start or actual_end < actual_start
                or actual_end > requested_end or actual_end > expected_end
                or page_line_count != actual_end - actual_start + 1):
            issue = "Read page line range was invalid or discontinuous"
            failure_check = "evidence_payload"
            break
        page["line_count"] = page_line_count
        page_results.append(read)
        hint = read.get("next_start_line")
        if hint is not None:
            if (type(hint) is not int or hint != actual_end + 1
                    or actual_end >= expected_end or read.get("truncated") is not True):
                issue = "Read page next_start_line did not advance contiguously"
                failure_check = "evidence_pagination"
                break
            next_start = hint
        elif actual_end < requested_end:
            issue = "Truncated Read page omitted next_start_line"
            failure_check = "evidence_pagination"
            break
        elif actual_end < expected_end:
            # This page exactly fulfilled our own 120-line window; continue at
            # its end even though the bounded request itself was not truncated.
            next_start = actual_end + 1
        else:
            if read.get("truncated") is True:
                issue = "Final Read page was marked truncated"
                failure_check = "evidence_pagination"
                break
            page["complete"] = True
            break
        page["complete"] = True
    else:
        issue = "Read pagination exceeded its bounded page count"
        failure_check = "evidence_pagination"

    fully_read = (issue is None and bool(page_results)
                  and _source_line_bounds(page_results[-1].get("line_range"))[1] == expected_end)
    if fully_read:
        page_results[-1]["truncated"] = False
        combined = dict(page_results[0])
        combined["line_range"] = {"start": expected_start, "end": expected_end,
                                  "unit": "source_line"}
        combined["text"] = "\n".join(page["text"] for page in page_results)
        combined["truncated"] = False
        combined["next_start_line"] = None
        payload_issue = _read_payload_issue(evidence, combined)
        if payload_issue:
            issue = payload_issue
            failure_check = "evidence_payload"
            fully_read = False
        else:
            for page in page_manifest:
                page["complete"] = True
    else:
        combined = dict(page_results[0]) if page_results else None
        if combined is not None:
            combined["line_range"] = {
                "start": expected_start,
                "end": _source_line_bounds(page_results[-1].get("line_range"))[1],
                "unit": "source_line",
            }
            combined["text"] = "\n".join(page["text"] for page in page_results)
            combined["truncated"] = True
            combined["next_start_line"] = next_start
    return {"status": "ok" if fully_read else failure_status,
            "result": combined, "pages": page_manifest,
            "page_count": len(page_manifest), "response_bytes": response_bytes,
            "latency_ms": latency_ms, "fully_read": fully_read, "issue": issue,
            "failure_check": failure_check}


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


def _expected_corpus_pin(samples: list[dict], version: str) -> tuple[str, str, str | None]:
    """Resolve the tested corpus only through the reviewed local pin registry.

    The frozen C2 slice always remains bound to B2. A candidate run changes
    only the reviewed source/index pin being tested; it never rewrites the
    historical slice or accepts a caller-supplied digest.
    """
    if not samples:
        raise ValueError("ECS Sparse acceptance requires at least one Calibration sample")
    b2_sha = samples[0].get("b2_corpus_sha256")
    if (not isinstance(b2_sha, str) or b2_sha != FROZEN_B2_CORPUS_SHA256
            or any(sample.get("b2_corpus_sha256") != b2_sha for sample in samples)):
        raise ValueError("Calibration rows do not share the frozen B2 corpus snapshot")
    if version == "b2-v1":
        if knowledge_corpus is not None:
            b2_pin = knowledge_corpus.select(knowledge_corpus.LEGACY_VERSION)
            if b2_pin.sha256 != FROZEN_B2_CORPUS_SHA256:
                raise ValueError("local B2 registry pin differs from the frozen C2 slice")
        return version, FROZEN_B2_CORPUS_SHA256, None
    if knowledge_corpus is None:
        raise ValueError("candidate C2 requires the reviewed local knowledge_corpus pin registry")
    b2_pin = knowledge_corpus.select(knowledge_corpus.LEGACY_VERSION)
    if b2_pin.sha256 != FROZEN_B2_CORPUS_SHA256:
        raise ValueError("local B2 registry pin differs from the frozen C2 slice")
    pin = knowledge_corpus.select(version)
    registry_revision = knowledge_corpus.clean_revision(ROOT)
    return pin.version, pin.sha256, registry_revision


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
        expected_mode: str | None = EXPECTED_MODE,
        corpus_version: str = "b2-v1") -> dict:
    expected_mode = expected_mode or EXPECTED_MODE
    if expected_mode != EXPECTED_MODE:
        raise ValueError("ECS Sparse acceptance requires expected_mode=sparse")
    expected_corpus_version, expected_corpus_sha256, pin_registry_revision = _expected_corpus_pin(
        samples, corpus_version)
    expected_b2_corpus_sha256 = samples[0]["b2_corpus_sha256"]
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
            failures.append({"sample_id": sid, "check": "reviewed_corpus_binding",
                             "reason": "remote source corpus does not match the reviewed {} pin".format(
                                 expected_corpus_version)})
        if identity["source_worktree_dirty"] is not False:
            failures.append({"sample_id": sid, "check": "source_worktree",
                             "reason": "remote source worktree cleanliness was not confirmed"})
        if not _valid_source_revision(identity["source_revision"]):
            failures.append({"sample_id": sid, "check": "source_revision",
                             "reason": "remote source revision is not a full Git object ID"})
        if (pin_registry_revision is not None
                and identity["source_revision"] != pin_registry_revision):
            failures.append({"sample_id": sid, "check": "pin_registry_revision",
                             "reason": "selected corpus pin was not read from the tested source revision"})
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
                          if any(_search_overlaps_expected_reference(item, target)
                                 for target in expected_refs)]
        preferred_items = matching_items + [item for item in evidence_items
                                             if item not in matching_items]
        read_candidates = []
        seen_refs = set()
        for item in matching_items:
            item_ref = item.get("evidence_ref")
            if isinstance(item_ref, str) and item_ref not in seen_refs:
                read_candidates.append(item)
                seen_refs.add(item_ref)
        # Preserve the historical single-best-hit integrity probe when no
        # adjudicated path/range candidate exists. Never synthesize a merged
        # Evidence Reference or a non-contiguous Search range.
        if not read_candidates:
            fallback = next((item for item in preferred_items if item.get("evidence_ref")),
                            preferred_items[0] if preferred_items else {})
            if fallback:
                read_candidates = [fallback]
        evidence = read_candidates[0] if read_candidates else (
            preferred_items[0] if preferred_items else {})
        ref = evidence.get("evidence_ref")
        read_status, n_read, t_read = "not_attempted", 0, None
        read_attempted = False
        read_truncated = None
        read_result = None
        read_results = []
        read_references = []
        read_pages = []
        read_page_count = 0
        read_matches_expected_reference = None
        read_union_matches_expected_reference = None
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
        if not read_candidates and expected_refs:
            failures.append({"sample_id": sid, "check": "evidence_ref",
                             "reason": "compact Search returned no readable evidence reference for an expected evidence sample"})
        elif read_candidates:
            read_attempted = True
            candidate_statuses = []
            try:
                for candidate in read_candidates:
                    candidate_ref = candidate.get("evidence_ref")
                    candidate_path = candidate.get("path")
                    candidate_digest = candidate.get("content_sha256")
                    if (not isinstance(candidate_path, str) or not candidate_path.strip()
                            or not _valid_sha256(candidate_digest)):
                        summary = {"status": "invalid_search_evidence", "result": None,
                                   "pages": [], "page_count": 0, "response_bytes": 0,
                                   "latency_ms": 0.0, "fully_read": False,
                                   "issue": "Search evidence lacks a path or valid content SHA-256",
                                   "failure_check": "evidence_identity"}
                    else:
                        payload_issue = _search_payload_issue(candidate)
                        if payload_issue:
                            summary = {"status": "invalid_search_evidence", "result": None,
                                       "pages": [], "page_count": 0, "response_bytes": 0,
                                       "latency_ms": 0.0, "fully_read": False,
                                       "issue": payload_issue, "failure_check": "evidence_payload"}
                        else:
                            summary = _read_full_reference(client, candidate)
                    candidate_statuses.append(summary["status"])
                    result = summary.get("result")
                    if isinstance(result, dict):
                        read_results.append(result)
                    detail = {
                        "path": candidate_path,
                        "search_line_range": candidate.get("line_range"),
                        "read_line_range": (result.get("line_range") if isinstance(result, dict) else None),
                        "content_sha256_matches": (isinstance(result, dict)
                                                    and result.get("content_sha256") == candidate_digest),
                        "fully_read": summary.get("fully_read") is True,
                        "status": summary["status"],
                        "page_count": summary.get("page_count", 0),
                        "pages": summary.get("pages", []),
                    }
                    read_references.append(detail)
                    read_pages.extend(summary.get("pages", []))
                    read_page_count += summary.get("page_count", 0)
                    n_read += summary.get("response_bytes", 0)
                    t_read = (t_read or 0.0) + summary.get("latency_ms", 0.0)
                    if summary.get("status") != "ok":
                        failures.append({
                            "sample_id": sid,
                            "check": summary.get("failure_check") or "evidence_read",
                            "reason": summary.get("issue") or
                                     "Search → Read evidence was incomplete",
                        })
                read_status = ("ok" if candidate_statuses and all(
                    value == "ok" for value in candidate_statuses) else
                    next((value for value in candidate_statuses if value != "ok"), "error"))
                read_truncated = any(not item["fully_read"] for item in read_references)
                read_result = next((result for result in read_results
                                    if isinstance(result, dict)), None)
                if read_result is not None:
                    read_path = read_result.get("path")
                    line_range = read_result.get("line_range")
                    digest = read_result.get("content_sha256")
                read_bytes += n_read
                if t_read is not None:
                    read_ms.append(t_read)
            except RemoteMCPError as exc:
                read_status = "error"
                read_truncated = True
                failures.append({"sample_id": sid, "check": "evidence_read", "reason": str(exc)})

        complete_read_results = [item for item in read_results
                                 if any(detail.get("fully_read") and detail.get("path") == item.get("path")
                                        and detail.get("read_line_range") == item.get("line_range")
                                        for detail in read_references)]
        if expected_refs and complete_read_results:
            read_matches_expected_reference = any(
                _read_matches_expected_reference(result, target)
                for result in complete_read_results for target in expected_refs)
            read_union_matches_expected_reference = any(
                _read_union_matches_expected_reference(complete_read_results, target)
                for target in expected_refs)

        coverage_status = "not_required" if not expected_refs else "unmatched_search_evidence"
        matched_role = None
        if expected_refs:
            if not evidence_items:
                coverage_status = "no_search_hit"
            elif not matching_items:
                coverage_status = "path_or_range_mismatch"
            elif not read_candidates or not any(item in matching_items for item in read_candidates):
                coverage_status = "matching_hit_without_evidence_ref"
            elif read_status != "ok":
                coverage_status = "read_integrity_failed"
            else:
                matched_reference = next(
                    (target for target in expected_refs
                     if _read_union_matches_expected_reference(complete_read_results, target)), None)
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
            "read_union_matches_expected_reference": read_union_matches_expected_reference,
            "expected_no_evidence": no_evidence_status,
            "read_attempted": read_attempted,
            "read_page_count": read_page_count,
            "read_pages": read_pages,
            "read_reference_count": len(read_references),
            "fully_read_reference_count": sum(item["fully_read"] for item in read_references),
            "read_references": read_references,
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
    read_reference_count = sum(row.get("read_reference_count", 0) for row in read_attempts)
    fully_read_reference_count = sum(
        row.get("fully_read_reference_count", 0) for row in read_attempts)
    valid_reads = [item for row in read_attempts for item in row.get("read_references", [])
                   if item.get("status") == "ok"]
    failed_reads = [item for row in read_attempts for item in row.get("read_references", [])
                    if item.get("status") != "ok"]
    complete_reads = [item for row in read_attempts for item in row.get("read_references", [])
                      if item.get("fully_read")]
    truncated_reads = [item for row in read_attempts for item in row.get("read_references", [])
                       if item.get("status") == "ok" and not item.get("fully_read")]
    page_request_count = sum(row.get("read_page_count", 0) for row in read_attempts)
    complete_page_count = sum(
        bool(page.get("complete")) for row in read_attempts for page in row.get("read_pages", []))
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
        "expected_corpus_version": expected_corpus_version,
        "expected_corpus_sha256": expected_corpus_sha256,
        "reviewed_pin_registry_revision": pin_registry_revision,
        "expected_b2_corpus_sha256": expected_b2_corpus_sha256,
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
            "readable_evidence_count": len(valid_reads),
            "readable_sample_count": sum(row["read_status"] == "ok" for row in rows),
            "fully_read_evidence_count": len(complete_reads),
            "full_read_rate": (len(complete_reads) / read_reference_count
                               if read_reference_count else None),
            "read_sample_full_read_rate": (sum(row["read_completeness"] == "complete"
                                                for row in read_attempts) / len(read_attempts)
                                           if read_attempts else None),
            "read_reference_count": read_reference_count,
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
            "attempted_count": read_reference_count,
            "valid_count": len(valid_reads),
            "complete_count": len(complete_reads),
            "full_read_rate": (len(complete_reads) / read_reference_count
                               if read_reference_count else None),
            "sample_full_read_rate": (sum(row["read_completeness"] == "complete"
                                           for row in read_attempts) / len(read_attempts)
                                      if read_attempts else None),
            "page_request_count": page_request_count,
            "complete_page_count": complete_page_count,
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
    parser.add_argument("--corpus-version", default="b2-v1",
                        help="reviewed version from tools/knowledge_corpus.py; the C2 labels stay B2-bound")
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
                     samples, raw, args.expected_mode, args.corpus_version)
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
