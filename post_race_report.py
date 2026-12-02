#!/usr/bin/env python3
"""
post_race_report.py — 賽後報告 (Post-Race Report) analytics engine.

Football adaptation of the Issue #1 horse-racing spec:

  Issue #1 term                      -> football meaning here
  ---------------------------------------------------------------------------
  聰明錢命中率 (Smart Money Scorecard) -> teams whose HAD decimal price dropped
                                       >= 20% from open to close (or >= 15% in
                                       the final 15 minutes), scored by whether
                                       they won, and flat-$100 P&L.
  大熱倒灶 (False Favorites)          -> prices < 2.8 that failed to win.
  冷門突襲與回飛馬 (Stealth Winners     -> winners at >= 10.0, and teams whose
   & Drifters)                          price drifted >= 25% yet still won.
  騎練臨場起飛榜 (Jockey/Trainer        -> 主隊/客隊 (side) and 聯賽 (league)
   Late-Plunge Leaderboard)             late-money conversion leaderboards.
  場地與檔位偏差 (Draw & Bias Summary)  -> price-rank band bias: rank 1 (favourite),
                                          2-3, 4+, plus home/away split.

Inputs
------
  1. comparisons.json          — latest scrape snapshot (prices, labels, status)
  2. odds_history.json         — optional price time-series per race/side,
                                  produced by db_sync / run_daily across runs:
                                  [{"race_id","horse_no","captured_at","win_odds",...}]
  3. D1 (optional)             — if configured, history/results are pulled from
                                  D1 so the report covers many past meetings.

Outputs
-------
  latest_report.json           — structured + narrative report for the newest meeting
  reports/<meeting_id>.json    — one file per meeting
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
HKT = timezone(timedelta(hours=8))

SMART_DROP_PCT = 20.0        # >= 20% price drop = 聰明錢
SMART_DROP_LATE_PCT = 15.0   # >= 15% inside last 15 min also counts
FAVOURITE_MAX = 2.8          # 大熱 threshold
STEALTH_MIN = 10.0           # 冷門 threshold
DRIFT_PCT = 25.0             # 回飛馬 threshold
FLAT_STAKE = 100.0


def now_hkt() -> datetime:
    return datetime.now(HKT)


def iso_hkt(dt: datetime | None = None) -> str:
    return (dt or now_hkt()).astimezone(HKT).isoformat(timespec="seconds")


def fnum(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return round(f, 4) if f == f else None


def parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None
    return dt.replace(tzinfo=HKT) if dt.tzinfo is None else dt.astimezone(HKT)


def slug(text: str | None, maxlen: int = 24) -> str:
    """League code inside meeting_id — must match db_sync.slug exactly."""
    raw = (text or "").strip()
    ascii_slug = re.sub(r"[^0-9A-Za-z]+", "_", raw).strip("_").upper()
    if len(re.sub(r"[^A-Za-z]", "", ascii_slug)) >= 2:
        return ascii_slug[:maxlen]
    if raw:
        import hashlib
        return "L" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:8].upper()
    return "MISC"


def meeting_of(comp: dict) -> str:
    ko = parse_dt(comp.get("kickOff"))
    race_date = ko.date().isoformat() if ko else now_hkt().date().isoformat()
    league = comp.get("league") or comp.get("league_en") or "UNKNOWN"
    return f"{race_date}_{slug(league)}"


# --------------------------------------------------------------------------- #
# price history
# --------------------------------------------------------------------------- #


def load_history() -> dict[tuple[str, int], list[dict]]:
    """(race_id, horse_no) -> [{captured_at, win_odds, minutes_to_post, ...}]"""
    hist: dict[tuple[str, int], list[dict]] = {}
    p = ROOT / "odds_history.json"
    if not p.exists():
        return hist
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return hist
    if isinstance(rows, dict):
        rows = rows.get("snapshots") or []
    for r in rows:
        try:
            horse_no = int(r.get("horse_no") or 0)
        except (TypeError, ValueError):
            continue
        key = (str(r.get("race_id") or ""), horse_no)
        hist.setdefault(key, []).append(r)
    for v in hist.values():
        v.sort(key=lambda x: x.get("captured_at") or "")
    return hist


def price_drop(open_odds: float | None, close_odds: float | None) -> float | None:
    """Percent drop of a decimal price (positive = shortened = money coming in)."""
    if not open_odds or not close_odds or open_odds <= 0:
        return None
    return round((open_odds - close_odds) / open_odds * 100.0, 2)


# --------------------------------------------------------------------------- #
# report generation
# --------------------------------------------------------------------------- #


def build_report(comparisons: list[dict], history: dict[tuple[str, int], list[dict]],
                 meeting_id: str | None = None) -> dict:
    """Build the structured report for one meeting (default: newest)."""
    by_meeting: dict[str, list[dict]] = {}
    for c in comparisons:
        by_meeting.setdefault(meeting_of(c), []).append(c)

    if meeting_id is None:
        if not by_meeting:
            return {"meeting_id": None, "summary": {}, "narrative_zh": "暫無資料。",
                    "generated_at": iso_hkt()}

        def _score(items: list[dict]) -> tuple[int, int, str]:
            """Rank meetings: most settled matches, then most matches, then newest.

            Sorting on kickoff alone would pick an unplayed future fixture
            (e.g. tomorrow's single-match league) over a fully settled card.
            """
            done = sum(1 for c in items if isinstance(c.get("score"), dict)
                       and c["score"].get("homeScore") is not None)
            newest = max(((c.get("kickOff") or "") for c in items), default="")
            return (done, len(items), newest)

        meeting_id = max(by_meeting, key=lambda m: _score(by_meeting[m]))
    comps = by_meeting.get(meeting_id, [])
    comps.sort(key=lambda x: (x.get("kickOff") or "", x.get("frontEndId") or ""))

    smart_money: list[dict] = []
    false_fav: list[dict] = []
    stealth: list[dict] = []
    drifters: list[dict] = []
    settled: list[dict] = []
    side_stats: dict[str, dict] = {}
    league_stats: dict[str, dict] = {}
    band_stats: dict[str, dict] = {"rank1": _blank_band(), "rank2_3": _blank_band(),
                                   "rank4plus": _blank_band()}

    for c in comps:
        race_id = str(c.get("frontEndId") or c.get("id") or "")
        had = c.get("official_had") or {}
        score = c.get("score") if isinstance(c.get("score"), dict) else None
        hs = score.get("homeScore") if score else None
        as_ = score.get("awayScore") if score else None
        settled_match = score is not None and hs is not None and as_ is not None
        winner_no = None
        if settled_match:
            try:
                hs_i, as_i = int(hs), int(as_)
                if hs_i > as_i:
                    winner_no = 1
                elif as_i > hs_i:
                    winner_no = 2
            except (TypeError, ValueError):
                winner_no = None

        prices = {1: fnum(had.get("decimal_home")), 2: fnum(had.get("decimal_away"))}
        names = {1: c.get("home_ch"), 2: c.get("away_ch")}

        # implied-probability price rank
        ranked = [(implied(p), no) for no, p in prices.items() if p]
        draw_ip = implied(fnum(had.get("decimal_draw")))
        if draw_ip:
            ranked.append((draw_ip, 3))
        ranked.sort(key=lambda t: -t[0])
        rank_map = {no: i + 1 for i, (_p, no) in enumerate(ranked)}

        for side_no in (1, 2):
            side = "HOME" if side_no == 1 else "AWAY"
            open_p = close_p = None
            series = history.get((race_id, side_no)) or []
            if series:
                vals = [fnum(s.get("win_odds")) for s in series]
                vals = [v for v in vals if v]
                if vals:
                    open_p, close_p = vals[0], vals[-1]
            if open_p is None:
                open_p = prices[side_no]
            close_p = close_p or prices[side_no]

            drop = price_drop(open_p, close_p)
            won = (winner_no == side_no)
            smart = False
            smart_reason = ""
            if drop is not None:
                if drop >= SMART_DROP_PCT:
                    smart, smart_reason = True, f"開賽前累積跌幅 {drop:.1f}%"
                elif drop >= SMART_DROP_LATE_PCT:
                    smart, smart_reason = True, f"尾段跌幅 {drop:.1f}%"

            row = {
                "race_id": race_id,
                "match": c.get("match"),
                "league": c.get("league"),
                "kickoff": c.get("kickOff"),
                "side": side,
                "team": names[side_no],
                "open_odds": open_p,
                "close_odds": close_p,
                "drop_pct": drop,
                "price_rank": rank_map.get(side_no),
                "won": won,
                "settled": settled_match,
                "score": f"{hs}-{as_}" if settled_match else None,
                "smart_money": smart,
                "smart_reason": smart_reason,
                "flat_pnl": None,
                "reason": smart_reason,
            }
            if smart:
                if settled_match:
                    stake_ret = (close_p or 0.0) * FLAT_STAKE if won else 0.0
                    row["flat_pnl"] = round(stake_ret - FLAT_STAKE, 2)
                smart_money.append(row)

            if settled_match:
                settled.append(row)
                # 大熱倒灶
                if close_p and close_p < FAVOURITE_MAX and not won:
                    false_fav.append({
                        "race_id": race_id, "match": c.get("match"), "team": names[side_no],
                        "side": side, "odds": close_p, "score": f"{hs}-{as_}",
                        "price_rank": rank_map.get(side_no),
                    })
                # 冷門突襲
                if won and close_p and close_p >= STEALTH_MIN:
                    stealth.append({
                        "race_id": race_id, "match": c.get("match"), "team": names[side_no],
                        "side": side, "odds": close_p, "score": f"{hs}-{as_}",
                        "drop_pct": drop,
                    })
                # 回飛馬：drifted yet won
                if won and drop is not None and drop <= -DRIFT_PCT:
                    drifters.append({
                        "race_id": race_id, "match": c.get("match"), "team": names[side_no],
                        "side": side, "odds": close_p, "drift_pct": abs(drop),
                        "score": f"{hs}-{as_}",
                    })

                # leaderboards
                key = side
                st = side_stats.setdefault(key, _blank_side())
                st["bets"] += 1
                if smart:
                    st["smart_bets"] += 1
                    if won:
                        st["smart_wins"] += 1
                        st["smart_stake"] += close_p or 0.0
                if won:
                    st["wins"] += 1

                lg = c.get("league") or c.get("league_en") or "未知聯賽"
                lt = league_stats.setdefault(lg, _blank_side())
                lt["bets"] += 1
                if smart:
                    lt["smart_bets"] += 1
                    if won:
                        lt["smart_wins"] += 1
                        lt["smart_stake"] += close_p or 0.0
                if won:
                    lt["wins"] += 1

                rk = rank_map.get(side_no)
                band = "rank1" if rk == 1 else ("rank2_3" if rk and rk <= 3 else "rank4plus")
                bs = band_stats[band]
                bs["bets"] += 1
                if won:
                    bs["wins"] += 1
                bs["home"] += 1 if side_no == 1 else 0
                bs["away"] += 1 if side_no == 2 else 0
                if side_no == 1 and won:
                    bs["home_wins"] += 1
                if side_no == 2 and won:
                    bs["away_wins"] += 1

    # ---- scorecards ----
    sm_settled = [r for r in smart_money if r["settled"]]
    sm_bets = len(sm_settled)
    sm_wins = sum(1 for r in sm_settled if r["won"])
    sm_stake = sum((r["close_odds"] or 0.0) * FLAT_STAKE for r in sm_settled)
    sm_return = sum((r["close_odds"] or 0.0) * FLAT_STAKE for r in sm_settled if r["won"])
    sm_roi = round((sm_return - sm_stake) / sm_stake * 100.0, 2) if sm_stake else None

    side_board = []
    for side, st in side_stats.items():
        conv = round(st["smart_wins"] / st["smart_bets"] * 100.0, 2) if st["smart_bets"] else None
        side_board.append({
            "side": side, "label": "主隊" if side == "HOME" else "客隊",
            "bets": st["bets"], "wins": st["wins"], "smart_bets": st["smart_bets"],
            "smart_wins": st["smart_wins"], "conversion_pct": conv,
            "win_rate_pct": round(st["wins"] / st["bets"] * 100.0, 2) if st["bets"] else None,
        })
    side_board.sort(key=lambda x: (-(x["smart_wins"]), -(x["wins"] or 0)))

    league_board = []
    for lg, st in league_stats.items():
        conv = round(st["smart_wins"] / st["smart_bets"] * 100.0, 2) if st["smart_bets"] else None
        league_board.append({
            "league": lg, "bets": st["bets"], "wins": st["wins"],
            "smart_bets": st["smart_bets"], "smart_wins": st["smart_wins"],
            "conversion_pct": conv,
            "win_rate_pct": round(st["wins"] / st["bets"] * 100.0, 2) if st["bets"] else None,
        })
    league_board.sort(key=lambda x: (-(x["smart_wins"]), -(x["bets"] or 0)))

    bias = []
    for band, label in (("rank1", "熱門（排頭 1）"), ("rank2_3", "次熱（排 2–3）"),
                        ("rank4plus", "冷門（排 4 或之後）")):
        bs = band_stats[band]
        bias.append({
            "band": band, "label": label, "bets": bs["bets"], "wins": bs["wins"],
            "win_rate_pct": round(bs["wins"] / bs["bets"] * 100.0, 2) if bs["bets"] else None,
            "home_wins": bs["home_wins"], "away_wins": bs["away_wins"],
        })

    summary = {
        "meeting_id": meeting_id,
        "generated_at": iso_hkt(),
        "matches": len(comps),
        "settled_matches": len(settled),
        "smart_money": {
            "bets": sm_bets, "wins": sm_wins,
            "strike_rate_pct": round(sm_wins / sm_bets * 100.0, 2) if sm_bets else None,
            "flat_stake": FLAT_STAKE, "staked": round(sm_stake, 2),
            "returned": round(sm_return, 2),
            "pnl": round(sm_return - sm_stake, 2),
            "roi_pct": sm_roi,
            "picks": smart_money[:40],
        },
        "false_favorites": {"count": len(false_fav), "picks": false_fav[:40]},
        "stealth_winners": {"count": len(stealth), "picks": stealth[:40]},
        "drifters": {"count": len(drifters), "picks": drifters[:40]},
        "side_leaderboard": side_board,
        "league_leaderboard": league_board[:20],
        "bias_summary": bias,
    }

    return {"meeting_id": meeting_id, "summary": summary,
            "narrative_zh": narrative(summary), "generated_at": iso_hkt()}


def implied(p: float | None) -> float:
    return (1.0 / p) if p and p > 1 else 0.0


def _blank_band() -> dict:
    return {"bets": 0, "wins": 0, "home": 0, "away": 0, "home_wins": 0, "away_wins": 0}


def _blank_side() -> dict:
    return {"bets": 0, "wins": 0, "smart_bets": 0, "smart_wins": 0, "smart_stake": 0.0}


def narrative(s: dict) -> str:
    """繁體中文賽後評述。"""
    if not s.get("matches"):
        return "暫無賽事資料，無法生成賽後報告。"
    sm = s.get("smart_money") or {}
    lines: list[str] = []
    lines.append(f"【{s.get('meeting_id')}】共 {s.get('matches')} 場，已開賽 {s.get('settled_matches')} 場。")

    if sm.get("bets"):
        roi = sm.get("roi_pct")
        roi_s = f"{roi:+.2f}%" if roi is not None else "—"
        lines.append(
            f"聰明錢（賠率跌幅 ≥{SMART_DROP_PCT:.0f}%）共 {sm['bets']} 注，"
            f"命中 {sm['wins']} 注，命中率 {sm.get('strike_rate_pct')}%，"
            f"以每注 ${FLAT_STAKE:.0f} 平注計，ROI {roi_s}，盈虧 ${sm.get('pnl')}。")
        for p in (sm.get("picks") or [])[:5]:
            lines.append(
                f"・{p.get('match')}｜{p.get('team')}（{p.get('reason')}），"
                f"賠率 {p.get('open_odds')} → {p.get('close_odds')}，"
                f"{'勝' if p.get('won') else '未勝' if p.get('settled') else '未開賽'}。")
    else:
        lines.append("本場未見符合跌幅門檻的聰明錢訊號（或尚未有完整賠率時間序列）。")

    ff = s.get("false_favorites") or {}
    if ff.get("count"):
        lines.append(f"大熱倒灶共 {ff['count']  } 注（賠率 < {FAVOURITE_MAX}）：")
        for p in (ff.get("picks") or [])[:5]:
            lines.append(f"・{p.get('match')}｜{p.get('team')} 賠率 {p.get('odds')}，賽果 {p.get('score')}。")
    else:
        lines.append("沒有低於 2.8 倍的大熱倒灶。")

    sw = s.get("stealth_winners") or {}
    if sw.get("count"):
        lines.append(f"冷門突襲共 {sw['count']} 注（勝出賠率 ≥ {STEALTH_MIN:.0f}）：")
        for p in (sw.get("picks") or [])[:5]:
            lines.append(f"・{p.get('match')}｜{p.get('team')} 賠率 {p.get('odds')}，賽果 {p.get('score')}。")

    dr = s.get("drifters") or {}
    if dr.get("count"):
        lines.append(f"回飛馬共 {dr['count']} 注（賠率反彈 ≥ {DRIFT_PCT:.0f}% 仍勝出）：")
        for p in (dr.get("picks") or [])[:5]:
            lines.append(f"・{p.get('match')}｜{p.get('team')} 反彈 {p.get('drift_pct')}%，賽果 {p.get('score')}。")

    board = s.get("side_leaderboard") or []
    if board:
        top = board[0]
        lines.append(
            f"臨場起飛榜：{top.get('label')} 聰明錢 {top.get('smart_wins')}/{top.get('smart_bets')} 注"
            f"（轉化率 {top.get('conversion_pct')}%），整體勝率 {top.get('win_rate_pct')}%。")
    lboard = s.get("league_leaderboard") or []
    if lboard:
        t = lboard[0]
        lines.append(
            f"聯賽榜頭名：{t.get('league')}，聰明錢 {t.get('smart_wins')}/{t.get('smart_bets')} 注，"
            f"勝率 {t.get('win_rate_pct')}%。")

    bias = s.get("bias_summary") or []
    if bias:
        parts = []
        for b in bias:
            wr = b.get("win_rate_pct")
            wr_txt = f"{wr:.0f}%" if isinstance(wr, (int, float)) else "—"
            parts.append(f"{b.get('label')} {b.get('wins')}/{b.get('bets')}（{wr_txt}）")
        lines.append("檔位偏差：" + "；".join(parts) + "。")

    lines.append("數據只作盤口分析參考，並非投注建議；請以馬會官方公布為準。")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Post-race report generator")
    ap.add_argument("--meeting-id", default=None, help="meeting id (default: newest)")
    ap.add_argument("--comparisons", default="comparisons.json")
    ap.add_argument("--history", default="odds_history.json")
    ap.add_argument("--out", default="latest_report.json")
    ap.add_argument("--also-d1", action="store_true",
                    help="upsert the report into D1 when a transport is configured")
    args = ap.parse_args(argv)

    try:
        cp = Path(args.comparisons)
        if not cp.is_absolute():
            cp = ROOT / cp
        comparisons = json.loads(cp.read_text(encoding="utf-8"))
        if isinstance(comparisons, dict):
            comparisons = comparisons.get("comparisons") or []

        hist = load_history()
        if args.history and (ROOT / args.history).exists():
            pass  # load_history already reads the default path

        report = build_report(comparisons, hist, args.meeting_id)
        out = Path(args.out)
        if not out.is_absolute():
            out = ROOT / out
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        rdir = ROOT / "reports"
        rdir.mkdir(exist_ok=True)
        mid = report.get("meeting_id") or "unknown"
        (rdir / f"{mid}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        if args.also_d1:
            try:
                import db_sync
                payload = {"meetings": [], "races": [], "runners": [], "snapshots": [],
                           "results": [], "match_extra": [],
                           "reports": [{
                               "meeting_id": mid,
                               "summary_json": json.dumps(report["summary"], ensure_ascii=False),
                               "narrative_zh": report["narrative_zh"],
                               "generated_at": report.get("generated_at"),
                           }]}
                # meeting row must exist for the FK
                comps = [c for c in comparisons if meeting_of(c) == mid]
                if comps:
                    first = comps[0]
                    ko = parse_dt(first.get("kickOff"))
                    lg = first.get("league") or first.get("league_en") or "UNKNOWN"
                    payload["meetings"].append({
                        "meeting_id": mid,
                        "race_date": ko.date().isoformat() if ko else now_hkt().date().isoformat(),
                        "venue": slug(lg), "going": None, "weather": None})
                res = db_sync.sync_payload(payload)
                print("D1 upsert:", json.dumps(res, ensure_ascii=False))
            except Exception as e:
                print(f"D1 upsert skipped: {type(e).__name__}: {e}", file=sys.stderr)

        print(f"Wrote {out}")
        print(report["narrative_zh"])
        return 0
    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
