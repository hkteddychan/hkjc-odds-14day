"""Rule-based private desk. It reads the local snapshot only.

There is no external model call and no paid API. Answers cite ids from
the snapshot and say when the question is outside that table.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from personal.reports import DISCLAIMER

HELP = (
    "我可以答：高水、低水、今日或聽日場次、某個聯賽、未解析盤種、"
    "回測覆蓋、香港預測市場、新聞標題。問法直接用中文就得。"
    "這是規則整理，不是模型推斷，也不是投注建議。"
)


def answer(question: str, snapshot: dict) -> dict:
    q = (question or "").strip()
    if not q:
        return {"text": HELP, "citations": []}
    football = snapshot.get("football") or {}
    matches = football.get("matches") or []
    meta = football.get("meta") or {}
    citations: list[str] = []
    lowered = q.lower()

    if any(word in q for word in ("盤種", "未解析", "波膽", "全部盤")):
        coverage = meta.get("pool_coverage") or []
        named = [c for c in coverage if c.get("state") == "未解析"]
        raw = [c for c in coverage if c.get("state") == "只見代碼"]
        parsed = [c for c in coverage if c.get("state") == "已解析"]
        text = (
            "已解析價格的只有 "
            + "、".join(f"{c.get('name') or c['code']}" for c in parsed)
            + "。"
            "需求點名但未解析："
            + ("、".join(f"{c.get('name')}（{c['count']} 場）" for c in named) or "這次快照未見")
            + f"。另外 {len(raw)} 個代碼只見到開售標記，GraphQL 查詢尚未核實。"
            "不能把未解析盤種當成已完成。"
        )
        return _done(text, citations)

    if "回測" in q or "球季" in q:
        bt = snapshot.get("backtest") or {}
        text = (
            f"回測引擎已跑（{bt.get('engine') or '—'}）。"
            f"球季窗口 {((bt.get('season') or {}).get('label') or '—')}，"
            f"已完場輸入 {bt.get('n_settled_inputs', 0)}，高水注項 {bt.get('n_picks', 0)}，"
            f"盈虧 {bt.get('pnl', 0)}。"
            f"{(bt.get('season') or {}).get('coverage') or ''}"
        )
        return _done(text, citations)

    if any(word in lowered for word in ("polymarket", "預測市場", "香港盤")) or "香港" in q and "新聞" not in q and not _looks_like_fixture_question(q):
        if any(word in q for word in ("預測", "Polymarket", "polymarket", "氣溫", "特首")):
            markets = (snapshot.get("polymarket") or {}).get("markets") or []
            open_hk = [
                m for m in markets
                if m.get("bucket") == "hk_non_sport" and not m.get("closed") and m.get("relevance") != "description"
            ]
            open_hk.sort(key=lambda m: -(m.get("volume") or 0))
            lines = []
            for m in open_hk[:6]:
                citations.append(str(m.get("id")))
                price = ""
                if m.get("outcomes"):
                    top = max(m["outcomes"], key=lambda o: o.get("price") or 0)
                    price = f"{top.get('name')} {round((top.get('price') or 0) * 100)}%"
                lines.append(f"－ {m.get('question')}（{price}，成交 {m.get('volume') or 0:.0f}）")
            stats = (snapshot.get("polymarket") or {}).get("stats") or {}
            text = (
                f"已收集香港非體育市場 {stats.get('hk_non_sport', 0)} 個"
                f"（未結束而標題相關的列在下面）。"
                f"搜尋回報約 {stats.get('search_total_reported') or '—'} 個事件，這不是完整清單的保證。\n"
                + ("\n".join(lines) if lines else "未有未結束的標題級市場。")
            )
            return _done(text, citations)

    if "新聞" in q:
        items = (snapshot.get("news") or {}).get("items") or []
        lines = [f"－ {it.get('source')}：{it.get('title')}" for it in items[:6]]
        text = "最新標題（只讀來源，未改任何線上流程）：\n" + ("\n".join(lines) if lines else "這次未收到新聞。")
        return _done(text, citations)

    chosen = matches
    as_of = _parse_as_of(meta.get("as_of"))
    if any(word in q for word in ("聽日", "明日", "明天")) and as_of:
        day = (as_of + timedelta(days=1)).date().isoformat()
        chosen = [m for m in chosen if m.get("date") == day]
    elif "今日" in q and as_of:
        day = as_of.date().isoformat()
        chosen = [m for m in chosen if m.get("date") == day]

    aliases = {
        "英超": "英格蘭超級聯賽",
        "英冠": "英格蘭冠軍聯賽",
        "西甲": "西班牙甲組聯賽",
        "意甲": "意大利甲組聯賽",
        "德甲": "德國甲組聯賽",
        "法甲": "法國甲組聯賽",
        "荷甲": "荷蘭甲組聯賽",
    }
    for short, full in aliases.items():
        if short in q:
            q = q.replace(short, full)
    leagues = sorted({m.get("league") for m in matches if m.get("league")}, key=len, reverse=True)
    for league in leagues:
        if league and league in q:
            chosen = [m for m in chosen if m.get("league") == league]
            break
    else:
        found_name = False
        for m in matches:
            for name in (m.get("home"), m.get("away")):
                if name and len(name) >= 2 and name in q:
                    chosen = [x for x in chosen if x.get("home") == name or x.get("away") == name]
                    found_name = True
                    break
            if found_name:
                break

    want = None
    if "高水" in q:
        want = "高水"
    elif "低水" in q:
        want = "低水"
    elif "近水" in q:
        want = "近水"
    if want:
        picked = []
        for m in chosen:
            hdc = m.get("hdc") or {}
            for side, key in (("主", "home"), ("客", "away")):
                label = hdc.get(key) or {}
                if label.get("label") == want:
                    picked.append((m, side, label))
        lines = []
        for m, side, label in picked[:12]:
            citations.append(m["id"])
            lines.append(
                f"－ {m['id']} {m['home']} 對 {m['away']} {hdc_line(m)} "
                f"{side}隊 {label.get('diff'):+.2f}（{m.get('kickoff_label') or ''}）"
            )
        text = f"符合{want}的場次 {len(picked)}。" + ("\n" + "\n".join(lines) if lines else " 快照裡未見。")
        return _done(text, citations)

    if chosen is not matches or any(word in q for word in ("今日", "聽日", "聯賽", "場")):
        lines = []
        for m in chosen[:12]:
            citations.append(m["id"])
            hdc = m.get("hdc") or {}
            mark = ""
            home = (hdc.get("home") or {}).get("label")
            away = (hdc.get("away") or {}).get("label")
            if home or away:
                mark = f" 主{home or '—'}／客{away or '—'}"
            lines.append(f"－ {m['id']} {m['kickoff_label']} {m['home']} 對 {m['away']}{mark}")
        text = f"場次 {len(chosen)}。\n" + ("\n".join(lines) if lines else "未見符合的場次。")
        return _done(text, citations)

    return _done(HELP, citations)


def hdc_line(match: dict) -> str:
    return (match.get("hdc") or {}).get("line") or ""


def _looks_like_fixture_question(q: str) -> bool:
    return any(word in q for word in ("高水", "低水", "場", "聯賽", "英超", "讓球"))


def _parse_as_of(value: str | None) -> datetime | None:
    if not value:
        return None
    core = value.split("（")[0].strip()
    try:
        return datetime.strptime(core, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _done(text: str, citations: list[str]) -> dict:
    if DISCLAIMER not in text:
        text = text.rstrip() + "\n" + DISCLAIMER
    return {"text": text, "citations": citations}
