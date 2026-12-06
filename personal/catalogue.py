"""Build the phase-1 snapshot from the repo's existing odds files.

Network collectors are optional caches. Missing caches stay visible as
empty sections with a reason; they are not filled with guessed prices.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from personal.backtest import run_backtest
from personal.changes import alerts_from, detect_changes
from personal.pools import coverage, pools_for_match
from personal.reports import day_report, grade_match, match_report
from personal.water import hil_comparison, side_label

HKT = timezone(timedelta(hours=8))

STATUS_ZH = {
    "PREEVENT": "未開賽",
    "FIRSTHALF": "上半場",
    "FIRSTHALFCOMPLETED": "中場",
    "SECONDHALF": "下半場",
    "FULLTIME": "完場",
    "FINISHED": "完場",
    "POSTPONED": "延期",
    "CANCELLED": "取消",
    "INTERRUPTED": "中斷",
    "ABANDONED": "腰斬",
    "KICKEDOFF": "已開賽",
    "MATCHVOIDED": "賽事作廢",
    "MATCHSUSPENDED": "暫停",
}

LIVE = {
    "FIRSTHALF",
    "FIRSTHALFCOMPLETED",
    "SECONDHALF",
    "KICKEDOFF",
    "INTERRUPTED",
    "MATCHSUSPENDED",
}


def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    naive = "Z" not in text and "+" not in text[10:]
    try:
        if naive and "T" in text:
            return datetime.fromisoformat(text).replace(tzinfo=HKT)
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(HKT)
    except ValueError:
        return None


def fmt_hkt(dt: datetime | None, *, assumed: bool = False) -> str | None:
    if dt is None:
        return None
    suffix = "（香港時間，按頁面時間解讀）" if assumed else "（香港時間）"
    return dt.strftime("%Y-%m-%d %H:%M:%S") + suffix


def fmt_ko(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    wd = "一二三四五六日"[dt.weekday()]
    return f"{dt.month}月{dt.day}日（週{wd}）{dt.strftime('%H:%M')}"


def _implied(home, draw, away):
    vals = []
    for value in (home, draw, away):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return [None, None, None]
        if number <= 0:
            return [None, None, None]
        vals.append(1.0 / number)
    total = sum(vals)
    return [round(v / total, 4) for v in vals]


def _assumed(value: str | None) -> bool:
    if not value:
        return False
    text = str(value)
    return "Z" not in text and "+" not in text[10:]


def build_match(raw: dict) -> dict:
    kick = parse_iso(raw.get("kickOff"))
    status = raw.get("status") or ""
    if status in ("FINISHED", "FULLTIME"):
        group = "完場"
    elif status in LIVE:
        group = "進行中"
    elif status == "PREEVENT":
        group = "未開賽"
    else:
        group = "其他"
    had_raw = raw.get("official_had") or {}
    hdc_raw = raw.get("official_hdc") or {}
    hil_raw = raw.get("official_hil") or {}
    overseas = raw.get("overseas") or {}
    basis = overseas.get("basis") or {}
    home_label = side_label(hdc_raw.get("water_home"), basis.get("home")) if basis else None
    away_label = side_label(hdc_raw.get("water_away"), basis.get("away")) if basis else None
    compared = bool(basis) and hdc_raw.get("water_home") is not None
    had_update = parse_iso(had_raw.get("updateAt"))
    hdc_update = parse_iso(hdc_raw.get("updateAt"))
    hil_update = parse_iso(hil_raw.get("updateAt"))
    os_raw = overseas.get("lastUpdatedTime") or overseas.get("last_updated")
    os_update = parse_iso(os_raw)
    time_notes = []
    if compared and hdc_update and os_update:
        gap = abs((hdc_update - os_update).total_seconds())
        if gap >= 60:
            time_notes.append("馬會更新時間與外圍報價時間不相同，下面並列，未當成同一刻。")
        else:
            time_notes.append("馬會更新與外圍報價時間相差少於一分鐘。")
    if compared and (hdc_raw.get("inplay") or status not in ("PREEVENT", "MATCHVOIDED")):
        time_notes.append("此場已開賽或非賽前盤：馬會數字為當下報價，外圍可能仍是開賽前最後一報。")
    flat = None
    line = hdc_raw.get("line_label")
    if line == "平手" and home_label and away_label:
        if home_label["label"] == "高水" and away_label["label"] != "高水":
            flat = "主"
        elif away_label["label"] == "高水" and home_label["label"] != "高水":
            flat = "客"
    books = overseas.get("books_same_line") or (overseas.get("consensus") or {}).get("books") or []
    slim_books = [
        {
            "book": b.get("book"),
            "line": b.get("line"),
            "home": b.get("home"),
            "away": b.get("away"),
        }
        for b in books[:16]
        if b.get("book")
    ]
    parsed_codes = set()
    if had_raw.get("decimal_home") is not None:
        parsed_codes.add(had_raw.get("oddsType") or "HAD")
    if hdc_raw.get("decimal_home") is not None:
        parsed_codes.add(hdc_raw.get("oddsType") or "HDC")
    if hil_raw.get("decimal_high") is not None:
        parsed_codes.add(hil_raw.get("oddsType") or "HIL")
    score = raw.get("score") or {}
    score_out = None
    if isinstance(score, dict) and score.get("homeScore") is not None:
        score_out = {"home": score.get("homeScore"), "away": score.get("awayScore")}
    hil = hil_comparison()
    match = {
        "id": raw.get("frontEndId"),
        "hkjc_id": raw.get("id"),
        "home": raw.get("home_ch"),
        "away": raw.get("away_ch"),
        "home_en": raw.get("home_en"),
        "away_en": raw.get("away_en"),
        "league": raw.get("league"),
        "league_en": raw.get("league_en"),
        "kickoff": kick.isoformat() if kick else raw.get("kickOff"),
        "kickoff_label": fmt_ko(kick),
        "date": kick.date().isoformat() if kick else None,
        "status": status,
        "status_zh": STATUS_ZH.get(status, status or "—"),
        "status_group": group,
        "score": score_out,
        "settled": bool(raw.get("settled")),
        "had": {
            "home": had_raw.get("decimal_home"),
            "draw": had_raw.get("decimal_draw"),
            "away": had_raw.get("decimal_away"),
            "probs": _implied(had_raw.get("decimal_home"), had_raw.get("decimal_draw"), had_raw.get("decimal_away")),
            "update_label": fmt_hkt(had_update),
            "inplay": bool(had_raw.get("inplay")),
        },
        "hdc": {
            "line": line,
            "condition": hdc_raw.get("condition_raw"),
            "home_decimal": hdc_raw.get("decimal_home"),
            "away_decimal": hdc_raw.get("decimal_away"),
            "home_water": hdc_raw.get("water_home"),
            "away_water": hdc_raw.get("water_away"),
            "update_label": fmt_hkt(hdc_update),
            "comparison": "有比較" if compared else "無比較",
            "basis_book": basis.get("book"),
            "basis_note": overseas.get("basis_note") or raw.get("market_basis"),
            "market_home": basis.get("home"),
            "market_away": basis.get("away"),
            "overseas_update_label": fmt_hkt(os_update, assumed=_assumed(os_raw)) if os_update else None,
            "time_notes": time_notes,
            "home": home_label,
            "away": away_label,
            "n_books": overseas.get("n_books") or 0,
            "books": slim_books,
            "flat_high_side": flat,
            "inplay": bool(hdc_raw.get("inplay")),
        },
        "hil": {
            "line": hil_raw.get("line_label"),
            "high": hil_raw.get("decimal_high"),
            "low": hil_raw.get("decimal_low"),
            "update_label": fmt_hkt(hil_update),
            "comparison": hil["comparison"],
            "note": hil["note"],
        },
        "pools": pools_for_match(raw.get("sellingPools") or [], parsed_codes),
        "notes": list(raw.get("notes") or []),
        "tipsme_url": overseas.get("url"),
        "has_odds": any((
            had_raw.get("decimal_home") is not None,
            hdc_raw.get("decimal_home") is not None,
            hil_raw.get("decimal_high") is not None,
        )),
    }
    grade, reason = grade_match(match)
    match["grade"] = grade
    match["grade_reason"] = reason
    return match


def _history_rows(payload) -> list[dict]:
    if isinstance(payload, dict):
        rows = payload.get("snapshots") or []
    else:
        rows = payload or []
    return [r for r in rows if isinstance(r, dict)]


def build_football(root: Path) -> dict[str, Any]:
    comparisons = load_json(root / "comparisons.json", [])
    if isinstance(comparisons, dict):
        comparisons = comparisons.get("matches") or comparisons.get("comparisons") or []
    meta_file = load_json(root / "fetch-meta.json", {})
    history = _history_rows(load_json(root / "odds_history.json", {}))
    matches = [build_match(raw) for raw in comparisons if raw.get("frontEndId")]
    matches.sort(key=lambda m: (m.get("kickoff") or "", m.get("id") or ""))
    changes = detect_changes(history)
    names = {m["id"]: m for m in matches}
    for change in changes:
        match = names.get(change["match_id"])
        if match:
            change["match"] = f"{match['home']} 對 {match['away']}"
            change["league"] = match.get("league")
    as_of_label = meta_file.get("finished_at_hkt") or meta_file.get("generated_at_hkt")
    as_of = None
    if as_of_label:
        core = as_of_label.split("（")[0].strip()
        try:
            as_of = datetime.strptime(core, "%Y-%m-%d %H:%M:%S").replace(tzinfo=HKT)
        except ValueError:
            as_of = None
    alerts = alerts_from(matches, changes, as_of)
    captures = sorted({r.get("captured_at") for r in history if r.get("captured_at")})
    for match in matches:
        mine = [c for c in changes if c["match_id"] == match["id"]]
        report = match_report(match, mine)
        match["report_text"] = report["text"]
        match["report_paragraphs"] = report["paragraphs"]
    dates = sorted({m["date"] for m in matches if m.get("date")})
    day_reports = {
        date: day_report(matches, date, as_of=as_of_label or "—")
        for date in dates
    }
    leagues = sorted({m.get("league") for m in matches if m.get("league")})
    return {
        "matches": matches,
        "changes": changes,
        "alerts": alerts,
        "day_reports": day_reports,
        "meta": {
            "as_of": as_of_label,
            "as_of_date": as_of.date().isoformat() if as_of else None,
            "timezone": "Asia/Hong_Kong",
            "n_matches": len(matches),
            "n_with_odds": sum(1 for m in matches if m.get("has_odds")),
            "n_compared": sum(1 for m in matches if m["hdc"]["comparison"] == "有比較"),
            "n_high": sum(
                1
                for m in matches
                for key in ("home", "away")
                if (m["hdc"].get(key) or {}).get("label") == "高水"
            ),
            "n_sweeps": len(captures),
            "history_first": captures[0] if captures else None,
            "history_last": captures[-1] if captures else None,
            "dates": dates,
            "leagues": leagues,
            "pool_coverage": coverage(matches),
            "sources": meta_file.get("sources") or {},
        },
    }


def _limits(football: dict, poly: dict, news: dict) -> list[dict]:
    return [
        {
            "id": "bet-types",
            "title": "全部盤種仍未核實",
            "detail": (
                "GraphQL 查詢沿用本庫已驗證的 HAD／HDC／HIL（及同批的 EHA／EDC／EHL）。"
                "sellingPools 裡的其餘代碼只是開售標記，波膽、入球者、半全場等尚未解析賠率。"
            ),
        },
        {
            "id": "season",
            "title": "未有完整球季歷史",
            "detail": (
                f"水位史由 {football['meta'].get('history_first') or '—'} 至 "
                f"{football['meta'].get('history_last') or '—'}，"
                f"共 {football['meta'].get('n_sweeps') or 0} 次輪詢。"
                "回測引擎可以跑，但不能代表 2025/26 全季。"
            ),
        },
        {
            "id": "ticks",
            "title": "不是逐口改水",
            "detail": (
                "官方 updateAt 往往停在某一刻。這裡的改水時間是兩次輪詢之間價格不同的時間，"
                "不是馬會內部逐口時鐘。個人站自動更新約每 30 分鐘一輪，GitHub 排程可能延遲，"
                "仍然不是逐口。"
            ),
        },
        {
            "id": "totals",
            "title": "入球大細無外圍比較",
            "detail": "公開 Tipsme 頁能穩定對上的是讓球。同一大細線沒有可用基準，頁面一律標無比較。",
        },
        {
            "id": "polymarket",
            "title": "預測市場不是完整清單",
            "detail": (poly.get("stats") or {}).get("note") or "尚未收集。",
        },
        {
            "id": "news",
            "title": "新聞只讀、未改線上流程",
            "detail": "來源參考體育新聞收集的公開頻道。原站 RSS 不通的，改經 Google News RSS，並在來源頁註明。",
        },
        {
            "id": "telegram",
            "title": "Telegram 未發送",
            "detail": "報告模組只組稿。目的地未確認，沒有 bot、webhook 或發送。",
        },
        {
            "id": "deploy",
            "title": "個人站與公開頁分開",
            "detail": (
                "公開 GitHub Pages 與名為 hkjc-odds-14day 的 live worker 維持原狀。"
                "個人分析走另一個 worker，密碼只放在 Cloudflare secret PERSONAL_SITE_PASSWORD。"
                "分析資料在個人 KV，未登入讀不到。這個分支不合入 main，避免 Pages 把快照公開。"
            ),
        },
    ]


def build_snapshot(root: Path) -> dict[str, Any]:
    root = Path(root)
    football = build_football(root)
    poly = load_json(root / "personal" / "data" / "polymarket.json", {"markets": [], "stats": {"note": "尚未收集。可執行 python3 -m personal build --network"}})
    news = load_json(root / "personal" / "data" / "news.json", {"items": [], "sources": [], "stats": {"note": "尚未收集。"}})
    backtest = run_backtest(football["matches"])
    captures = [football["meta"].get("history_first"), football["meta"].get("history_last")]
    backtest["history_first"] = captures[0]
    backtest["history_last"] = captures[1]
    now = datetime.now(HKT)
    return {
        "generated_at_hkt": now.strftime("%Y-%m-%d %H:%M:%S") + "（香港時間）",
        "timezone": "Asia/Hong_Kong",
        "football": football,
        "polymarket": {
            "markets": poly.get("markets") or [],
            "stats": poly.get("stats") or {},
            "fetched_at_hkt": poly.get("fetched_at_hkt"),
        },
        "news": {
            "items": news.get("items") or [],
            "sources": news.get("sources") or [],
            "fetched_at_hkt": news.get("fetched_at_hkt"),
        },
        "backtest": backtest,
        "limits": _limits(football, poly, news),
        "schedule": {
            "enabled": False,
            "cadence": "本機這次啟動不會自己輪詢。獨立 GitHub Action 約每 30 分鐘把公開來源寫入個人 KV，不是逐口。",
            "existing_public_job": "每日公開頁 workflow 未改，亦未接上這個個人站。",
            "telegram": "只組稿，不發送。",
        },
    }
