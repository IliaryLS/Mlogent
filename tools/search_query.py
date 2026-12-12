"""Shared query preparation for Knowledge Search and its diagnostics."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PreparedSearchQuery:
    original_query: str
    query_before_cjk_expansion: str
    expanded_query: str
    official_terms: list[dict[str, Any]]
    official_identifier_expansions: list[str]
    cjken_alias_matches: list[Any]


def prepare_search_query(query: str, *, include_official_terms: bool = False) -> PreparedSearchQuery:
    """Apply the same official-ID and CJK expansion steps used by Search.

    ``include_official_terms`` is enabled by the MCP Knowledge Search path and
    its paired offline diagnostic. The CLI path keeps its existing CJK-only
    behavior.
    """
    official: list[dict[str, Any]] = []
    extra_ids: list[str] = []
    before_cjk = query
    if include_official_terms:
        import official_terms

        official = official_terms.lookup(
            query, include_turrets=any(word in query for word in ("炮台", "炮塔")))
        extra_ids = [row["id"] for row in official
                     if row.get("id") and (row["id"] in query or row.get("zh_CN") in query)]
        before_cjk = " ".join([query, *extra_ids])

    try:
        import cjken
    except Exception:
        expanded, aliases = before_cjk, []
    else:
        expanded, aliases = cjken.expand(before_cjk)

    return PreparedSearchQuery(
        original_query=query,
        query_before_cjk_expansion=before_cjk,
        expanded_query=expanded,
        official_terms=official,
        official_identifier_expansions=extra_ids,
        cjken_alias_matches=aliases,
    )
