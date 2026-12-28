"""Exact entity/fact lookup over the Git-owned ``knowledge/00-data`` tables.

This module intentionally uses JSON records, never embeddings, for numerical
facts. If it cannot identify one entity and one field confidently it returns
None so the caller may use ordinary knowledge retrieval instead.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "knowledge" / "00-data"
TABLES = ("turrets", "blocks", "units", "items", "liquids", "bullets", "status", "rules", "formulas")
FIELD_TERMS = {
    "range": ("射程", "range"),
    "damage": ("伤害", "damage"),
    "speed": ("速度", "speed"),
    "reload": ("装填", "装填时间", "reload"),
    "health": ("生命", "血量", "health"),
    "armor": ("护甲", "armor"),
    "buildTime": ("建造时间", "build time", "buildtime"),
    "power.usage": ("耗电", "功率消耗", "power usage", "power.usage"),
    "power.production": ("发电", "功率产出", "power production", "power.production"),
    "itemCapacity": ("物品容量", "item capacity", "itemcapacity"),
    "liquidCapacity": ("液体容量", "liquid capacity", "liquidcapacity"),
}
FIELD_UNITS = {
    "range": "world units (8 world units = 1 tile)",
    "reload": "ticks", "buildTime": "ticks", "speed": "world units per tick",
    "power.usage": "power per tick", "power.production": "power per tick",
}


def _records(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        for key in ("records", "items", "entries", "rows", "data"):
            if isinstance(data.get(key), list):
                return [r for r in data[key] if isinstance(r, dict)]
        return [dict(value, id=key) for key, value in data.items() if isinstance(value, dict)]
    return []


def _entities(query: str) -> list[dict]:
    found: dict[tuple[str, str], dict] = {}
    for table in TABLES:
        for row in _records(DATA / f"{table}.json"):
            ident = str(row.get("id", ""))
            name = str(row.get("name", ""))
            if not ident:
                continue
            pattern = rf"(?<![\w-]){re.escape(ident)}(?![\w-])"
            if re.search(pattern, query, re.IGNORECASE) or (name and name.casefold() in query.casefold()):
                found[(table, ident.casefold())] = {"table": table, "id": ident, "name": name}
    try:
        import official_terms
        for term in official_terms.lookup(query):
            for table in TABLES:
                for row in _records(DATA / f"{table}.json"):
                    if str(row.get("id", "")).casefold() == str(term.get("id", "")).casefold():
                        found[(table, str(row.get("id")).casefold())] = {
                            "table": table, "id": row.get("id"), "name": row.get("name"),
                            "zh_CN": term.get("zh_CN")}
    except (ImportError, OSError, ValueError):
        pass
    return list(found.values())


def _field(query: str) -> str | None:
    low = query.casefold()
    matches = []
    for field, terms in FIELD_TERMS.items():
        if any(term.casefold() in low for term in terms):
            matches.append((max(map(len, terms)), field))
    matches.sort(reverse=True)
    return matches[0][1] if matches else None


def _get(record: dict, field: str):
    value = record
    for key in field.split("."):
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def lookup(query: str, *, version: str | None = None) -> dict | None:
    """Return a cited exact fact, an explicit unknown, or None for non-fact queries."""
    field = _field(query)
    if not field and re.search(r"(?:是否有|有没有|存在|名为|叫做|named|called)", query, re.IGNORECASE):
        named = re.search(r"(?:名为|叫做|named|called)\s*([A-Za-z][A-Za-z0-9_-]{2,})", query,
                          re.IGNORECASE)
        if named and re.search(r"(?:方块|block)", query, re.IGNORECASE):
            ident = named.group(1).casefold()
            known = any(str(r.get("id", "")).casefold() == ident
                        for r in _records(DATA / "blocks.json"))
            if not known:
                return {"mode": "structured", "status": "not_found", "entity": ident,
                        "field": "id", "domain": "data", "document_status": "active",
                        "game_version": version or "v160.7",
                        "confidence": "S", "source": "knowledge/00-data/blocks.json",
                        "message": "完整原版方块表中不存在此 ID；未使用语义检索猜测。"}
    if not field:
        return None
    entities = _entities(query)
    if not entities:
        return None
    if len(entities) != 1:
        # Several matched tables for one content ID are equivalent; prefer its
        # specialized table. Distinct IDs remain ambiguous and must not be guessed.
        ids = {str(e["id"]).casefold() for e in entities}
        if len(ids) != 1:
            return {"mode": "structured", "status": "ambiguous",
                    "message": "请明确实体类别或游戏内 ID。",
                    "candidates": entities}
    entity_id = str(entities[0]["id"])
    same = [e for e in entities if str(e["id"]).casefold() == entity_id.casefold()]
    preferred = next((e for e in same if e["table"] in ("turrets", "units", "liquids", "items", "status")), same[0])
    matches = []
    for table in same:
        for rec in _records(DATA / f"{table['table']}.json"):
            if str(rec.get("id", "")).casefold() == entity_id.casefold():
                ver = rec.get("ver")
                ver = str(ver) if ver is not None else None
                if version:
                    requested = version.casefold().removeprefix("v")
                    actual = ver.casefold().removeprefix("v") if ver else ""
                    if not actual or requested != actual:
                        continue
                matches.append((table["table"], rec, ver))
    if version and not matches:
        return {"mode": "structured", "status": "unknown", "entity": entity_id,
                "field": field, "requested_version": version,
                "message": "该实体在指定版本的数据源中没有此事实。"}
    matches.sort(key=lambda v: (v[0] != preferred["table"], v[0]))
    for table, rec, ver in matches:
        value = _get(rec, field)
        if value is None:
            continue
        source = f"knowledge/00-data/{table}.json#id={entity_id}"
        return {"mode": "structured", "status": "found", "entity": entity_id,
                "name": rec.get("name") or preferred.get("name"), "field": field,
                "value": value, "unit": FIELD_UNITS.get(field),
                "game_version": ver, "confidence": "S", "source": source,
                "source_anchor": rec.get("src"),
                "note": "精确值来自版本化结构化数据；未使用语义检索推测。"}
    return {"mode": "structured", "status": "unknown", "entity": entity_id,
            "field": field, "requested_version": version,
            "message": "结构化数据没有该字段；不以语义检索猜测精确值。"}
