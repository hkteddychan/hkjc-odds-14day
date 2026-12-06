"""Detect open prints and later price changes from odds_history sweeps.

The first stored price is the open *in this archive*, not a proven HKJC
open. A later difference is a change detected by polling, not a tick
from the HKJC clock. Official `updateAt` is kept separately on the match.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

HKT = timezone(timedelta(hours=8))


def parse_capture(value: str | None) -> datetime | None:
    if not value:
        return None
    core = str(value).split("（")[0].strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(core, fmt).replace(tzinfo=HKT)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(HKT)
    except ValueError:
        return None


def _num(value):
    if value is None or value == "":
        return None
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return None


def detect_changes(snapshots: list[dict]) -> list[dict]:
    groups: dict[tuple, list] = defaultdict(list)
    for row in snapshots:
        race = row.get("race_id")
        side_no = row.get("horse_no")
        if not race or side_no not in (1, 2):
            continue
        groups[(race, side_no)].append(row)

    events: list[dict] = []
    for (race_id, side_no), rows in groups.items():
        rows.sort(key=lambda r: r.get("captured_at") or "")
        side = "主" if side_no == 1 else "客"
        prev = None
        for row in rows:
            win = _num(row.get("win_odds"))
            place = _num(row.get("place_odds"))
            captured = row.get("captured_at")
            mtp = row.get("minutes_to_post")
            if prev is None:
                if win is not None:
                    events.append(_event(race_id, side, "主客和", "開盤", None, win, captured, mtp))
                if place is not None:
                    events.append(_event(race_id, side, "讓球", "開盤", None, place, captured, mtp))
                prev = {"win": win, "place": place}
                continue
            if win is not None and prev["win"] is not None and win != prev["win"]:
                events.append(_event(race_id, side, "主客和", "改水", prev["win"], win, captured, mtp))
            if place is not None and prev["place"] is not None and place != prev["place"]:
                events.append(_event(race_id, side, "讓球", "改水", prev["place"], place, captured, mtp))
            if win is not None:
                prev["win"] = win
            if place is not None:
                prev["place"] = place
    events.sort(key=lambda e: e.get("at") or "")
    return events


def _event(race_id, side, field, kind, frm, to, captured, minutes_to_post) -> dict:
    delta = None if frm is None or to is None else round(to - frm, 4)
    near = isinstance(minutes_to_post, (int, float)) and 0 <= minutes_to_post <= 90
    significant = False
    if frm not in (None, 0) and delta is not None:
        significant = abs(delta) / abs(frm) >= 0.05
    return {
        "match_id": race_id,
        "side": side,
        "field": field,
        "kind": kind,
        "from": frm,
        "to": to,
        "delta": delta,
        "at": captured,
        "minutes_to_post": minutes_to_post,
        "near_kickoff": bool(near and kind == "改水"),
        "significant": bool(significant and kind == "改水"),
    }


def alerts_from(matches: list[dict], changes: list[dict], as_of: datetime | None) -> list[dict]:
    """High-water, polled price moves, and near-kickoff flags. Read-only."""
    by_id = {m["id"]: m for m in matches}
    out: list[dict] = []
    for match in matches:
        if match.get("status") != "PREEVENT":
            continue
        for side, key, team in (
            ("主", "home", match.get("home")),
            ("客", "away", match.get("away")),
        ):
            label = ((match.get("hdc") or {}).get(side_key(key)) or {})
            if label.get("label") == "高水":
                out.append({
                    "type": "高水",
                    "match_id": match["id"],
                    "title": f"{match.get('home')} 對 {match.get('away')}",
                    "detail": (
                        f"{side}隊 {team} 讓球{match['hdc'].get('line') or ''} "
                        f"高水 {label.get('diff'):+.2f}"
                    ),
                    "at": (match.get("hdc") or {}).get("update_label"),
                })
        kick = match.get("kickoff")
        if as_of and kick:
            try:
                ko = datetime.fromisoformat(kick.replace("Z", "+00:00")).astimezone(HKT)
            except ValueError:
                ko = None
            if ko is not None:
                mins = (ko - as_of).total_seconds() / 60
                if 0 <= mins <= 90:
                    out.append({
                        "type": "臨場",
                        "match_id": match["id"],
                        "title": f"{match.get('home')} 對 {match.get('away')}",
                        "detail": f"距離開賽約 {int(mins)} 分鐘（依快照時間，不是即時鐘）",
                        "at": match.get("kickoff_label"),
                    })
    for change in changes:
        if change["kind"] != "改水":
            continue
        match = by_id.get(change["match_id"])
        title = change["match_id"]
        if match:
            title = f"{match.get('home')} 對 {match.get('away')}"
        kind = "臨場" if change.get("near_kickoff") else "改水"
        if change.get("significant") and kind != "臨場":
            kind = "價格變動"
        out.append({
            "type": kind,
            "match_id": change["match_id"],
            "title": title,
            "detail": (
                f"{change['side']}隊{change['field']} "
                f"{_fmt(change['from'])} → {_fmt(change['to'])}"
            ),
            "at": change.get("at"),
        })
    return out


def side_key(key: str) -> str:
    return "home" if key == "home" else "away"


def _fmt(value) -> str:
    if value is None:
        return "—"
    return f"{value:.2f}"
