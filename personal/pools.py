"""How far each HKJC football pool code has actually been verified.

Parsed prices exist only for the odds types this repo already queries:
HAD / HDC / HIL (EHA / EDC / EHL are the paired types in those same
queries; they are named only when the code is present).

CRS, FGS, TTG, OOE, HFT and HHA are named because the phase-1 brief and
the local sellingPools snapshots identify them. Their prices are not
parsed. Every other code is shown as an untranslated selling flag.
"""
from __future__ import annotations

PARSED = {
    "HAD": "主客和",
    "EHA": "主客和配對盤",
    "HDC": "讓球",
    "EDC": "讓球配對盤",
    "HIL": "入球大細",
    "EHL": "入球大細配對盤",
}

# Named in the phase-1 brief. Prices are still not parsed.
NAMED_UNPARSED = {
    "CRS": "波膽",
    "FGS": "首名入球",
    "TTG": "總入球",
    "OOE": "入球單雙",
    "HFT": "半全場",
    "HHA": "讓球主客和",
}


def describe(code: str, *, parsed: bool) -> dict:
    if parsed or code in PARSED and parsed:
        return {"code": code, "name": PARSED.get(code, code), "state": "已解析"}
    if code in PARSED and parsed:
        return {"code": code, "name": PARSED[code], "state": "已解析"}
    if code in NAMED_UNPARSED:
        return {"code": code, "name": NAMED_UNPARSED[code], "state": "未解析"}
    if code in PARSED:
        return {"code": code, "name": PARSED[code], "state": "未解析"}
    return {"code": code, "name": None, "state": "只見代碼"}


def pools_for_match(selling: list | None, parsed_codes: set[str]) -> list[dict]:
    codes = []
    seen = set()
    for code in list(parsed_codes) + list(selling or []):
        if not code or code in seen:
            continue
        seen.add(code)
        codes.append(code)
    rows = [describe(code, parsed=code in parsed_codes) for code in codes]
    order = {"已解析": 0, "未解析": 1, "只見代碼": 2}
    rows.sort(key=lambda r: (order.get(r["state"], 9), r["code"]))
    return rows


def coverage(matches: list[dict]) -> list[dict]:
    """Count selling / parsed codes across the built match list."""
    bucket: dict[str, dict] = {}
    for match in matches:
        for row in match.get("pools") or []:
            item = bucket.setdefault(
                row["code"],
                {"code": row["code"], "name": row.get("name"), "state": row["state"], "count": 0},
            )
            item["count"] += 1
            if row["state"] == "已解析":
                item["state"] = "已解析"
                item["name"] = row.get("name") or item.get("name")
    rows = list(bucket.values())
    order = {"已解析": 0, "未解析": 1, "只見代碼": 2}
    rows.sort(key=lambda r: (order.get(r["state"], 9), -r["count"], r["code"]))
    return rows
