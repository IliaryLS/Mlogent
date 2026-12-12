"""Experimental, candidate-pool-only Sparse ranking policies.

These policies do not expand FTS recall. They reorder already retrieved chunks
and are deliberately opt-in until the pinned C2 and multilingual ablations pass.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_./:@-])"
    r"(?P<first>[+-]?\d+(?:\.\d+)?)"
    r"(?:\s*(?:-|–|—|to|至)\s*(?P<last>[+-]?\d+(?:\.\d+)?))?"
    r"\s*(?P<unit>%|(?:pixels?|px|tiles?|格子|格|像素|比例|seconds?|secs?|s|"
    r"milliseconds?|msecs?|ms)(?![A-Za-z0-9_])|"
    r"[A-Za-zµμ°][A-Za-z0-9_µμ°./^+-]*|"
    r"[\u3400-\u9fff]{1,4}(?=$|[\s,，;；:：。.!?！？、)\]）】}]))?",
    re.IGNORECASE,
)
_DATE = re.compile(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b")
_VERSION = re.compile(
    r"(?<![\w.])(?:v\d+(?:\.\d+)+|\d+(?:\.\d+){2,})(?![\w.])",
    re.IGNORECASE,
)
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_.:-]*")
_EN_WORD = re.compile(r"[a-z][a-z0-9_]{2,}", re.IGNORECASE)
_CJK_RUN = re.compile(r"[\u3400-\u9fff]+")
_CONTEXT_CUES = (
    ("单位", ("unit",)),
    ("能上", ("fit", "qualify", "pass")),
    ("普通", ("ordinary", "standard")),
    ("尺寸", ("size",)),
)
_LINE_CONTEXT = re.compile(
    r"(?:\b(?:line|lines|source\s+line|reference|ref|page|chapter)\b"
    r"\s*(?:no\.?\s*)?#?\s*[:=]?\s*$|第\s*$)", re.IGNORECASE,
)
_VERSION_CONTEXT = re.compile(r"\b(?:version|release|build)\s*[:=#]?\s*$", re.IGNORECASE)
_SENTENCE_BOUNDARIES = ".!?。！？;；\n"
_NON_UNIT_SUFFIXES = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "can", "could", "should", "would", "may", "might", "will", "and", "or",
    "but", "if", "then", "than", "of", "in", "on", "at", "by", "from", "to",
    "as", "for", "with", "has", "have", "had", "which", "that", "whose",
}

_UNIT_ALIASES = {
    "px": "px", "pixel": "px", "pixels": "px", "像素": "px",
    "tile": "tile", "tiles": "tile", "格": "tile", "格子": "tile",
    "s": "s", "sec": "s", "secs": "s", "second": "s", "seconds": "s",
    "ms": "ms", "msec": "ms", "msecs": "ms",
    "millisecond": "ms", "milliseconds": "ms",
    "%": "ratio", "比例": "proportion",
}
_MILLISECOND_UNITS = {"ms", "msec", "msecs", "millisecond", "milliseconds"}


@dataclass(frozen=True)
class NumericFact:
    raw: str
    start: float
    end: float
    unit: str | None
    span: tuple[int, int]
    raw_unit: str | None
    unit_known: bool
    is_range: bool


def parse_numeric_facts(text: str) -> tuple[list[NumericFact], list[dict[str, str]]]:
    """Parse values conservatively while retaining ignored numeric token reasons."""
    facts: list[NumericFact] = []
    ignored: list[dict[str, str]] = []
    for match in _NUMBER.finditer(text):
        raw = match.group(0).strip()
        if any(start < match.end() and end > match.start()
               for start, end in (item.span() for item in _DATE.finditer(text))):
            ignored.append({"raw": raw, "reason": "date"})
            continue
        if _VERSION.search(raw):
            ignored.append({"raw": raw, "reason": "version_like"})
            continue
        preceding = text[max(0, match.start() - 36):match.start()]
        if _LINE_CONTEXT.search(preceding) or _VERSION_CONTEXT.search(preceding):
            reason = ("version_like" if _VERSION_CONTEXT.search(preceding)
                      else "source_or_line_reference")
            ignored.append({"raw": raw, "reason": reason})
            continue

        raw_unit = match.group("unit")
        unit_text = (raw_unit or "").casefold()
        if unit_text in _NON_UNIT_SUFFIXES:
            raw_unit = None
            unit_text = ""
        unit_known = bool(unit_text and unit_text in _UNIT_ALIASES)
        unit = _UNIT_ALIASES[unit_text] if unit_known else raw_unit
        first = float(match.group("first"))
        last_text = match.group("last")
        last = float(last_text) if last_text is not None else first
        value_end = match.end("last") if last_text is not None else match.end("first")
        fact_end = match.end("unit") if raw_unit else value_end
        raw = text[match.start("first"):fact_end].strip()
        if unit_text == "%":
            first /= 100.0
            last /= 100.0
        elif unit_text in _MILLISECOND_UNITS:
            first /= 1000.0
            last /= 1000.0
            unit = "s"

        facts.append(NumericFact(
            raw=raw, start=first, end=last, unit=unit,
            span=(match.start("first"), fact_end), raw_unit=raw_unit,
            unit_known=unit_known, is_range=last_text is not None))

    for match in _IDENTIFIER.finditer(text):
        token = match.group(0)
        if re.search(r"\d", token) and re.search(r"[A-Za-z_.:]", token):
            ignored.append({"raw": token, "reason": "identifier"})
    return facts, ignored


def _terms(text: str) -> set[str]:
    terms = {word.casefold() for word in _EN_WORD.findall(text)}
    for run in _CJK_RUN.findall(text):
        if len(run) >= 2:
            terms.update(run[index:index + 2] for index in range(len(run) - 1))
    return terms


def _query_features(query: str) -> tuple[set[str], list[dict[str, Any]]]:
    features = _terms(query)
    expansions = []
    for cue, aliases in _CONTEXT_CUES:
        if cue in query:
            features.update(aliases)
            expansions.append({"cue": cue, "rank_only_features": list(aliases)})
    return features, expansions


def _ranges_compatible(left: dict, right: dict) -> bool:
    return (int(left["start"]) <= int(right["end"]) + 1
            and int(right["start"]) <= int(left["end"]) + 1)


def _same_document_snapshot(left: dict, right: dict) -> bool:
    required = ("document_id", "path", "source_snapshot", "content_sha256")
    if any(not left.get(key) or not right.get(key) for key in required):
        return False
    if any(left[key] != right[key] for key in required):
        return False
    return (left.get("kind") == right.get("kind")
            and left.get("game_version") == right.get("game_version")
            and left.get("domain") == right.get("domain"))


def _near_duplicate(left: dict, right: dict) -> bool:
    left_text = " ".join(str(left.get("text") or "").casefold().split())
    right_text = " ".join(str(right.get("text") or "").casefold().split())
    if left_text == right_text:
        return True
    left_terms = _terms(left_text)
    right_terms = _terms(right_text)
    union = left_terms | right_terms
    return bool(union) and len(left_terms & right_terms) / len(union) >= 0.9


def _numeric_context(text: str, span: tuple[int, int], radius: int = 96) -> str:
    """Return a bounded sentence-local context around one numeric fact."""
    start, end = span
    left_bound = max((text.rfind(mark, 0, start) for mark in _SENTENCE_BOUNDARIES), default=-1) + 1
    right_candidates = [position for mark in _SENTENCE_BOUNDARIES
                        if (position := text.find(mark, end)) >= 0]
    right_bound = min(right_candidates) if right_candidates else len(text)
    return text[max(left_bound, start - radius):min(right_bound, end + radius)].strip()


def _numeric_signal(query_facts: list[NumericFact], candidate_facts: list[NumericFact],
                    query_text: str, candidate_text: str) -> tuple[float, list[dict[str, Any]]]:
    if not query_facts or not candidate_facts:
        return 0.0, []

    explanations: list[dict[str, Any]] = []
    best: float | None = None
    for wanted in query_facts:
        query_context = _numeric_context(query_text, wanted.span)
        query_context_terms, _ = _query_features(query_context)
        for found in candidate_facts:
            candidate_context = _numeric_context(candidate_text, found.span)
            overlap = query_context_terms & _terms(candidate_context)
            if not overlap:
                continue
            same_range = (wanted.is_range and found.is_range
                          and (wanted.start, wanted.end) == (found.start, found.end))
            same_scalar = (not wanted.is_range and not found.is_range
                           and wanted.start == found.start)
            same_value = same_range or same_scalar
            unit_match = bool(wanted.unit and found.unit
                              and wanted.unit_known == found.unit_known
                              and wanted.unit == found.unit)
            unit_conflict = bool(wanted.unit and found.unit and not unit_match)
            if same_value and unit_match:
                reason = ("value_range_and_unit_match" if same_range
                          else "value_and_unit_match")
                signal = 1.0
            elif same_value and not wanted.unit and found.unit and found.unit_known:
                signal, reason = 0.25, "value_only_query_with_candidate_unit"
            elif same_value and not wanted.unit and not found.unit:
                signal, reason = 0.1, "value_only_match"
            elif same_value and unit_conflict:
                signal, reason = -0.35, "value_matches_but_units_conflict"
            elif (wanted.is_range or found.is_range) and unit_match:
                signal, reason = -0.25, "range_value_conflict"
            elif (wanted.unit and found.unit == wanted.unit
                  and (wanted.start != found.start or wanted.end != found.end)):
                signal, reason = -0.25, "same_unit_value_conflict"
            else:
                continue
            if best is None or signal > best:
                best = signal
            explanations.append({"query": wanted.raw, "candidate": found.raw,
                                 "decision": reason, "signal": signal,
                                 "context_overlap": sorted(overlap),
                                 "query_context": query_context,
                                 "candidate_context": candidate_context})
    return (best if best is not None else 0.0), explanations


def rank_candidates(query: str, candidates: list[dict], *, k: int,
                    policy: str = "baseline") -> tuple[list[dict], dict[str, Any]]:
    """Rank a fixed candidate pool and return original chunk records unchanged."""
    allowed = {"baseline", "numeric", "bundle", "numeric_bundle"}
    if policy not in allowed:
        raise ValueError(f"unsupported experimental policy: {policy}")
    if not 1 <= k <= 50:
        raise ValueError("k must be between 1 and 50")

    query_facts, ignored_query = parse_numeric_facts(query)
    query_terms, context_expansions = _query_features(query)
    base_order = sorted(candidates, key=lambda item: (
        -float(item["base_score"]),
        int(item.get("sparse_rank") or item["candidate_id"]),
        int(item["candidate_id"]),
    ))
    baseline_positions = {item["candidate_id"]: index + 1
                          for index, item in enumerate(base_order)}
    candidate_explanations: dict[int, dict[str, Any]] = {}
    numeric_scores: dict[int, float] = {}
    for item in candidates:
        text = str(item.get("text") or "")
        candidate_facts, ignored = parse_numeric_facts(text)
        signal, evidence = _numeric_signal(query_facts, candidate_facts, query, text)
        # RRF-derived scores remain ranking inputs. The bounded feature can move
        # a candidate only in proportion to its existing lexical contribution.
        numeric_delta = max(-0.25, min(0.25, signal * 0.25)) * float(item["base_score"])
        numeric_scores[int(item["candidate_id"])] = float(item["base_score"]) + numeric_delta
        candidate_explanations[int(item["candidate_id"])] = {
            "candidate_id": item["candidate_id"], "document_id": item.get("document_id"),
            "path": item.get("path"), "line_range": [item.get("start"), item.get("end")],
            "source_digest": item.get("content_sha256"),
            "baseline_rank": baseline_positions[item["candidate_id"]],
            "base_score_input": float(item["base_score"]),
            "sparse_rank": item.get("sparse_rank"),
            "bm25_score": item.get("bm25_score"),
            "numeric_facts": [fact.__dict__ for fact in candidate_facts],
            "ignored_numeric_tokens": ignored,
            "numeric_feature_decisions": evidence,
            "numeric_score_delta": numeric_delta,
            "adjacent_candidate_ids": [],
        }

    for index, left in enumerate(candidates):
        for right in candidates[index + 1:]:
            if (_same_document_snapshot(left, right)
                    and _ranges_compatible(left, right)):
                candidate_explanations[int(left["candidate_id"])] ["adjacent_candidate_ids"].append(
                    right["candidate_id"])
                candidate_explanations[int(right["candidate_id"])] ["adjacent_candidate_ids"].append(
                    left["candidate_id"])

    use_numeric = policy in {"numeric", "numeric_bundle"}
    use_bundle = policy in {"bundle", "numeric_bundle"}
    scores = numeric_scores if use_numeric else {
        int(item["candidate_id"]): float(item["base_score"]) for item in candidates}
    ordered = sorted(candidates, key=lambda item: (-scores[int(item["candidate_id"])],
                                                   baseline_positions[item["candidate_id"]]))
    selected: list[dict] = []
    moved_reasons: dict[int, str] = {}

    if use_bundle:
        selected, moved_reasons = _select_with_bundles(
            query_terms, ordered, scores, k, candidate_explanations)
    else:
        selected = ordered[:k]

    if not moved_reasons:
        moved_reasons = {int(item["candidate_id"]):
                         ("unchanged" if baseline_positions[item["candidate_id"]] == rank
                          else f"ranked_by_{policy}")
                         for rank, item in enumerate(selected, 1)}
    final_positions = {int(item["candidate_id"]): rank
                       for rank, item in enumerate(selected, 1)}
    for candidate_id, explanation in candidate_explanations.items():
        explanation["final_rank"] = final_positions.get(candidate_id)
        explanation["movement_reason"] = moved_reasons.get(candidate_id, "outside_top_k")

    trace = {
        "policy": policy, "query_terms": sorted(query_terms),
        "query_context_feature_expansions": context_expansions,
        "query_numeric_facts": [fact.__dict__ for fact in query_facts],
        "ignored_query_numeric_tokens": ignored_query,
        "candidate_count": len(candidates), "requested_k": k,
        "returned_count": len(selected), "candidates": list(candidate_explanations.values()),
        "baseline_top_k": [int(item["candidate_id"]) for item in base_order[:k]],
        "final_top_k": [int(item["candidate_id"]) for item in selected],
    }
    return selected, trace


def _select_with_bundles(query_terms: set[str], ordered: list[dict],
                         scores: dict[int, float], k: int,
                         explanations: dict[int, dict[str, Any]]) -> tuple[list[dict], dict[int, str]]:
    effective_scores = dict(scores)
    pairs: dict[int, list[dict]] = {}
    for index, left in enumerate(ordered):
        for right in ordered[index + 1:]:
            if not (_same_document_snapshot(left, right)
                    and _ranges_compatible(left, right)):
                continue
            if _near_duplicate(left, right):
                left_id = int(left["candidate_id"])
                right_id = int(right["candidate_id"])
                if (scores[right_id] < scores[left_id]
                        or (scores[right_id] == scores[left_id] and right_id > left_id)):
                    loser_id, keeper_id = right_id, left_id
                else:
                    loser_id, keeper_id = left_id, right_id
                penalty = max(0.0, scores[loser_id] * 0.25)
                effective_scores[loser_id] -= penalty
                explanations[loser_id].setdefault("redundancy_penalties", []).append({
                    "with_candidate_id": keeper_id,
                    "reason": "near_duplicate_adjacent_chunk",
                    "score_delta": -penalty,
                })
                continue
            left_terms = _terms(str(left.get("text") or "")) & query_terms
            right_terms = _terms(str(right.get("text") or "")) & query_terms
            union = left_terms | right_terms
            complement = len(union - (left_terms & right_terms))
            shared = left_terms & right_terms
            overlap_ratio = len(shared) / max(1, len(union))
            if (len(union) <= max(len(left_terms), len(right_terms))
                    or overlap_ratio >= 0.9):
                continue
            best = max(effective_scores[int(left["candidate_id"])],
                       effective_scores[int(right["candidate_id"])])
            relevance_scale = max(best, 0.001)
            bundle_score = best + relevance_scale * min(0.2, complement / max(1, len(query_terms)) * 0.2)
            pairs.setdefault(int(left["candidate_id"]), []).append({
                "members": [left, right], "score": bundle_score,
                "complementary_terms": sorted(union - (left_terms & right_terms)),
            })

    ranked_units: list[dict[str, Any]] = [
        {"members": [item], "score": effective_scores[int(item["candidate_id"])],
         "complementary_terms": []}
        for item in ordered
    ]
    for options in pairs.values():
        ranked_units.extend(options)
    ranked_units.sort(key=lambda unit: (-unit["score"],
                                       min(int(item["candidate_id"]) for item in unit["members"]),
                                       len(unit["members"])))

    selected: list[dict] = []
    reasons: dict[int, str] = {}
    selected_ids: set[int] = set()
    for unit in ranked_units:
        members = unit["members"]
        member_ids = {int(item["candidate_id"]) for item in members}
        if member_ids & selected_ids or len(selected) + len(members) > k:
            continue
        is_bundle = len(members) > 1
        selected.extend(members)
        for item in members:
            candidate_id = int(item["candidate_id"])
            selected_ids.add(candidate_id)
            reasons[candidate_id] = ("selected_as_complementary_adjacent_bundle"
                                     if is_bundle else "selected_as_individual_candidate")
        if len(selected) == k:
            break
    for candidate_id, explanation in explanations.items():
        explanation["bundle_reasons"] = [
            {"with_candidate_id": peer, "reason": "same_document_snapshot_and_adjacent_ranges"}
            for peer in explanation["adjacent_candidate_ids"]]
    return selected, reasons
