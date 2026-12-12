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
import subprocess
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
    import kb as knowledge_kb
except ModuleNotFoundError:  # main can precede the reviewed version registry PR
    knowledge_corpus = None
    knowledge_kb = None

DEFAULT_SLICE = ROOT / "tests/kbruntime/final_answer_quality_slice_v1.jsonl"
SLICE_MANIFEST = ROOT / "tests/kbruntime/final_answer_quality_slice_v1_manifest.json"
B2_MANIFEST = ROOT / "tests/kbruntime/knowledge_quality_b2_manifest.json"
FROZEN_SLICE_SHA256 = "4c3557cef88d1c97999fa4f3a77db674d019e4827bf682a0786ad4ecb90e3d1e"
FROZEN_B2_CORPUS_SHA256 = "6319a0a6bb8a73068c811074a972de7d37cb3182b7b4fa70a1b715b5aeb41e99"
FROZEN_B2_SOURCE_REVISION = "50fafb40beecf8caff48fe90d84fb8b8b57dd058"
FROZEN_SAMPLE_COUNT = 15
FROZEN_SAMPLE_IDS_SHA256 = "ffeac694fae1a89b2499e9aa31e86dda53d3d249018d4b0d4c68c1439fa07c72"
EXPECTED_MODE = "sparse"
CANDIDATE_EVIDENCE_SCHEMA = "issue55-c2-candidate-evidence-manifest/v2"
CANDIDATE_EVIDENCE_PATH = ROOT / "tests/kbruntime/final_answer_quality_slice_canonical_en_v6_evidence_v2_1.json"


class RemoteMCPError(RuntimeError):
    """Sanitized remote MCP failure."""

    def __init__(self, message: str, *, response_bytes: int = 0,
                 latency_ms: float = 0.0, response_received: bool = False,
                 budget_rejected: bool = False):
        super().__init__(message)
        self.response_bytes = max(0, int(response_bytes))
        self.latency_ms = max(0.0, float(latency_ms))
        self.response_received = bool(response_received)
        self.budget_rejected = bool(budget_rejected)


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
            raise RemoteMCPError("SSE event contained invalid JSON", response_bytes=size,
                                 response_received=True) from None
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            raise RemoteMCPError("SSE event was not a JSON-RPC message", response_bytes=size,
                                 response_received=True)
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
            raise RemoteMCPError("SSE response was not UTF-8", response_bytes=size,
                                 response_received=True) from None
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
    raise RemoteMCPError("SSE response omitted the matching JSON-RPC response",
                         response_bytes=size, response_received=True)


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
    if not isinstance(text, str):
        return "Read text was missing"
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


def _top3_evidence_metadata(result: dict) -> list[dict]:
    """Keep ranked Search identity metadata without retaining evidence text or refs."""
    hits = result.get("hits")
    if not isinstance(hits, list):
        return []
    output = []
    for rank, hit in enumerate((item for item in hits if isinstance(item, dict)), 1):
        if rank > 3:
            break
        identity = {
            "path": hit.get("path"),
            "selector": hit.get("selector"),
            "line_range": hit.get("line_range"),
            "content_sha256": hit.get("content_sha256"),
        }
        output.append({
            "rank": rank,
            **identity,
            "evidence_identity_sha256": _sha256(json.dumps(
                identity, ensure_ascii=False, sort_keys=True,
                separators=(",", ":")).encode("utf-8")),
        })
    return output


class ToolCallBudget:
    """Count every attempted mlog_kb action and stop at the run's hard ceiling."""

    def __init__(self, limit: int):
        if type(limit) is not int or limit < 1:
            raise ValueError("max_tool_calls must be a positive integer")
        self.limit = limit
        self.attempts: list[dict] = []
        self.rejections: list[dict] = []
        self.budget_rejected_count = 0
        self.transport_failed_count = 0
        self.tool_status_failed_count = 0

    def call(self, client, arguments: dict, sample_id: str):
        if len(self.attempts) >= self.limit:
            self.budget_rejected_count += 1
            self.rejections.append({"sample_id": sample_id,
                                    "action": arguments.get("action", "search"),
                                    "reason": "configured mlog_kb request budget exhausted"})
            raise RemoteMCPError("configured mlog_kb request budget exhausted",
                                 budget_rejected=True)
        attempt = {"attempt": len(self.attempts) + 1,
                   "sample_id": sample_id,
                   "action": arguments.get("action", "search"),
                   "outcome": "pending"}
        self.attempts.append(attempt)
        try:
            result = client.call_kb(arguments)
        except Exception as exc:
            attempt["outcome"] = "transport_or_protocol_failure"
            attempt["response_bytes"] = getattr(exc, "response_bytes", 0)
            attempt["latency_ms"] = round(getattr(exc, "latency_ms", 0.0), 2)
            attempt["response_received"] = bool(getattr(exc, "response_received", False))
            self.transport_failed_count += 1
            raise
        payload = result[0] if isinstance(result, tuple) and result else None
        attempt["response_bytes"] = result[1] if isinstance(result, tuple) and len(result) > 1 else 0
        attempt["latency_ms"] = round(result[2], 2) if isinstance(result, tuple) and len(result) > 2 else 0.0
        attempt["response_received"] = True
        status = payload.get("status") if isinstance(payload, dict) else None
        if status in {"error", "failed", "invalid", "unavailable"}:
            attempt["outcome"] = "tool_status_failure"
            self.tool_status_failed_count += 1
        else:
            attempt["outcome"] = "response_received"
        if isinstance(status, str):
            attempt["response_status"] = status
        return result

    def report(self) -> dict:
        return {
            "limit": self.limit,
            "attempted_count": len(self.attempts),
            "response_received_count": sum(
                item["outcome"] == "response_received" for item in self.attempts),
            "transport_or_protocol_failure_count": self.transport_failed_count,
            "tool_status_failure_count": self.tool_status_failed_count,
            "budget_rejected_count": self.budget_rejected_count,
            "failed_response_bytes": sum(item.get("response_bytes", 0) for item in self.attempts
                                          if item["outcome"] == "transport_or_protocol_failure"),
            "failed_response_latency_ms": round(sum(item.get("latency_ms", 0.0)
                                                    for item in self.attempts
                                                    if item["outcome"] == "transport_or_protocol_failure"), 2),
            "attempts": self.attempts,
            "rejections": self.rejections,
        }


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


def _matching_candidate_source_digest(evidence: dict, references: list[dict]) -> str | None:
    for reference in references:
        if _search_overlaps_expected_reference(evidence, reference):
            digest = reference.get("source_file_sha256")
            if isinstance(digest, str):
                return digest
    return None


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


def _read_result_matches_search_identity(read: dict, evidence: dict) -> bool:
    """Bind a completed Read result to the exact Search Evidence Reference identity."""
    return all(read.get(key) == evidence.get(key)
               for key in ("evidence_ref", "path", "selector", "content_sha256"))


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
        if bounds is not None and isinstance(read.get("text"), str):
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


def _source_text_matches_adjudicated_file(path: str, line_range: tuple[int, int],
                                           text: str, expected_file_sha256: str) -> bool:
    """Compare candidate Read text with exact local source lines and file digest."""
    try:
        source = (ROOT / Path(path)).read_bytes()
        if _sha256(source) != expected_file_sha256:
            return False
        lines = source.decode("utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return False
    start, end = line_range
    if start < 1 or end < start or end > len(lines):
        return False
    return "\n".join(lines[start - 1:end]) == text


def _read_full_reference(client, evidence: dict, *, call_budget: ToolCallBudget | None = None,
                         sample_id: str = "unknown",
                         expected_source_file_sha256: str | None = None) -> dict:
    """Read and validate every page for one Search-issued Evidence Reference."""
    ref = evidence.get("evidence_ref")
    expected_path = evidence.get("path")
    expected_digest = evidence.get("content_sha256")
    selector = evidence.get("selector")
    if (not isinstance(ref, str) or not isinstance(expected_path, str)
            or not _valid_sha256(expected_digest)):
        return {"status": "invalid_search_evidence", "result": None, "pages": [],
                "page_count": 0, "response_bytes": 0, "latency_ms": 0.0,
                "attempted_page_request_count": 0, "response_page_count": 0,
                "validated_page_count": 0, "fully_read": False,
                "issue": "Search evidence lacks a valid identity"}
    if (expected_source_file_sha256 is not None
            and (not _valid_sha256(expected_source_file_sha256)
                 or expected_digest != expected_source_file_sha256)):
        return {"status": "identity_mismatch", "result": None, "pages": [],
                "page_count": 0, "response_bytes": 0, "latency_ms": 0.0,
                "attempted_page_request_count": 0, "response_page_count": 0,
                "validated_page_count": 0, "fully_read": False,
                "issue": "Search file digest differs from adjudicated source file"}

    base_args = {"action": "read", "evidence_ref": ref}
    call = (lambda arguments: call_budget.call(client, arguments, sample_id)
            if call_budget is not None else client.call_kb(arguments))
    attempted_page_request_count = 0
    response_page_count = 0
    validated_page_count = 0
    response_bytes = 0
    latency_ms = 0.0

    def request_page(arguments):
        nonlocal attempted_page_request_count, response_page_count
        nonlocal response_bytes, latency_ms
        attempted_page_request_count += 1
        try:
            read, size, elapsed = call(arguments)
        except RemoteMCPError as exc:
            response_bytes += exc.response_bytes
            latency_ms += exc.latency_ms
            if exc.response_received:
                response_page_count += 1
            return None, exc
        except Exception as exc:
            return None, RemoteMCPError(
                "Read page call failed ({})".format(type(exc).__name__))
        response_bytes += size
        latency_ms += elapsed
        response_page_count += 1
        return (read, size, elapsed), None

    if selector is not None:
        response, call_error = request_page(base_args)
        if call_error:
            status = "budget_rejected" if call_error.budget_rejected else "transport_error"
            page = {"complete": False, "validated": False,
                    "response_received": call_error.response_received}
            return {"status": status, "result": None, "pages": [page], "page_count": response_page_count,
                    "response_bytes": response_bytes, "latency_ms": latency_ms,
                    "attempted_page_request_count": attempted_page_request_count,
                    "response_page_count": response_page_count,
                    "validated_page_count": validated_page_count, "fully_read": False,
                    "issue": str(call_error), "failure_check": "evidence_read"}
        read, _size, _elapsed = response
        page = {
            "line_range": read.get("line_range"),
            "evidence_ref_matches": read.get("evidence_ref") == ref,
            "path_matches": read.get("path") == expected_path,
            "content_sha256_matches": read.get("content_sha256") == expected_digest,
            "selector_matches": read.get("selector") == selector,
            "source_file_digest_matches": (expected_source_file_sha256 is None
                                            or read.get("content_sha256") == expected_source_file_sha256),
            "complete": False,
            "validated": False,
        }
        issue = None
        failure_check = None
        if read.get("status") != "ok":
            issue = "Read status was " + str(read.get("status") or "missing")
            failure_check = "evidence_read"
        elif (not page["evidence_ref_matches"] or not page["path_matches"]
              or not page["content_sha256_matches"] or not page["selector_matches"]
              or not page["source_file_digest_matches"]):
            issue = "Read identity changed for the Evidence Reference"
            failure_check = "evidence_read_identity"
        else:
            issue = _read_payload_issue(evidence, read)
            failure_check = "evidence_payload" if issue else None
        page["complete"] = issue is None
        page["validated"] = issue is None
        validated_page_count = int(issue is None)
        status = ("ok" if issue is None else
                  "identity_mismatch" if failure_check == "evidence_read_identity" else
                  "invalid_payload")
        return {"status": status, "result": read, "pages": [page], "page_count": response_page_count,
                "response_bytes": response_bytes, "latency_ms": latency_ms,
                "attempted_page_request_count": attempted_page_request_count,
                "response_page_count": response_page_count,
                "validated_page_count": validated_page_count,
                "fully_read": issue is None, "issue": issue,
                "failure_check": failure_check}

    expected = _source_line_bounds(evidence.get("line_range"))
    if expected is None:
        return {"status": "invalid_search_evidence", "result": None, "pages": [],
                "page_count": 0, "response_bytes": 0, "latency_ms": 0.0,
                "attempted_page_request_count": 0, "response_page_count": 0,
                "validated_page_count": 0,
                "fully_read": False, "issue": "Search evidence has no valid source line range"}
    expected_start, expected_end = expected
    next_start = expected_start
    page_results = []
    page_manifest = []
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
        response, call_error = request_page(arguments)
        first = False
        if call_error:
            issue = str(call_error)
            failure_check = "evidence_read"
            failure_status = "budget_rejected" if call_error.budget_rejected else "transport_error"
            page_manifest.append({"complete": False, "validated": False,
                                 "response_received": call_error.response_received})
            break
        read, _size, _elapsed = response
        if not isinstance(read, dict) or read.get("status") != "ok":
            issue = "Read page status was " + str(read.get("status") if isinstance(read, dict) else "missing")
            failure_check = "evidence_read"
            page_manifest.append({"complete": False, "validated": False,
                                 "response_received": True})
            break
        page = {
            "line_range": read.get("line_range"),
            "evidence_ref_matches": read.get("evidence_ref") == ref,
            "path_matches": read.get("path") == expected_path,
            "content_sha256_matches": read.get("content_sha256") == expected_digest,
            "selector_matches": read.get("selector") == selector,
            "source_file_digest_matches": (expected_source_file_sha256 is None
                                            or read.get("content_sha256") == expected_source_file_sha256),
            "complete": False,
            "validated": False,
        }
        page_manifest.append(page)
        if (not page["evidence_ref_matches"] or not page["path_matches"]
                or not page["content_sha256_matches"] or not page["selector_matches"]
                or not page["source_file_digest_matches"]):
            issue = "Read page identity changed for the Evidence Reference"
            failure_check = "evidence_read_identity"
            failure_status = "identity_mismatch"
            break
        actual = _source_line_bounds(read.get("line_range"))
        text_value = read.get("text")
        if actual is None or not isinstance(text_value, str):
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
        if (expected_source_file_sha256 is not None
                and not _source_text_matches_adjudicated_file(
                    expected_path, actual, text_value, expected_source_file_sha256)):
            issue = "Read page text differs from the adjudicated source lines"
            failure_check = "evidence_read_identity"
            failure_status = "identity_mismatch"
            break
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
            page["validated"] = True
            validated_page_count += 1
            break
        page["complete"] = True
        page["validated"] = True
        validated_page_count += 1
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
            "page_count": response_page_count, "response_bytes": response_bytes,
            "latency_ms": latency_ms,
            "attempted_page_request_count": attempted_page_request_count,
            "response_page_count": response_page_count,
            "validated_page_count": validated_page_count,
            "fully_read": fully_read, "issue": issue,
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
    candidate_adjudication = sample.get("_candidate_adjudication")
    if candidate_adjudication is not None:
        # Candidate rows have their own source-first evidence disposition.
        # In particular, "unavailable" means the B2 target was not carried
        # forward as evidence; it does not assert that v6 must return no hit.
        return candidate_adjudication == "no_evidence"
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
            try:
                error_body = exc.read()
            except Exception:
                error_body = b""
            elapsed = (time.monotonic() - started) * 1000
            raise RemoteMCPError("HTTP status {}".format(exc.code),
                                 response_bytes=len(error_body), latency_ms=elapsed,
                                 response_received=True) from None
        except URLError as exc:
            reason = getattr(exc, "reason", None)
            elapsed = (time.monotonic() - started) * 1000
            raise RemoteMCPError("HTTP transport failed ({})".format(
                type(reason).__name__ if reason is not None else "connection error"),
                latency_ms=elapsed) from None
        except RemoteMCPError as exc:
            elapsed = (time.monotonic() - started) * 1000
            raise RemoteMCPError(str(exc), response_bytes=exc.response_bytes,
                                 latency_ms=elapsed,
                                 response_received=exc.response_received) from None
        elapsed = (time.monotonic() - started) * 1000
        if raw is None:
            return reply, response_size, elapsed
        if not raw:
            return {}, 0, elapsed
        if content_type != "application/json":
            raise RemoteMCPError("HTTP response Content-Type was unsupported",
                                 response_bytes=response_size, latency_ms=elapsed,
                                 response_received=True)
        try:
            reply = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise RemoteMCPError("HTTP response was not JSON", response_bytes=response_size,
                                 latency_ms=elapsed, response_received=True) from None
        if not isinstance(reply, dict):
            raise RemoteMCPError("HTTP response was not a JSON-RPC object",
                                 response_bytes=response_size, latency_ms=elapsed,
                                 response_received=True)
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
            raise RemoteMCPError("JSON-RPC response id mismatch", response_bytes=size,
                                 latency_ms=elapsed, response_received=True)
        try:
            result = decode_tool_result(reply)
        except RemoteMCPError as exc:
            raise RemoteMCPError(str(exc), response_bytes=size, latency_ms=elapsed,
                                 response_received=True) from None
        return result, size, elapsed


class _NoRedirectHandler(HTTPRedirectHandler):
    """Never forward bearer-authenticated MCP requests through a redirect."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sample_ids_sha256(sample_ids: list[str]) -> str:
    return _sha256(("\n".join(sample_ids) + "\n").encode("utf-8"))


def _range_bytes(raw: bytes, start: int, end: int) -> bytes:
    lines = raw.splitlines(keepends=True)
    if type(start) is not int or type(end) is not int or start < 1 or end < start or end > len(lines):
        raise ValueError("evidence manifest contains an invalid source line range")
    return b"".join(lines[start - 1:end])


def _stable_document_id(text: str) -> str | None:
    match = re.search(r"(?m)^id:\s*['\"]?([A-Za-z0-9._-]+)['\"]?\s*$", text)
    return match.group(1) if match else None


def _validate_candidate_reference(reference: dict, *, context_only: bool = False,
                                  candidate_source_revision: str) -> dict:
    """Verify candidate evidence identity and byte selectors against the v6 source tree."""
    if not isinstance(reference, dict):
        raise ValueError("candidate evidence reference must be an object")
    path_value = reference.get("path")
    if not isinstance(path_value, str) or not path_value.startswith("knowledge/"):
        raise ValueError("candidate evidence path must identify a pinned Knowledge source")
    source_path = ROOT / Path(path_value)
    if not source_path.is_file() or source_path.resolve() != source_path.absolute():
        raise ValueError("candidate evidence source is missing or aliases another file")
    source = source_path.read_bytes()
    source_sha = _sha256(source)
    if reference.get("source_file_sha256") != source_sha:
        raise ValueError("candidate evidence source file digest does not match v6")
    try:
        reviewed_source = subprocess.check_output([
            "git", "-C", str(ROOT), "show",
            f"{candidate_source_revision}:{path_value}"])
    except (OSError, subprocess.CalledProcessError):
        raise ValueError("candidate evidence source revision does not contain the cited file") from None
    if _sha256(reviewed_source) != source_sha:
        raise ValueError("candidate evidence source revision differs from the current v6 source bytes")
    try:
        source_text = source.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("candidate evidence source is not UTF-8") from None
    if reference.get("document_id") != _stable_document_id(source_text):
        raise ValueError("candidate evidence stable document ID does not match its source")
    selector = reference.get("selector")
    line_range = reference.get("line_range")
    if (selector is None) == (line_range is None):
        raise ValueError("candidate evidence must use exactly one line range or record selector")
    if selector is not None:
        if (not isinstance(selector, str)
                or re.fullmatch(r"(?:id|name)=([A-Za-z0-9_.-]{1,128})", selector) is None):
            raise ValueError("candidate evidence record selector is invalid")
        field, value = selector.split("=", 1)
        selected = []
        if source_path.suffix.lower() == ".jsonl":
            for raw_line in source.splitlines(keepends=True):
                try:
                    record = json.loads(raw_line.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    continue
                if isinstance(record, dict) and str(record.get(field)) == value:
                    selected.append(raw_line)
        else:
            try:
                parsed = json.loads(source_text)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                records = parsed.get("records", parsed.get("items", parsed.get("entries", parsed)))
                record = records.get(value) if isinstance(records, dict) else next(
                    (item for item in records if isinstance(item, dict)
                     and str(item.get(field)) == value), None) if isinstance(records, list) else None
                if isinstance(record, dict) and str(record.get(field, value)) == value:
                    selected.append(json.dumps(record, ensure_ascii=False,
                                               sort_keys=True, separators=(",", ":")).encode("utf-8"))
        if len(selected) != 1 or reference.get("content_sha256") != _sha256(selected[0]):
            raise ValueError("candidate evidence record selector or content digest is unresolved")
    else:
        if (not isinstance(line_range, dict) or line_range.get("unit") != "source_line"
                or type(line_range.get("start")) is not int
                or type(line_range.get("end")) is not int):
            raise ValueError("candidate evidence line range is invalid")
        ranged = _range_bytes(source, line_range["start"], line_range["end"])
        if reference.get("content_sha256") != _sha256(ranged):
            raise ValueError("candidate evidence range digest does not match v6 source")
    if reference.get("source_range_verified_for_candidate_manifest") is not True:
        raise ValueError("candidate evidence source range was not verified for this manifest")
    if context_only and reference.get("evidence_role") != "related_active_kb_context_not_sufficient":
        raise ValueError("candidate context reference must be explicitly non-supporting")
    return reference


def load_candidate_evidence_manifest(path: Path, samples: list[dict],
                                     slice_bytes: bytes) -> tuple[list[dict], dict, bytes]:
    """Load and source-validate the v2.1 historical correction contract."""
    raw = path.read_bytes()
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ValueError("candidate evidence manifest is not valid UTF-8 JSON") from None
    if not isinstance(manifest, dict) or manifest.get("schema") != CANDIDATE_EVIDENCE_SCHEMA:
        raise ValueError("candidate evidence manifest has an unknown schema")
    if manifest.get("manifest_version") != "canonical-en-v6-c2-evidence-v2.1.0":
        raise ValueError("candidate evidence manifest version is not the reviewed v2.1 v6 contract")
    if manifest.get("evaluation_role") != "calibration" or manifest.get("validation_used") is not False:
        raise ValueError("candidate evidence contract must remain Calibration-only")
    if manifest.get("adjudication_method") != "source_based_correction_preserving_prior_v1_results":
        raise ValueError("candidate evidence contract must disclose source-based correction after prior results")
    if manifest.get("prior_v1_retrieval_results_available_before_source_correction") is not True:
        raise ValueError("candidate evidence contract must disclose prior v1 retrieval results")
    if manifest.get("candidate_rank_blinding_claimed") is not False:
        raise ValueError("candidate evidence contract cannot claim a blind ranking experiment")
    expected_prior_artifacts = {
        "v1": {
            "manifest_path": "tests/kbruntime/final_answer_quality_slice_canonical_en_v6_evidence.json",
            "manifest_sha256": "57c4f942e68ac30d47a73a8618af1af580c76697600b1c80deba3a770075d07b",
            "report_path": "docs/issue-55-c2-canonical-en-v6-report-v1.json",
            "report_sha256": "9351160042c3ffdb313a6713c43406bca79e015ed0f0cba1852c667c585b2f02",
        },
        "v2": {
            "manifest_path": "tests/kbruntime/final_answer_quality_slice_canonical_en_v6_evidence_v2.json",
            "manifest_sha256": "ff28946594bc699e70f3a0d0fb531b4146207602b42f27a7a61269354c5adbf3",
            "report_path": "docs/issue-55-c2-canonical-en-v6-report-v2.json",
            "report_sha256": "cd2049a8c2446d92378c212ef5af469e7af2b5cc6137096c2fa9d7014a553515",
        },
    }
    if manifest.get("preserved_prior_artifacts") != expected_prior_artifacts:
        raise ValueError("candidate evidence contract changed preserved v1/v2 artifact identities")
    for prior in expected_prior_artifacts.values():
        for path_key, digest_key in (("manifest_path", "manifest_sha256"),
                                     ("report_path", "report_sha256")):
            prior_path = ROOT / prior[path_key]
            if (not prior_path.is_file()
                    or _sha256(prior_path.read_bytes().replace(b"\r\n", b"\n")) != prior[digest_key]):
                raise ValueError("preserved prior v1/v2 evidence artifact digest does not match")
    baseline = manifest.get("baseline") or {}
    if (_sha256(slice_bytes) != baseline.get("slice_sha256")
            or baseline.get("slice_sha256") != FROZEN_SLICE_SHA256
            or baseline.get("corpus_sha256") != FROZEN_B2_CORPUS_SHA256
            or baseline.get("source_revision") != FROZEN_B2_SOURCE_REVISION
            or baseline.get("answerability_labels_unchanged") is not True):
        raise ValueError("candidate evidence contract is not bound to the frozen B2 Calibration slice")
    candidate = manifest.get("candidate") or {}
    candidate_version = candidate.get("corpus_version")
    if candidate_version != "canonical-en-v6":
        raise ValueError("candidate evidence contract does not target canonical-en-v6")
    if knowledge_corpus is None or knowledge_kb is None:
        raise ValueError("candidate evidence validation requires the reviewed local corpus registry")
    pin = knowledge_corpus.select(candidate_version)
    if (candidate.get("corpus_sha256") != pin.sha256
            or candidate.get("retrieval_input_sha256") != pin.retrieval_sha256):
        raise ValueError("candidate evidence contract uses a mismatched corpus or retrieval-input pin")
    source_revision = candidate.get("source_revision")
    if not _valid_source_revision(source_revision):
        raise ValueError("candidate evidence source revision must be a full Git object ID")
    try:
        subprocess.check_output(["git", "-C", str(ROOT), "cat-file", "-e",
                                 f"{source_revision}^{{commit}}"])
    except (OSError, subprocess.CalledProcessError):
        raise ValueError("candidate evidence source revision is not available in this repository") from None
    try:
        records = knowledge_kb.corpus_records(ROOT)
        pin.validate(records)
        pin.validate_retrieval_inputs(ROOT)
    except (OSError, ValueError, SystemExit) as exc:
        raise ValueError("current source tree does not validate as the reviewed v6 corpus") from exc

    manifest_rows = manifest.get("rows")
    ids = [sample.get("sample_id") for sample in samples]
    if (not isinstance(manifest_rows, list)
            or [row.get("sample_id") if isinstance(row, dict) else None for row in manifest_rows] != ids):
        raise ValueError("candidate evidence rows must exactly match the frozen sample order")
    enriched = []
    b2_revision = baseline.get("source_revision")
    if b2_revision != FROZEN_B2_SOURCE_REVISION or not _valid_source_revision(b2_revision):
        raise ValueError("candidate evidence manifest lacks the frozen B2 source revision")
    for sample, row in zip(samples, manifest_rows):
        if (row.get("b2_knowledge_answerability") != sample.get("knowledge_answerability")
                or row.get("b2_expected_dispositions") != sample.get("expected_dispositions")):
            raise ValueError("candidate evidence manifest changed a frozen B2 answerability label")
        originals = row.get("b2_evidence_refs")
        source_refs = _expected_evidence_references(sample)
        if not isinstance(originals, list) or len(originals) != len(source_refs):
            raise ValueError("candidate evidence manifest changed frozen B2 evidence references")
        for original, source_ref in zip(originals, source_refs):
            if (original.get("path") != source_ref.get("path")
                    or original.get("evidence_role") != source_ref.get("evidence_role")
                    or original.get("game_version") != source_ref.get("game_version")
                    or original.get("interpretation_index") != source_ref.get("interpretation_index")
                    or original.get("selector") != source_ref.get("selector")
                    or original.get("source_revision") != b2_revision):
                raise ValueError("candidate evidence manifest changed an original B2 reference")
            try:
                original_raw = subprocess.check_output(
                    ["git", "-C", str(ROOT), "show", f"{b2_revision}:{original['path']}"])
            except (OSError, subprocess.CalledProcessError, KeyError):
                raise ValueError("frozen B2 reference source cannot be verified") from None
            if original.get("file_sha256") != _sha256(original_raw):
                raise ValueError("frozen B2 source file digest does not match its historical revision")
            ranges = source_ref.get("line_ranges")
            original_ranges = original.get("source_ranges")
            if not isinstance(ranges, list) or not isinstance(original_ranges, list) or len(ranges) != len(original_ranges):
                raise ValueError("frozen B2 source ranges are incomplete")
            for expected_range, pinned_range in zip(ranges, original_ranges):
                if (pinned_range.get("start") != expected_range[0]
                        or pinned_range.get("end") != expected_range[1]
                        or pinned_range.get("content_sha256") != _sha256(
                            _range_bytes(original_raw, expected_range[0], expected_range[1]))):
                    raise ValueError("frozen B2 source range digest does not match its historical revision")

        adjudication = row.get("candidate_adjudication") or {}
        status = adjudication.get("status")
        candidate_refs = row.get("candidate_evidence_refs")
        contexts = row.get("candidate_context_refs_not_scored")
        baseline_dispositions = row.get("baseline_reference_dispositions")
        if (status not in ("mapped", "unavailable", "no_evidence")
                or not isinstance(adjudication.get("reason"), str)
                or not adjudication["reason"].strip()
                or adjudication.get("reviewer_id") != manifest.get("single_reviewer_id")):
            raise ValueError("candidate evidence row is unresolved or lacks a single-reviewer disposition")
        if not isinstance(candidate_refs, list) or not isinstance(contexts, list):
            raise ValueError("candidate evidence and context references must be explicit lists")
        if not isinstance(baseline_dispositions, list) or len(baseline_dispositions) != len(source_refs):
            raise ValueError("every frozen B2 reference requires an explicit disposition")
        if (status == "mapped") != bool(candidate_refs):
            raise ValueError("candidate evidence disposition and mapped references disagree")
        for reference in candidate_refs:
            _validate_candidate_reference(reference,
                                          candidate_source_revision=source_revision)
        for reference in contexts:
            _validate_candidate_reference(reference, context_only=True,
                                          candidate_source_revision=source_revision)
        answerability = sample.get("knowledge_answerability")
        roles = {reference.get("evidence_role") for reference in candidate_refs}
        if answerability == "answerable":
            if status != "mapped" or not candidate_refs or roles != {"direct_active_kb_support"}:
                raise ValueError("answerable B2 samples require mapped direct-support evidence")
        elif answerability == "ambiguous":
            if (status != "mapped" or not candidate_refs
                    or "challenge_interpretation" not in roles
                    or not roles <= {"direct_active_kb_support", "challenge_interpretation"}):
                raise ValueError("ambiguous B2 samples require mapped challenge_interpretation evidence")
        elif answerability == "unsupported":
            if status not in ("unavailable", "no_evidence") or candidate_refs:
                raise ValueError("unsupported B2 samples cannot have mapped answer evidence")
            if status == "no_evidence" and (source_refs or contexts):
                raise ValueError("no_evidence is reserved for rows with no baseline or context references")
            if any(reference.get("evidence_role") != "related_active_kb_context_not_sufficient"
                   for reference in contexts):
                raise ValueError("unsupported sample context references must remain context-only")
        else:
            raise ValueError("candidate evidence manifest has an unknown frozen answerability class")
        if answerability != "unsupported" and contexts:
            raise ValueError("scored samples cannot carry unsupported context references")

        disposition_by_index = {}
        for disposition in baseline_dispositions:
            if not isinstance(disposition, dict):
                raise ValueError("baseline reference disposition must be an object")
            baseline_index = disposition.get("baseline_ref_index")
            if type(baseline_index) is not int or not 0 <= baseline_index < len(source_refs):
                raise ValueError("baseline reference disposition index is invalid")
            if baseline_index in disposition_by_index:
                raise ValueError("baseline reference disposition indexes must be unique")
            if (disposition.get("status") not in ("mapped", "not_equivalent")
                    or not isinstance(disposition.get("rationale"), str)
                    or not disposition["rationale"].strip()):
                raise ValueError("baseline reference disposition is unresolved")
            candidate_indexes = disposition.get("candidate_reference_indexes")
            if not isinstance(candidate_indexes, list):
                raise ValueError("baseline reference disposition must list candidate references")
            if any(type(index) is not int or not 0 <= index < len(candidate_refs)
                   for index in candidate_indexes):
                raise ValueError("baseline reference disposition has an invalid candidate reference index")
            expected_indexes = [index for index, reference in enumerate(candidate_refs)
                                if baseline_index in reference.get("baseline_ref_indexes", [])]
            if candidate_indexes != expected_indexes:
                raise ValueError("baseline reference disposition does not match candidate reference links")
            if disposition["status"] == "mapped" and not candidate_indexes:
                raise ValueError("mapped baseline reference disposition has no candidate evidence")
            if disposition["status"] == "not_equivalent" and candidate_indexes:
                raise ValueError("not_equivalent baseline reference cannot point to candidate evidence")
            if ((answerability in ("answerable", "ambiguous")) !=
                    (disposition["status"] == "mapped")):
                raise ValueError("baseline reference disposition conflicts with frozen answerability")
            disposition_by_index[baseline_index] = disposition
        if sorted(disposition_by_index) != list(range(len(source_refs))):
            raise ValueError("baseline reference dispositions are incomplete")
        for reference in candidate_refs:
            baseline_indexes = reference.get("baseline_ref_indexes")
            if (not isinstance(baseline_indexes, list)
                    or any(type(index) is not int or not 0 <= index < len(source_refs)
                           for index in baseline_indexes)
                    or len(set(baseline_indexes)) != len(baseline_indexes)):
                raise ValueError("candidate evidence has invalid baseline reference links")
            if any(disposition_by_index[index]["status"] != "mapped"
                   for index in baseline_indexes):
                raise ValueError("candidate evidence is linked to an unmapped baseline reference")
        candidate_sample = dict(sample)
        candidate_sample["evidence_refs"] = [{
            "path": ref["path"],
            "line_ranges": ([[ref["line_range"]["start"], ref["line_range"]["end"]]]
                            if ref.get("line_range") else []),
            "selector": ref.get("selector"),
            "evidence_role": ref["evidence_role"],
            "document_id": ref["document_id"],
            "source_file_sha256": ref["source_file_sha256"],
        } for ref in candidate_refs]
        candidate_sample["_candidate_context_refs"] = [{
            "path": ref["path"],
            "line_ranges": ([[ref["line_range"]["start"], ref["line_range"]["end"]]]
                            if ref.get("line_range") else []),
            "selector": ref.get("selector"),
            "evidence_role": ref["evidence_role"],
            "document_id": ref["document_id"],
            "source_file_sha256": ref["source_file_sha256"],
        } for ref in contexts]
        candidate_sample["_candidate_adjudication"] = status
        candidate_sample["_candidate_answerability"] = answerability
        candidate_sample["_candidate_b2_evidence_ref_count"] = len(source_refs)
        candidate_sample["_candidate_context_count"] = len(contexts)
        enriched.append(candidate_sample)
    return enriched, manifest, raw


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
        (b2_manifest.get("source_revision"),
         FROZEN_B2_SOURCE_REVISION, "B2 manifest source revision"),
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
        corpus_version: str = "b2-v1",
        candidate_manifest: dict | None = None,
        candidate_manifest_bytes: bytes | None = None,
        max_tool_calls: int = 45,
        index_artifact_sha256: str | None = None) -> dict:
    expected_mode = expected_mode or EXPECTED_MODE
    if expected_mode != EXPECTED_MODE:
        raise ValueError("ECS Sparse acceptance requires expected_mode=sparse")
    if candidate_manifest is not None:
        candidate_version = (candidate_manifest.get("candidate") or {}).get("corpus_version")
        if candidate_version != corpus_version:
            raise ValueError("candidate evidence contract and tested corpus version differ")
    elif corpus_version != "b2-v1":
        # Cross-version runs without candidate adjudication remain available as
        # diagnostics, but their historical-reference nature is explicit below.
        pass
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
    call_budget = ToolCallBudget(max_tool_calls)
    full_bytes = search_bytes = read_bytes = 0
    full_ms, search_ms, read_ms = [], [], []
    index_meta = None
    index_meta_signature = None
    index_meta_seen = False
    source_snapshot = None
    for sample in samples:
        sid, query = sample["sample_id"], sample["query"]
        try:
            legacy, n_full, t_full = call_budget.call(
                client, {"query": query, "kind": "knowledge"}, sid)
            compact, n_search, t_search = call_budget.call(client, {
                "query": query, "kind": "knowledge", "response_mode": "compact", "k": 3,
            }, sid)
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
        top3_metadata = _top3_evidence_metadata(compact)
        context_refs = sample.get("_candidate_context_refs", [])
        matching_items = [item for item in evidence_items
                          if any(_search_overlaps_expected_reference(item, target)
                                 for target in expected_refs)]
        context_matching_items = [item for item in evidence_items
                                  if any(_search_overlaps_expected_reference(item, target)
                                         for target in context_refs)]
        preferred_items = matching_items + [item for item in evidence_items
                                             if item not in matching_items]
        read_candidates = []
        source_digest_mismatch_items = []
        seen_refs = set()
        for item in matching_items:
            item_ref = item.get("evidence_ref")
            if isinstance(item_ref, str) and item_ref not in seen_refs:
                expected_source_digest = _matching_candidate_source_digest(item, expected_refs)
                if (expected_source_digest is not None
                        and item.get("content_sha256") != expected_source_digest):
                    source_digest_mismatch_items.append(item)
                    failures.append({"sample_id": sid, "check": "evidence_source_digest",
                                     "reason": "Search file digest differs from the adjudicated candidate source file"})
                    seen_refs.add(item_ref)
                    continue
                read_candidate = dict(item)
                if expected_source_digest is not None:
                    read_candidate["_expected_source_file_sha256"] = expected_source_digest
                read_candidates.append(read_candidate)
                seen_refs.add(item_ref)
        # Preserve the historical single-best-hit integrity probe when no
        # adjudicated path/range candidate exists. Never synthesize a merged
        # Evidence Reference or a non-contiguous Search range.
        if not read_candidates and not source_digest_mismatch_items:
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
        read_result_records = []
        read_references = []
        read_pages = []
        read_page_count = 0
        read_page_request_count = 0
        read_response_page_count = 0
        read_validated_page_count = 0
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
                                   "attempted_page_request_count": 0, "response_page_count": 0,
                                   "validated_page_count": 0,
                                   "issue": "Search evidence lacks a path or valid content SHA-256",
                                   "failure_check": "evidence_identity"}
                    else:
                        payload_issue = _search_payload_issue(candidate)
                        if payload_issue:
                            summary = {"status": "invalid_search_evidence", "result": None,
                                       "pages": [], "page_count": 0, "response_bytes": 0,
                                       "latency_ms": 0.0, "fully_read": False,
                                       "attempted_page_request_count": 0, "response_page_count": 0,
                                       "validated_page_count": 0,
                                       "issue": payload_issue, "failure_check": "evidence_payload"}
                        else:
                            summary = _read_full_reference(
                                client, candidate, call_budget=call_budget, sample_id=sid,
                                expected_source_file_sha256=candidate.get(
                                    "_expected_source_file_sha256"))
                    candidate_statuses.append(summary["status"])
                    result = summary.get("result")
                    if isinstance(result, dict):
                        read_results.append(result)
                    read_result_records.append({"result": result,
                                                "search_identity": candidate,
                                                "fully_read": summary.get("fully_read") is True})
                    detail = {
                        "path": candidate_path,
                        "selector": candidate.get("selector"),
                        "search_line_range": candidate.get("line_range"),
                        "read_line_range": (result.get("line_range") if isinstance(result, dict) else None),
                        "content_sha256_matches": (isinstance(result, dict)
                                                    and result.get("content_sha256") == candidate_digest),
                        "search_source_file_digest_matches": (
                            None if candidate.get("_expected_source_file_sha256") is None else
                            candidate.get("content_sha256") == candidate.get(
                                "_expected_source_file_sha256")),
                        "read_identity_matches_search": (isinstance(result, dict)
                            and _read_result_matches_search_identity(result, candidate)),
                        "fully_read": summary.get("fully_read") is True,
                        "status": summary["status"],
                        "page_count": summary.get("page_count", 0),
                        "page_request_count": summary.get("attempted_page_request_count", 0),
                        "response_page_count": summary.get("response_page_count", 0),
                        "validated_page_count": summary.get("validated_page_count", 0),
                        "pages": summary.get("pages", []),
                    }
                    read_references.append(detail)
                    read_pages.extend(summary.get("pages", []))
                    read_page_count += summary.get("page_count", 0)
                    read_page_request_count += summary.get("attempted_page_request_count", 0)
                    read_response_page_count += summary.get("response_page_count", 0)
                    read_validated_page_count += summary.get("validated_page_count", 0)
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

        complete_read_results = [record["result"] for record in read_result_records
                                 if record.get("fully_read")
                                 and isinstance(record.get("result"), dict)
                                 and _read_result_matches_search_identity(
                                     record["result"], record["search_identity"])]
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
            elif source_digest_mismatch_items:
                coverage_status = "source_file_digest_mismatch"
            elif not matching_items:
                coverage_status = "path_or_range_mismatch"
            elif not read_candidates or not any(
                    _search_overlaps_expected_reference(item, target)
                    for item in read_candidates for target in expected_refs):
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
            "knowledge_answerability": sample.get("_candidate_answerability",
                                                  sample.get("knowledge_answerability")),
            "frozen_b2_evidence_ref_count": sample.get("_candidate_b2_evidence_ref_count",
                                                       len(_expected_evidence_references(sample))),
            "candidate_adjudication": sample.get("_candidate_adjudication"),
            "candidate_context_reference_count_not_scored": sample.get("_candidate_context_count", 0),
            "context_matching_search_hit_count_not_scored": len(context_matching_items),
            "context_search_status_not_scored": (
                "not_applicable" if not context_refs else
                "context_match" if context_matching_items else
                "other_search_hit" if evidence_items else "no_hit"),
            "top3_evidence_metadata": top3_metadata,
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
            "read_page_request_count": read_page_request_count,
            "read_response_page_count": read_response_page_count,
            "read_validated_page_count": read_validated_page_count,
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
    semantic_roles = {"direct_active_kb_support", "challenge_interpretation"}
    if candidate_manifest:
        semantic_rows = [sample for sample in samples
                         if sample.get("_candidate_adjudication") == "mapped"]
        semantic_scope_status = "source_adjudicated_candidate"
    elif expected_corpus_version == "b2-v1":
        semantic_rows = [sample for sample in samples if any(
            (ref.get("evidence_role") or ref.get("role")) in semantic_roles
            for ref in _expected_evidence_references(sample))]
        semantic_scope_status = "frozen_b2_contract"
    else:
        # Historical B2 line references cannot support semantic hit claims on
        # another corpus version, even when a path happens to remain present.
        semantic_rows = []
        semantic_scope_status = "not_applicable_cross_version_historical_diagnostic"
    semantic_row_ids = {sample["sample_id"] for sample in semantic_rows}
    semantic_covered_ids = {row["sample_id"] for row in rows
                            if row["sample_id"] in semantic_row_ids
                            and row["expected_evidence_coverage"] == "covered"
                            and row.get("matched_evidence_role") in semantic_roles}
    semantic_coverage_rate = (len(semantic_covered_ids) / len(semantic_rows)
                              if semantic_rows else None)
    semantic_gate_status = "not_applicable"
    if candidate_manifest:
        if not semantic_rows:
            semantic_gate_status = "fail_empty_denominator"
            failures.append({"check": "semantic_evidence_coverage",
                             "reason": "candidate semantic coverage denominator is empty"})
        elif semantic_coverage_rate < 1.0:
            semantic_gate_status = "fail_below_threshold"
            failures.append({"check": "semantic_evidence_coverage",
                             "reason": "candidate semantic evidence coverage is below the 1.0 gate"})
        else:
            semantic_gate_status = "pass"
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
    page_request_count = sum(row.get("read_page_request_count", 0) for row in read_attempts)
    response_page_count = sum(row.get("read_response_page_count", 0) for row in read_attempts)
    validated_page_count = sum(row.get("read_validated_page_count", 0) for row in read_attempts)
    complete_page_count = sum(
        bool(page.get("complete")) for row in read_attempts for page in row.get("read_pages", []))
    valid_reads_for_expected_evidence = [row for row in evidence_rows
                                         if row["read_status"] == "ok"]
    complete = len(rows) == len(samples)
    status = ("FAIL" if failures or not complete else
              "PASS" if len(samples) == 15 else "PARTIAL")
    manifest_sha256 = (_sha256(candidate_manifest_bytes)
                       if candidate_manifest_bytes is not None else None)
    candidate_mode = candidate_manifest is not None
    if candidate_mode:
        contract_name = "canonical-en-v6 source-adjudicated Calibration evidence"
    elif expected_corpus_version == "b2-v1":
        contract_name = "frozen B2 Calibration evidence contract"
    else:
        contract_name = "legacy cross-version historical-reference mismatch diagnostic"
    metadata_sha256 = (_sha256(json.dumps(index_meta, ensure_ascii=False, sort_keys=True,
                                         separators=(",", ":")).encode("utf-8"))
                       if isinstance(index_meta, dict) else None)
    adjudication_counts = {}
    answerability_counts = {}
    if candidate_mode:
        for sample in samples:
            label = sample.get("_candidate_adjudication") or "missing"
            adjudication_counts[label] = adjudication_counts.get(label, 0) + 1
    for sample in samples:
        label = sample.get("_candidate_answerability", sample.get("knowledge_answerability"))
        if isinstance(label, str):
            answerability_counts[label] = answerability_counts.get(label, 0) + 1
    frozen_b2_evidence_bearing_sample_count = sum(
        sample.get("_candidate_b2_evidence_ref_count",
                   len(_expected_evidence_references(sample))) > 0 for sample in samples)
    frozen_b2_reference_entry_count = sum(
        sample.get("_candidate_b2_evidence_ref_count",
                   len(_expected_evidence_references(sample))) for sample in samples)
    semantic_target_sample_count = sum(
        sample.get("_candidate_answerability", sample.get("knowledge_answerability"))
        in ("answerable", "ambiguous") for sample in samples)
    unsupported_rows = [row for row in rows if row.get("knowledge_answerability") == "unsupported"]
    unsupported_context_only_sample_count = sum(
        row.get("candidate_adjudication") == "unavailable"
        and row.get("candidate_context_reference_count_not_scored", 0) > 0
        for row in unsupported_rows)
    unsupported_with_search_hit_count = sum(row.get("hit_count", 0) > 0 for row in unsupported_rows)
    unsupported_with_context_match_count = sum(
        row.get("context_matching_search_hit_count_not_scored", 0) > 0
        for row in unsupported_rows)
    unsupported_no_evidence_control_count = sum(
        row.get("candidate_adjudication") == "no_evidence" for row in unsupported_rows)
    return {
        "schema": "mlogent-remote-mcp-c2/v3",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "evaluation_contract": {
            "name": contract_name,
            "candidate_evidence_manifest_sha256": manifest_sha256,
            "candidate_manifest_version": ((candidate_manifest or {}).get("manifest_version")),
            "b2_answerability_labels_unchanged": True,
            "historical_b2_ranges_used_for_candidate_scoring": False if candidate_mode else None,
            "candidate_adjudication_counts": adjudication_counts,
            "context_only_references_excluded_from_scoring": candidate_mode,
            "b2_answerability_counts": answerability_counts,
            "frozen_b2_evidence_bearing_sample_count": frozen_b2_evidence_bearing_sample_count,
            "frozen_b2_reference_entry_count": frozen_b2_reference_entry_count,
            "semantic_answerable_or_ambiguous_target_count": semantic_target_sample_count,
            "unsupported_context_only_sample_count": unsupported_context_only_sample_count,
            "unsupported_no_evidence_control_count": unsupported_no_evidence_control_count,
        },
        "expected_mode": expected_mode,
        "expected_corpus_version": expected_corpus_version,
        "expected_corpus_sha256": expected_corpus_sha256,
        "reviewed_pin_registry_revision": pin_registry_revision,
        "expected_b2_corpus_sha256": expected_b2_corpus_sha256,
        "observed_source_snapshot": source_snapshot,
        "scope": "real loopback/remote HTTP MCP Search → Read Calibration only; no answer generation",
        "run_configuration": {
            "query_count": len(samples),
            "search_k": 3,
            "interval_seconds": getattr(client, "interval", None),
            "timeout_seconds": getattr(client, "timeout", None),
            "max_tool_calls": max_tool_calls,
            "acceptance_policy": "strict: every adjudicated evidence sample must be covered and read with identity integrity; expected no-evidence samples must return no hit",
            "acceptance_thresholds": {"minimum_candidate_evidence_coverage": 1.0,
                                      "maximum_unadjudicated_hits_on_no_evidence": 0,
                                      "maximum_failed_reads": 0},
            "index_artifact_sha256": index_artifact_sha256,
            "index_metadata_sha256": metadata_sha256,
            "calibration_slice_sha256": _sha256(slice_bytes),
            "candidate_evidence_manifest_sha256": manifest_sha256,
        },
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
        "context_retrieval_diagnostics_not_scored": {
            "unsupported_sample_count": len(unsupported_rows),
            "unsupported_with_context_only_references": unsupported_context_only_sample_count,
            "unsupported_with_any_search_hit": unsupported_with_search_hit_count,
            "unsupported_with_context_matching_search_hit": unsupported_with_context_match_count,
            "unsupported_no_evidence_control_count": unsupported_no_evidence_control_count,
            "interpretation": "context availability and retrieval observations only; never answerability, semantic coverage, or correct refusal",
        },
        "semantic_evidence_coverage": {
            "status": semantic_scope_status,
            "scope": "retrieval of adjudicated direct/challenge evidence only; not final-answer correctness",
            "eligible_sample_count": len(semantic_rows),
            "covered_sample_count": len(semantic_covered_ids),
            "sample_coverage_rate": semantic_coverage_rate,
            "gate_status": semantic_gate_status,
            "minimum_coverage_rate": 1.0 if candidate_mode else None,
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
            "interpretation": "integrity of Search-selected Evidence References that the runner attempted to read; does not establish correctness of every returned Search hit",
            "attempted_count": read_reference_count,
            "valid_count": len(valid_reads),
            "complete_count": len(complete_reads),
            "full_read_rate": (len(complete_reads) / read_reference_count
                               if read_reference_count else None),
            "sample_full_read_rate": (sum(row["read_completeness"] == "complete"
                                           for row in read_attempts) / len(read_attempts)
                                      if read_attempts else None),
            "page_request_count": page_request_count,
            "response_page_count": response_page_count,
            "validated_page_count": validated_page_count,
            "complete_page_count": complete_page_count,
            "truncated_count": len(truncated_reads),
            "failed_count": len(failed_reads),
            "expected_evidence_valid_read_count": len(valid_reads_for_expected_evidence),
            "expected_evidence_without_valid_read_count": (
                len(expected_evidence_samples) - len(valid_reads_for_expected_evidence)),
        },
        "tool_request_accounting": call_budget.report(),
        "final_answer_quality": {"status": "NOT_RUN",
                                 "reason": "The runner does not generate or grade answers."},
        "limitations": [
            "embedding_dimensions is index metadata, not a vector-row completeness check.",
            "Sparse mode validates the SQLite FTS5 query path, not Dense/Hybrid availability.",
            "Selected-reference Read integrity does not prove the identity, relevance, or readability of every Search hit; compact Top-3 identity metadata is recorded separately.",
            "Single-page C2 Reads do not prove general pagination behavior; the separate test_real_loopback_mcp_http_multipage_and_selector_reads regression exercises multi-page and selector Reads over loopback HTTP MCP.",
            "A source line larger than the server max_bytes cannot be split; the server returns line_exceeds_budget and the Read fails.",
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
    parser.add_argument("--corpus-version",
                        help="reviewed version from tools/knowledge_corpus.py")
    parser.add_argument("--candidate-evidence-manifest", type=Path,
                        help="source-adjudicated candidate evidence contract (required for candidate quality C2)")
    parser.add_argument("--legacy-cross-version-diagnostic", action="store_true",
                        help="explicitly run frozen B2 references against another corpus as a historical-mismatch diagnostic")
    parser.add_argument("--max-tool-calls", type=int, default=45,
                        help="hard ceiling for all attempted mlog_kb Search/Read calls")
    parser.add_argument("--index-artifact", type=Path,
                        help="optional local index file whose SHA-256 is included in the report")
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
        candidate_manifest = None
        candidate_manifest_bytes = None
        if args.candidate_evidence_manifest is not None:
            samples, candidate_manifest, candidate_manifest_bytes = load_candidate_evidence_manifest(
                args.candidate_evidence_manifest, samples, raw)
            candidate_version = candidate_manifest["candidate"]["corpus_version"]
            if args.corpus_version is not None and args.corpus_version != candidate_version:
                parser.error("--corpus-version must match the candidate evidence manifest")
            corpus_version = candidate_version
        else:
            corpus_version = args.corpus_version or "b2-v1"
        if corpus_version != "b2-v1" and candidate_manifest is None:
            if not args.legacy_cross_version_diagnostic:
                parser.error("cross-version runs require --candidate-evidence-manifest or the explicit diagnostic flag")
        elif args.legacy_cross_version_diagnostic and candidate_manifest is not None:
            parser.error("the legacy diagnostic flag cannot be combined with candidate adjudication")
        elif args.legacy_cross_version_diagnostic and corpus_version == "b2-v1":
            parser.error("the legacy cross-version diagnostic requires a non-B2 corpus version")
        if args.max_tool_calls < 1:
            parser.error("--max-tool-calls must be positive")
        index_artifact_sha256 = None
        if args.index_artifact is not None:
            index_artifact_sha256 = _sha256(args.index_artifact.read_bytes())
        report = run(HTTPMCPClient(args.url, token, args.timeout_seconds, args.interval_seconds,
                                   allow_loopback_http=args.allow_loopback_http),
                     samples, raw, args.expected_mode, corpus_version,
                     candidate_manifest=candidate_manifest,
                     candidate_manifest_bytes=candidate_manifest_bytes,
                     max_tool_calls=args.max_tool_calls,
                     index_artifact_sha256=index_artifact_sha256)
        report["reproducible_command"] = [
            "python", "tests/kbruntime/run_mcp_remote_acceptance.py",
            "--url", normalize_mcp_url(args.url,
                                       allow_loopback_http=args.allow_loopback_http),
            "--slice", args.slice.as_posix(),
            "--max-samples", str(args.max_samples),
            "--interval-seconds", str(args.interval_seconds),
            "--timeout-seconds", str(args.timeout_seconds),
            "--expected-mode", args.expected_mode,
            "--corpus-version", corpus_version,
            "--max-tool-calls", str(args.max_tool_calls),
        ]
        if args.allow_loopback_http:
            report["reproducible_command"].append("--allow-loopback-http")
        if args.candidate_evidence_manifest is not None:
            report["reproducible_command"].extend([
                "--candidate-evidence-manifest", args.candidate_evidence_manifest.as_posix()])
        if args.index_artifact is not None:
            report["reproducible_command"].extend([
                "--index-artifact", args.index_artifact.as_posix()])
        if args.output is not None:
            report["reproducible_command"].extend(["--output", args.output.as_posix()])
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
