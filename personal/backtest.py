"""One-season handicap backtest skeleton that actually runs.

Settlement uses the HKJC condition parts (home perspective). Split lines
are half-stake. Only the high-water side of the same handicap is staked,
flat. Totals are excluded.

The live archive starts on 2026-12-02 and does not contain a full season.
The engine still runs on whatever settled rows it is given; a small or
empty result is reported as coverage, not hidden.
"""
from __future__ import annotations

import re
from typing import Any

STAKE = 100.0
SEASON = {
    "id": "2025-26",
    "label": "2025/26 球季",
    "start": "2025-08-01",
    "end": "2026-05-31",
}


def condition_parts(raw: str | None) -> list[float] | None:
    if raw is None or str(raw).strip() == "":
        return None
    try:
        parts = [float(x) for x in re.split(r"[/,]", str(raw)) if str(x).strip()]
    except ValueError:
        return None
    return parts or None


def settle_units(parts: list[float], home_score: int, away_score: int, side: str) -> float:
    """Return stake units from the chosen side: 1, 0.5, 0, -0.5, -1."""
    margin = int(home_score) - int(away_score)
    outcomes = []
    for part in parts:
        adj = margin + part
        if side == "客":
            adj = -adj
        if adj > 0:
            outcomes.append(1)
        elif adj < 0:
            outcomes.append(-1)
        else:
            outcomes.append(0)
    return sum(outcomes) / len(outcomes)


def profit_for(units: float, water: float, stake: float = STAKE) -> float:
    if units > 0:
        return round(stake * float(water) * units, 2)
    if units < 0:
        return round(stake * units, 2)
    return 0.0


def run_backtest(matches: list[dict], *, stake: float = STAKE) -> dict[str, Any]:
    picks = []
    skipped = {"no_score": 0, "no_line": 0, "no_high_water": 0, "outside_season": 0}
    for match in matches:
        kick_date = (match.get("date") or "")[:10]
        if kick_date and (kick_date < SEASON["start"] or kick_date > SEASON["end"]):
            skipped["outside_season"] += 1
            continue
        if not match.get("settled"):
            continue
        score = match.get("score") or {}
        if score.get("home") is None or score.get("away") is None:
            skipped["no_score"] += 1
            continue
        hdc = match.get("hdc") or {}
        parts = condition_parts(hdc.get("condition"))
        if not parts:
            skipped["no_line"] += 1
            continue
        sides = []
        for side, key in (("主", "home"), ("客", "away")):
            label = hdc.get(key) or {}
            if label.get("label") == "高水" and label.get("hk_water") is not None:
                sides.append((side, label))
        if not sides:
            skipped["no_high_water"] += 1
            continue
        for side, label in sides:
            units = settle_units(parts, score["home"], score["away"], side)
            water = float(label["hk_water"])
            pnl = profit_for(units, water, stake)
            picks.append({
                "match_id": match.get("id"),
                "match": f"{match.get('home')} 對 {match.get('away')}",
                "date": kick_date,
                "line": hdc.get("line"),
                "side": side,
                "hk_water": water,
                "diff": label.get("diff"),
                "score": f"{score['home']}–{score['away']}",
                "units": units,
                "pnl": pnl,
                "note": "標籤來自已收錄快照，未能證明係開賽前收市水位。",
            })

    staked = round(stake * len(picks), 2)
    pnl = round(sum(p["pnl"] for p in picks), 2)
    wins = sum(1 for p in picks if p["units"] > 0)
    return {
        "engine": "讓球高水平注",
        "ran": True,
        "season": {
            **SEASON,
            "coverage": "骨架可跑。本庫沒有完整球季歷史，只結算已收錄而且已完場、並帶高水標籤的場次。",
        },
        "stake": stake,
        "rules": (
            "只買同一讓球盤上高水的一邊（馬會水位 − 外圍基準 ≥ 0.05），"
            f"每注平注 {stake:.0f}。水錢按香港水位計（贏的利潤 = 注碼 × 水位 × 贏的成數）。"
            "入球大細不入這次回測。走水的注碼仍計入分母。"
        ),
        "n_settled_inputs": sum(1 for m in matches if m.get("settled")),
        "n_picks": len(picks),
        "wins": wins,
        "pnl": pnl,
        "staked": staked,
        "roi_pct": round(pnl / staked * 100, 2) if staked else None,
        "skipped": skipped,
        "picks": picks,
        "blocked": [
            "沒有一季完整賽果與開賽前水位庫，不能把這次數字當成球季結論。",
            "高低水標籤係輪詢快照，不是逐口收市。",
            "入球大細未有可用的外圍同一線比較，所以沒有納入。",
        ],
    }
