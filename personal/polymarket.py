"""Read-only Polymarket collection for Hong Kong markets.

Uses the public Gamma API and one CLOB midpoint probe. No orders, no
wallet, no private account. The result is a deduped cache, not a claim
that every Hong Kong market on the site was captured.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

HKT = timezone(timedelta(hours=8))
GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
HK_TAG = "102923"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
NEEDLES = (
    "hong kong",
    "hongkong",
    "hkex",
    "hang seng",
    "jimmy lai",
    "legco",
    "john lee",
)
SPORT_SLUGS = {
    "sports", "soccer", "football", "tennis", "basketball", "nba", "nfl",
    "mlb", "nhl", "mma", "ufc", "cricket", "golf", "esports", "f1",
    "baseball", "hockey",
}
REL_RANK = {"tag": 3, "title": 2, "description": 1}


def _now_label() -> str:
    return datetime.now(HKT).strftime("%Y-%m-%d %H:%M:%S") + "（香港時間）"


def _get(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode())


def _jsonish(value):
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _end_label(value: str | None) -> str | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(HKT)
    except ValueError:
        return value
    wd = "一二三四五六日"[dt.weekday()]
    return dt.strftime(f"%Y-%m-%d（週{wd}）%H:%M") + "（香港時間）"


def _is_sport(event: dict, market: dict) -> bool:
    tags = event.get("tags") or []
    slugs = {(t.get("slug") or "").lower() for t in tags}
    labels = {(t.get("label") or "").lower() for t in tags}
    if slugs & SPORT_SLUGS or labels & SPORT_SLUGS:
        return True
    text = f"{event.get('title') or ''} {market.get('question') or ''}".lower()
    return any(word in text for word in (" vs ", " vs. ", "football", "soccer", "premier league"))


def _relevance(event: dict, market: dict, origin: str) -> str | None:
    tags = {(t.get("slug") or "").lower() for t in (event.get("tags") or [])}
    title = " ".join([
        event.get("title") or "",
        market.get("question") or "",
        market.get("groupItemTitle") or "",
    ]).lower()
    description = (market.get("description") or event.get("description") or "")[:2000].lower()
    if origin == "tag" or "hong-kong" in tags:
        return "tag"
    if any(needle in title for needle in NEEDLES):
        return "title"
    if any(needle in description for needle in NEEDLES):
        return "description"
    return None


def normalise_event(event: dict, origin: str) -> list[dict]:
    markets = event.get("markets") or []
    rows = []
    tags = [t.get("label") for t in (event.get("tags") or []) if t.get("label")]
    for market in markets:
        relevance = _relevance(event, market, origin)
        if not relevance:
            continue
        names = _jsonish(market.get("outcomes"))
        prices = _jsonish(market.get("outcomePrices"))
        outcomes = []
        for index, name in enumerate(names):
            price = _float(prices[index]) if index < len(prices) else None
            outcomes.append({"name": name, "price": price})
        bucket = "hk_sport" if _is_sport(event, market) else "hk_non_sport"
        rows.append({
            "id": str(market.get("id") or ""),
            "event_id": str(event.get("id") or ""),
            "event_title": event.get("title"),
            "event_slug": event.get("slug"),
            "question": market.get("question") or event.get("title"),
            "group": market.get("groupItemTitle"),
            "slug": market.get("slug"),
            "url": f"https://polymarket.com/event/{event.get('slug')}" if event.get("slug") else None,
            "outcomes": outcomes,
            "volume": _float(market.get("volumeNum") if market.get("volumeNum") is not None else market.get("volume")) or 0,
            "liquidity": _float(market.get("liquidityNum") if market.get("liquidityNum") is not None else market.get("liquidity")),
            "end": market.get("endDate") or event.get("endDate"),
            "end_label": _end_label(market.get("endDate") or event.get("endDate")),
            "closed": bool(market.get("closed") if market.get("closed") is not None else event.get("closed")),
            "active": bool(market.get("active") if market.get("active") is not None else event.get("active")),
            "tags": tags[:8],
            "change_1d": _float(market.get("oneDayPriceChange")),
            "bucket": bucket,
            "relevance": relevance,
            "price_move": None,
        })
    return [row for row in rows if row["id"]]


def _prefer(current: dict, incoming: dict) -> dict:
    if REL_RANK.get(incoming["relevance"], 0) > REL_RANK.get(current["relevance"], 0):
        incoming["price_move"] = current.get("price_move")
        return incoming
    return current


def attach_moves(markets: list[dict], previous: list[dict] | None) -> None:
    old = {str(item.get("id")): item for item in (previous or [])}
    for market in markets:
        prev = old.get(market["id"])
        market["price_move"] = None
        if not prev:
            continue
        before = _first_price(prev)
        after = _first_price(market)
        if before is not None and after is not None and abs(before - after) >= 0.001:
            market["price_move"] = {"from": before, "to": after}


def _first_price(market: dict):
    outcomes = market.get("outcomes") or []
    if not outcomes:
        return None
    return _float(outcomes[0].get("price"))


def _search(query: str, max_pages: int, errors: list) -> tuple[list[dict], dict]:
    found = []
    reported = None
    capped = False
    pages = 0
    for page in range(1, max_pages + 1):
        url = (
            f"{GAMMA}/public-search?q={urllib.parse.quote(query)}"
            f"&limit_per_type=50&page={page}"
        )
        try:
            payload = _get(url)
        except Exception as exc:
            errors.append({"query": query, "page": page, "error": type(exc).__name__})
            break
        events = payload.get("events") or []
        found.extend(events)
        pagination = payload.get("pagination") or {}
        reported = pagination.get("totalResults", reported)
        pages = page
        if not pagination.get("hasMore") or not events:
            capped = False
            break
        if page == max_pages:
            capped = True
        time.sleep(0.12)
    return found, {"query": query, "pages": pages, "reported": reported, "capped": capped}


def _tag_pages(closed: bool, max_pages: int, errors: list) -> list[dict]:
    found = []
    offset = 0
    for _ in range(max_pages):
        url = (
            f"{GAMMA}/events?tag_id={HK_TAG}&closed={'true' if closed else 'false'}"
            f"&limit=20&offset={offset}"
        )
        try:
            rows = _get(url)
        except Exception as exc:
            errors.append({"tag_closed": closed, "offset": offset, "error": type(exc).__name__})
            break
        if not isinstance(rows, list) or not rows:
            break
        found.extend(rows)
        if len(rows) < 20:
            break
        offset += 20
        time.sleep(0.12)
    return found


def _clob_probe(events: list[dict]) -> dict:
    token = None
    for event in events:
        for market in event.get("markets") or []:
            tokens = _jsonish(market.get("clobTokenIds"))
            if tokens:
                token = str(tokens[0])
                break
        if token:
            break
    if not token:
        return {"ok": False, "error": "no_token"}
    try:
        payload = _get(f"{CLOB}/midpoint?token_id={urllib.parse.quote(token)}")
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": type(exc).__name__}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}
    return {"ok": True, "mid": payload.get("mid") if isinstance(payload, dict) else None}


def collect(previous: dict | None = None, *, max_search_pages: int = 20) -> dict:
    errors: list[dict] = []
    searches = []
    events: list[tuple[dict, str]] = []
    main, main_stat = _search("Hong Kong", max_search_pages, errors)
    searches.append(main_stat)
    events.extend((event, "search") for event in main)
    for query, pages in (("Hang Seng", 8), ("HKEX", 2), ("Hong Kong football", 2)):
        extra, stat = _search(query, pages, errors)
        searches.append(stat)
        events.extend((event, "search") for event in extra)
    for closed in (False, True):
        tagged = _tag_pages(closed, 8 if closed else 3, errors)
        events.extend((event, "tag") for event in tagged)
    clob = _clob_probe([event for event, _origin in events])
    merged: dict[str, dict] = {}
    event_ids = set()
    for event, origin in events:
        if event.get("id"):
            event_ids.add(str(event.get("id")))
        for row in normalise_event(event, origin):
            current = merged.get(row["id"])
            merged[row["id"]] = row if current is None else _prefer(current, row)
    markets = list(merged.values())
    attach_moves(markets, (previous or {}).get("markets"))
    markets.sort(key=lambda m: (-int(not m["closed"]), -(m.get("volume") or 0), m.get("question") or ""))
    stats = {
        "events_seen": len(event_ids),
        "markets_kept": len(markets),
        "hk_non_sport": sum(1 for m in markets if m["bucket"] == "hk_non_sport"),
        "hk_sport": sum(1 for m in markets if m["bucket"] == "hk_sport"),
        "open": sum(1 for m in markets if not m["closed"]),
        "closed": sum(1 for m in markets if m["closed"]),
        "by_relevance": {
            "tag": sum(1 for m in markets if m["relevance"] == "tag"),
            "title": sum(1 for m in markets if m["relevance"] == "title"),
            "description": sum(1 for m in markets if m["relevance"] == "description"),
        },
        "search_total_reported": main_stat.get("reported"),
        "searches": searches,
        "truncated": bool(main_stat.get("capped")),
        "supplemental_capped": [item["query"] for item in searches if item.get("capped")],
        "clob_probe": clob,
        "errors": errors,
        "note": (
            "用公開 Gamma 搜尋「Hong Kong」同 hong-kong 標籤，再加上恆生、港交所、香港足球幾個補充搜尋。"
            "中文關鍵字在這個搜尋接口回傳 0，所以收集以英文索引為主。"
            "這是可重複的收集，不是已核對的完整清單。"
            "沒有讀私人帳戶，亦沒有下單。"
        ),
    }
    return {
        "fetched_at_hkt": _now_label(),
        "stats": stats,
        "markets": markets,
    }
