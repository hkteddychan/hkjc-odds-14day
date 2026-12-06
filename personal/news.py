"""Read-only sports headlines.

Sources follow the public outlets named in the phase-1 brief. Direct RSS
is used where it answers. Where the outlet's own feed is missing or
forbidden, the item is taken from a Google News RSS search and labelled
as such. Nothing here writes to n8n or to a social account.
"""
from __future__ import annotations

import hashlib
import json
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

HKT = timezone(timedelta(hours=8))
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)


def _gnews(query: str) -> str:
    return (
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote(query)
        + "&hl=zh-HK&gl=HK&ceid=HK:zh-Hant"
    )


SOURCES = [
    {
        "id": "rthk",
        "name": "香港電台體育",
        "via": "直接 RSS",
        "url": "https://rthk.hk/rthk/news/rss/c_expressnews_csport.xml",
    },
    {
        "id": "oncc",
        "name": "東方日報體育",
        "via": "直接 RSS",
        "url": "https://orientaldaily.on.cc/rss/sport.xml",
    },
    {
        "id": "cable",
        "name": "有線新聞（體育）",
        "via": "Google News RSS（站內綜合 feed 不是體育專線）",
        "url": _gnews("體育 site:i-cable.com"),
    },
    {
        "id": "mingpao",
        "name": "明報",
        "via": "Google News RSS",
        "url": _gnews("足球 site:news.mingpao.com"),
    },
    {
        "id": "hk01",
        "name": "香港01",
        "via": "Google News RSS（原站 RSS 今次未接通）",
        "url": _gnews("體育 site:hk01.com"),
    },
    {
        "id": "cr881",
        "name": "商業電台",
        "via": "Google News RSS（原站 RSS 今次未接通）",
        "url": _gnews("體育 site:881903.com"),
    },
    {
        "id": "sportsroad",
        "name": "SportsRoad",
        "via": "Google News RSS（原站 feed 回 403）",
        "url": _gnews("足球 site:sportsroad.hk"),
    },
]


def _now_label() -> str:
    return datetime.now(HKT).strftime("%Y-%m-%d %H:%M:%S") + "（香港時間）"


def _text(node) -> str:
    return (node.text or "").strip() if node is not None else ""


def parse_rss(xml_bytes: bytes, source: dict, limit: int = 12) -> list[dict]:
    root = ET.fromstring(xml_bytes)
    items = []
    for node in root.findall(".//item")[:limit]:
        title = _text(node.find("title"))
        link = _text(node.find("link"))
        if not title:
            continue
        published = _text(node.find("pubDate"))
        label = published
        try:
            dt = parsedate_to_datetime(published)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=HKT)
            label = dt.astimezone(HKT).strftime("%Y-%m-%d %H:%M") + "（香港時間）"
        except (TypeError, ValueError, IndexError):
            pass
        digest = hashlib.sha256(f"{source['id']}|{link}|{title}".encode()).hexdigest()[:16]
        items.append({
            "id": digest,
            "source_id": source["id"],
            "source": source["name"],
            "via": source.get("via"),
            "title": title,
            "url": link,
            "published": label,
        })
    return items


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read()


def collect(sources: list[dict] | None = None) -> dict:
    rows = []
    health = []
    for source in sources or SOURCES:
        try:
            payload = _fetch(source["url"])
            items = parse_rss(payload, source)
            rows.extend(items)
            health.append({
                "id": source["id"],
                "name": source["name"],
                "via": source.get("via"),
                "ok": True,
                "count": len(items),
                "error": None,
            })
        except Exception as exc:
            health.append({
                "id": source["id"],
                "name": source["name"],
                "via": source.get("via"),
                "ok": False,
                "count": 0,
                "error": type(exc).__name__,
            })
    seen = set()
    unique = []
    for item in rows:
        key = (item["source_id"], item["title"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return {
        "fetched_at_hkt": _now_label(),
        "sources": health,
        "items": unique,
        "stats": {
            "ok": sum(1 for row in health if row["ok"]),
            "failed": sum(1 for row in health if not row["ok"]),
            "items": len(unique),
            "note": "只讀公開 RSS。沒有改、停或覆寫任何線上新聞流程。",
        },
    }


def dumps(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)
