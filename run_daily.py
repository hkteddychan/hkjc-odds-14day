#!/usr/bin/env python3
"""Fetch HKJC + Tipsme public odds and build the daily page snapshot.

Standalone version: pulls GraphQL query text/variable whitelists from the
sibling clone of sososo829/hkjc-football-scraper (HKJC whitelists query text
byte-for-byte, and only allows the odds-type combinations the site sends).

Usage:  python3 run_daily.py [--repo-root /opt/data/hkjc-odds-14day]

Writes comparisons.json / fetch-meta.json into the repo root, then
generate_site.py renders index.html.
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import time
import urllib.request
import urllib.error
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any

HKT = timezone(timedelta(hours=8))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")
GQL = "https://info.cld.hkjc.com/graphql/base/"
TIPSME_ODDS = "https://tipsme.hk/odds"
TIPSME_MATCH = "https://tipsme.hk/match/{id}/odds"

SKIP_BOOKS = {"最小值", "最大值", "馬*", "馬會", "香港馬*", "HKJC", "hkjc"}

# HKJC accepts only these odds-type combos (must match bet.hkjc.com pages)
BATCHES = [
    ("HAD", ["HAD", "EHA"], "query_matchList_full"),
    ("HDC", ["HDC", "EDC"], "query_matchList_full"),
    ("HIL", ["HIL", "EHL"], "query_matchList_full"),
]

DEFAULT_REPO = Path("/opt/data/hkjc-odds-14day")
SCRAPER = Path("/opt/data/hkjc-football-scraper")

ROOT = DEFAULT_REPO
RAW = ROOT / "raw"


def now_hkt() -> datetime:
    return datetime.now(HKT)


def iso_hkt(dt: datetime | None = None) -> str:
    d = dt or now_hkt()
    return d.strftime("%Y-%m-%d %H:%M:%S") + "（香港時間）"


def http_get(url: str, dest: Path | None = None, timeout: int = 40) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-HK,zh-TW,zh;q=0.9,en;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        if resp.headers.get("Content-Encoding", "") == "gzip":
            data = gzip.decompress(data)
    if dest:
        dest.write_bytes(data)
    return data


def http_json_post(url: str, payload: dict, dest: Path | None = None, timeout: int = 40) -> dict:
    body = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=body, headers={
        "User-Agent": UA,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Origin": "https://bet.hkjc.com",
        "Referer": "https://bet.hkjc.com/",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    if dest:
        dest.write_bytes(data)
    return json.loads(data.decode())


def load_gql(name: str) -> str:
    """Byte-exact query text from the scraper clone (HKJC whitelists it)."""
    sys.path.insert(0, str(SCRAPER))
    try:
        from hkjc import queries as Q  # noqa: E402
    finally:
        sys.path.pop(0)
    if name in ("query_matchList_full", "MATCH_ODDS"):
        return Q.MATCH_ODDS
    if name == "ALL_MATCH_LIST":
        return Q.ALL_MATCH_LIST
    if name == "MATCH_RESULTS":
        return Q.MATCH_RESULTS
    raise KeyError(name)


def fetch_match_results(days_back: int = 3, pages: int = 6) -> dict[str, dict]:
    """Official settled results from the dedicated result endpoint.

    HKJC keeps roughly the last 30 days in matchResult and returns nothing for
    pages larger than 20 rows, so we page by 20. Only rows with a confirmed
    score are returned, keyed by BOTH the GraphQL id and the frontEndId so the
    caller can join against either.
    """
    gql_text = load_gql("MATCH_RESULTS")
    end = now_hkt().date()
    start = end - timedelta(days=days_back)
    out: dict[str, dict] = {}
    total = None
    for page in range(pages):
        start_index = 1 + page * 20
        variables = {
            "startDate": start.strftime("%Y%m%d"),
            "endDate": end.strftime("%Y%m%d"),
            "startIndex": start_index,
            "endIndex": start_index + 19,
            "teamId": None,
        }
        try:
            data = http_json_post(GQL, {"query": gql_text, "variables": variables},
                                  RAW / f"match_results_{page + 1}.body")
        except Exception as e:
            print("RESULTS PAGE FAIL", page + 1, type(e).__name__, str(e)[:80])
            break
        if data.get("errors"):
            print("RESULTS ERRORS", str(data["errors"])[:200])
            break
        if total is None:
            total = (data.get("data") or {}).get("matchNumByDate", {}).get("total")
        rows = (data.get("data") or {}).get("matches") or []
        if not rows:
            break
        for m in rows:
            entry = summarise_result(m)
            if not entry:
                continue
            for key in filter(None, (m.get("id"), m.get("frontEndId"))):
                out[str(key)] = entry
        print("results page", page + 1, "rows", len(rows), "kept", len(out), "total", total)
        if total is not None and start_index + 19 >= int(total):
            break
        time.sleep(0.4)
    return out


def summarise_result(m: dict) -> dict | None:
    """Reduce a matchResult node to the fields the report needs.

    resultType 1 + stageId 5 is the confirmed full-time score. older entries
    repeat the same full-time score across several stageIds, so the last
    confirmed full-time row wins.
    """
    results = m.get("results") or []
    final = None
    for r in results:
        if r.get("resultType") != 1:
            continue
        if r.get("stageId") != 5:
            continue
        if r.get("homeResult") is None or r.get("awayResult") is None:
            continue
        final = r
    if final is None:
        return None
    hs, as_ = int(final["homeResult"]), int(final["awayResult"])
    return {
        "home_score": hs,
        "away_score": as_,
        "payout_confirmed": bool(final.get("payoutConfirmed")),
        "result_confirm_type": final.get("resultConfirmType"),
        "status": m.get("status"),
        "kick_off": m.get("kickOffTime"),
        "league": (m.get("tournament") or {}).get("name_ch"),
        "league_en": (m.get("tournament") or {}).get("name_en"),
        "home_ch": (m.get("homeTeam") or {}).get("name_ch"),
        "away_ch": (m.get("awayTeam") or {}).get("name_ch"),
        "settled_at": final.get("sequence"),
    }


def append_odds_history(comparisons: list[dict], captured_at: str) -> None:
    """Append one sweep of HAD/HDC prices per match side to odds_history.json.

    post_race_report.py derives "smart money" from open -> close price
    movement, which needs at least two sweeps. Each sweep appends one row per
    (race_id, horse_no) so the file grows over the day. Rows are deduplicated
    on (race_id, horse_no, captured_at) so re-running within the same second
    does not double-count. The file is capped so it cannot grow unbounded.
    """
    path = ROOT / "odds_history.json"
    rows: list[dict] = []
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            loaded = existing.get("snapshots") if isinstance(existing, dict) else existing
            if isinstance(loaded, list):
                rows = [r for r in loaded if isinstance(r, dict)]
        except Exception as e:
            # Never overwrite a corrupt history with an empty list: that
            # silently destroys months of sweeps. Back it up and fail loud.
            backup = path.with_suffix(".json.corrupt")
            backup.write_bytes(path.read_bytes())
            raise RuntimeError(
                f"odds_history.json 損壞，已備份到 {backup.name}，拒絕覆寫: {e}") from e

    seen = {(r.get("race_id"), r.get("horse_no"), r.get("captured_at")) for r in rows}
    added = 0
    for c in comparisons:
        race_id = c.get("frontEndId") or c.get("id")
        if not race_id:
            continue
        ko = parse_kickoff(c.get("kickOff"))
        minutes_to_post = None
        if ko:
            minutes_to_post = int((ko - now_hkt()).total_seconds() // 60)
        had = c.get("official_had") or {}
        hdc = c.get("official_hdc") or {}
        sides = (
            (1, had.get("decimal_home"), hdc.get("decimal_home")),
            (2, had.get("decimal_away"), hdc.get("decimal_away")),
        )
        for horse_no, win_odds, place_odds in sides:
            if win_odds is None and place_odds is None:
                continue
            key = (race_id, horse_no, captured_at)
            if key in seen:
                continue
            seen.add(key)
            rows.append({
                "race_id": race_id,
                "horse_no": horse_no,
                "captured_at": captured_at,
                "minutes_to_post": minutes_to_post,
                "win_odds": fnum(win_odds),
                "place_odds": fnum(place_odds),
                "status": c.get("status"),
            })
            added += 1

    # keep the newest 60k rows (~ several months of 3-daily sweeps)
    if len(rows) > 60000:
        rows = rows[-60000:]
    path.write_text(json.dumps({"snapshots": rows}, ensure_ascii=False), encoding="utf-8")
    print("odds_history rows", len(rows), "added", added)


def parse_kickoff(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(HKT)
    except Exception:
        return None


def line_value(condition: str | None) -> float | None:
    """Signed handicap magnitude from a HKJC condition.

    HKJC expresses the line from the HOME team's perspective:
      '-0.5/-1.0' -> home gives 0.75 (negative = home concedes)
      '0.0/+0.5'  -> home receives 0.25 (positive = home receives)
    Split lines average to a single value so two books can be compared.
    Returns None when the condition cannot be parsed.
    """
    if not condition:
        return None
    c = str(condition).strip()
    if c in ("0", "0.0", "0"):
        return 0.0
    try:
        parts = [float(x) for x in re.split(r"[/,]", c) if x.strip()]
    except Exception:
        return None
    if not parts:
        return None
    return round(sum(parts) / len(parts), 3)


def line_label(condition: str | None) -> str:
    """HKJC handicap condition -> 香港盤中文標籤, including 受讓 direction.

    Negative condition = home gives handicap (主讓).
    Positive condition = home receives handicap (主受讓) -> prefixed 受.
    """
    if not condition:
        return "—"
    c = str(condition).strip()
    try:
        parts = [float(x) for x in re.split(r"[/,]", c) if x.strip()]
    except Exception:
        return c
    if not parts:
        return c
    # 分盤如 '0.0/+0.5' 首值是 0，方向要看非零那個數的符號。
    # '0.0/+0.5' -> 主隊受讓平/半；'0.0/-0.5' -> 主隊讓平/半。
    decisive = next((x for x in parts if x != 0), 0.0)
    receiving = decisive > 0
    if len(parts) >= 2 and abs(parts[0]) != abs(parts[1]):
        lo, hi = sorted([abs(parts[0]), abs(parts[1])])
        body = f"{_hk(lo)}/{_hk(hi)}"
    else:
        body = _hk(abs(parts[0]))
    if body == "平":
        return "平手"
    if not receiving:
        return body
    # 受讓盤香港慣用講法：受平/半、受半球、受一球、受兩球（唔係「受半」「受兩」）
    if "/" in body:
        return f"受{body}"
    return f"受{body}球" if body in {"半", "一", "兩", "三", "四"} else f"受{body}"


def _hk(n: float) -> str:
    """HK Chinese ball name for one magnitude: 0.5 半, 1.0 一, 1.5 球半, 2.0 兩, ..."""
    n = round(n, 2)
    table = {0.0: "平", 0.5: "半", 1.0: "一", 1.5: "球半", 2.0: "兩",
             2.5: "兩球半", 3.0: "三", 3.5: "三球半", 4.0: "四"}
    if n in table:
        return table[n]
    if float(n).is_integer():
        return str(int(n))
    return str(n)


def dec_water(comb: dict | None) -> tuple[float | None, float | None]:
    if not comb:
        return None, None
    odds = comb.get("currentOdds")
    if odds in (None, ""):
        return None, None
    try:
        d = float(odds)
    except Exception:
        return None, None
    return round(d, 2), round(d - 1, 2)


def parse_next_data(html: bytes | str) -> dict:
    text = html.decode("utf-8", "replace") if isinstance(html, bytes) else html
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', text, re.S)
    if not m:
        raise ValueError("no __NEXT_DATA__")
    return json.loads(m.group(1))


def extract_pool(match: dict, odds_type: str) -> dict | None:
    for pool in match.get("foPools") or []:
        if pool.get("oddsType") != odds_type:
            continue
        lines = pool.get("lines") or []
        if not lines:
            return None
        main = next((l for l in lines if l.get("main")), lines[0])
        combs = {c.get("str"): c for c in (main.get("combinations") or [])}
        cond = main.get("condition")
        out: dict[str, Any] = {
            "oddsType": odds_type,
            "pool_status": pool.get("status"),
            "inplay": pool.get("inplay"),
            "updateAt": pool.get("updateAt"),
            "condition_raw": cond,
            "line_label": line_label(cond),
            "line_status": main.get("status"),
            "main": bool(main.get("main")),
        }
        if odds_type in ("HAD", "EHA"):
            for k, name in (("H", "home"), ("D", "draw"), ("A", "away")):
                dec, w = dec_water(combs.get(k))
                out[f"decimal_{name}"] = dec
                out[f"water_{name}"] = w
        elif odds_type in ("HDC", "EDC"):
            for k, name in (("H", "home"), ("A", "away")):
                dec, w = dec_water(combs.get(k))
                out[f"decimal_{name}"] = dec
                out[f"water_{name}"] = w
        else:
            for k, name in (("H", "high"), ("L", "low")):
                dec, w = dec_water(combs.get(k))
                out[f"decimal_{name}"] = dec
                out[f"water_{name}"] = w
        return out
    return None


def fetch_official_odds(gql_text: str, match_ids: list[str], odds_types: list[str], tag: str) -> dict:
    payload = {
        "query": gql_text,
        "variables": {
            "matchIds": match_ids,
            "fbOddsTypes": odds_types,
            "fbOddsTypesM": odds_types,
            "startIndex": None,
            "endIndex": None,
            "startDate": None,
            "endDate": None,
            "tournIds": None,
            "inplayOnly": None,
            "featuredMatchesOnly": None,
            "frontEndIds": None,
            "earlySettlementOnly": None,
            "showAllMatch": None,
        },
    }
    dest = RAW / f"odds_{tag}.json"
    fetched_at = now_hkt()
    data = http_json_post(GQL, payload, dest)
    (RAW / f"odds_{tag}.fetched_at.txt").write_text(iso_hkt(fetched_at) + "\n")
    if data.get("errors"):
        raise RuntimeError(f"{tag}: {data['errors']}")
    return data


# ---------- tipsme ----------

def norm(s: str | None) -> str:
    return re.sub(r"[\s\-_.・·()（）\[\]]+", "", (s or "")).lower()


def fnum(v) -> float | None:
    try:
        return round(float(v), 2)
    except Exception:
        return None


_CAP_TOKENS = {
    "平手": 0.0, "平": 0.0,
    "半球": 0.5, "半": 0.5,
    "一球": 1.0, "一": 1.0,
    "球半": 1.5,
    "兩球": 2.0, "兩": 2.0, "两球": 2.0, "两": 2.0,
    "兩球半": 2.5, "两球半": 2.5,
    "三球": 3.0, "三": 3.0,
    "三球半": 3.5,
    "四球": 4.0, "四": 4.0,
}


def cap_to_value(cap: str | None) -> float | None:
    """Tipsme handicap cap (e.g. '受一/球半', '半/一', '半球') -> signed value.

    Tipsme states the cap from the HOME team's perspective, same as HKJC:
    '受X' means home receives X (positive), otherwise home gives X (negative).
    Split caps like '一/球半' average to 1.25.
    """
    if not cap:
        return None
    t = str(cap).replace(" ", "").replace("　", "").strip()
    if not t:
        return None
    receiving = "受" in t
    t = t.replace("受讓", "").replace("受让", "").replace("受", "")
    t = t.replace("讓", "").replace("让", "")
    t = t.replace("／", "/")
    parts = [x for x in t.split("/") if x]
    vals = []
    for part in parts:
        if part in _CAP_TOKENS:
            vals.append(_CAP_TOKENS[part])
        else:
            return None
    if not vals:
        return None
    mag = round(sum(vals) / len(vals), 3)
    return mag if receiving else -mag


# Books whose main line is within this many goals of HKJC's are treated as the
# same handicap. Quarter-ball differences (0.25) are a different line entirely,
# so only near-identical lines match; 0.001 keeps float noise out.
LINE_TOLERANCE = 0.001


def tipsme_books_for_line(hdp_details: list, hk_value: float | None) -> list[dict]:
    """Books quoting the same handicap as HKJC, compared numerically.

    String matching used to fail because HKJC sends '-0.5/-1.0' and Tipsme sends
    '半球' for what is a different line, or '半/一' for the same one. Comparing
    signed numeric values makes direction (受/讓) part of the identity.
    """
    rows = []
    if hk_value is None:
        return rows
    for b in hdp_details or []:
        v = cap_to_value(b.get("hdpEndCap"))
        if v is None or abs(v - hk_value) > LINE_TOLERANCE:
            continue
        name = (b.get("companyName") or b.get("companyNameOriginal") or "").strip()
        if not name or name in SKIP_BOOKS:
            continue
        if name.endswith("*") and "馬" in name:
            continue
        h = fnum(b.get("hdpEndHomeOdds"))
        a = fnum(b.get("hdpEndAwayOdds"))
        if h is None or a is None:
            continue
        rows.append({"book": name, "line": b.get("hdpEndCap"),
                     "line_value": v, "home": h, "away": a})
    return rows


def market_basis(books: list[dict]) -> tuple[dict | None, str]:
    pin = next((b for b in books if b["book"] in {"平*", "平博", "Pinnacle", "PINNACLE"}), None)
    if pin:
        return pin, "同一盤口的平*（平博／Pinnacle，Tipsme 轉寫）最新水位"
    if not books:
        return None, "無同一盤口外圍數字"
    return None, "外圍莊家同一盤口水位（取中位數）"


def consensus(books: list[dict]) -> dict | None:
    if not books:
        return None
    hs = [b["home"] for b in books]
    as_ = [b["away"] for b in books]
    return {
        "n_books": len(books),
        "median_home": round(median(hs), 2),
        "median_away": round(median(as_), 2),
        "min_home": min(hs), "max_home": max(hs),
        "min_away": min(as_), "max_away": max(as_),
        "books": sorted(books, key=lambda x: x["book"])[:12],
    }


def match_tipsme(hk: dict, schedules: list[dict]) -> dict | None:
    """Pair HKJC match with Tipsme schedule. Hard conditions, 寧缺勿錯:
    same normalised teams, kickoff within 30 minutes (same HKT date implied),
    and league must agree when both sides state one. Missing/unparseable
    kickoff on either side rejects the pairing."""
    h = norm(hk.get("home_ch")); a = norm(hk.get("away_ch"))
    if not h or not a:
        return None
    ko = parse_kickoff(hk.get("kickOffTime"))
    if ko is None:
        return None
    hk_leagues = {norm(hk.get(k)) for k in ("league_ch", "league_en", "league") if norm(hk.get(k))}
    best = None
    best_diff = None
    for s in schedules:
        if norm(s.get("home")) != h or norm(s.get("away")) != a:
            continue
        st = s.get("fullMatchTime")
        if not st:
            continue
        try:
            sd = datetime.fromisoformat(str(st)).replace(tzinfo=HKT)
        except Exception:
            continue
        diff = abs((sd - ko).total_seconds())
        if diff > 30 * 60:
            continue
        s_league = norm(s.get("league") or s.get("leagueName") or s.get("tournament"))
        if hk_leagues and s_league and s_league not in hk_leagues:
            continue
        if best is None or diff < best_diff:
            best, best_diff = s, diff
    return best

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", default=str(DEFAULT_REPO))
    args = ap.parse_args()
    global ROOT, RAW
    ROOT = Path(args.repo_root)
    RAW = ROOT / "raw"
    RAW.mkdir(parents=True, exist_ok=True)

    started = now_hkt()
    print("START", iso_hkt(started), "root", ROOT)

    # 1. official match list
    allm = http_json_post(GQL, {"query": load_gql("ALL_MATCH_LIST"), "variables": {}},
                          RAW / "allMatchList.body")
    if allm.get("errors"):
        raise RuntimeError(f"allMatchList: {allm['errors']}")
    matches = allm["data"]["matches"]
    print("official matches", len(matches))

    official_meta = []
    for m in matches:
        official_meta.append({
            "id": m.get("id"),
            "frontEndId": m.get("frontEndId"),
            "kickOffTime": m.get("kickOffTime"),
            "status": m.get("status"),
            "home_ch": (m.get("homeTeam") or {}).get("name_ch"),
            "home_en": (m.get("homeTeam") or {}).get("name_en"),
            "away_ch": (m.get("awayTeam") or {}).get("name_ch"),
            "away_en": (m.get("awayTeam") or {}).get("name_en"),
            "league_ch": (m.get("tournament") or {}).get("name_ch"),
            "league_en": (m.get("tournament") or {}).get("name_en"),
            "sellingPools": ((m.get("poolInfo") or {}).get("sellingPools") or []),
            "runningResult": m.get("runningResult"),
            "updateAt": m.get("updateAt"),
        })

    ids = [x["id"] for x in official_meta if x["id"]]
    gql_text = load_gql("MATCH_ODDS")
    official_by_id: dict[str, dict] = {}
    fetched: dict[str, str] = {}

    for tag, types, _ in BATCHES:
        for i in range(0, len(ids), 10):
            batch = ids[i:i + 10]
            sub = f"{tag}_{i // 10 + 1}"
            print("fetch official", sub, len(batch))
            try:
                data = fetch_official_odds(gql_text, batch, types, sub)
            except Exception as e:
                print("BATCH FAIL", sub, e)
                time.sleep(2)
                data = fetch_official_odds(gql_text, batch, types, sub)
            fetched[sub] = iso_hkt()
            for m in (data.get("data") or {}).get("matches") or []:
                mid = m.get("id")
                if mid not in official_by_id:
                    official_by_id[mid] = m
                else:
                    # merge foPools from each odds-type batch
                    official_by_id[mid]["foPools"] = (
                        (official_by_id[mid].get("foPools") or []) + (m.get("foPools") or [])
                    )
            time.sleep(0.4)

    # 2. tipsme listing
    print("fetch tipsme listing")
    tipsme_html = http_get(TIPSME_ODDS, RAW / "tipsme_odds.body")
    (RAW / "tipsme_odds.fetched_at.txt").write_text(iso_hkt() + "\n")
    nd = parse_next_data(tipsme_html)
    schedules = nd["props"]["pageProps"].get("currentMatchSchedules") or []
    print("tipsme schedules", len(schedules), "isHkjc", sum(1 for s in schedules if s.get("isHkjc")))
    (RAW / "tipsme_schedules.json").write_text(json.dumps(schedules, ensure_ascii=False, indent=2), encoding="utf-8")

    # widen coverage: homepage carries the full schedule list (matchSchedules)
    extra_urls = [
        "https://tipsme.hk/",
        "https://tipsme.hk/schedule",
    ]
    for url in extra_urls:
        try:
            raw = http_get(url, RAW / f"tipsme_extra_{re.sub(r'[^a-z]+', '_', url)}.body")
            nd2 = parse_next_data(raw)
            pp = nd2.get("props", {}).get("pageProps", {})
            for key in ("matchSchedules", "currentMatchSchedules", "matches", "schedules"):
                extra = pp.get(key)
                if isinstance(extra, list) and extra and isinstance(extra[0], dict):
                    have = {s.get("matchId") for s in schedules}
                    added = 0
                    for s in extra:
                        if s.get("matchId") not in have:
                            schedules.append(s)
                            have.add(s.get("matchId"))
                            added += 1
                    print("extra", url, key, len(extra), "added", added)
        except Exception as e:
            print("extra fail", url, type(e).__name__, str(e)[:80])
        time.sleep(0.3)

    print("tipsme schedules after extras", len(schedules))

    # 2b. official settled results (placings / scores / dividends)
    print("fetch official results")
    try:
        official_results = fetch_match_results(days_back=3, pages=8)
    except Exception as e:
        print("RESULTS FETCH FAIL", type(e).__name__, str(e)[:120])
        official_results = {}
    print("official results keyed", len(official_results))

    # 3. pair
    comparisons = []
    unmatched = []
    for meta in official_meta:
        mid = meta["id"]
        rawm = official_by_id.get(mid) or {}
        had = extract_pool(rawm, "HAD")
        hdc = extract_pool(rawm, "HDC")
        hil = extract_pool(rawm, "HIL")
        tips = match_tipsme(meta, schedules)
        overseas = None
        notes = []
        if had is None and hdc is None:
            notes.append("馬會未開盤（無主客和／讓球）")
        if tips:
            tid = tips.get("matchId")
            try:
                html = http_get(TIPSME_MATCH.format(id=tid), RAW / f"tipsme_{tid}.body")
                (RAW / f"tipsme_{tid}.fetched_at.txt").write_text(iso_hkt() + "\n")
                mnd = parse_next_data(html)
                odds_resp = (mnd.get("props") or {}).get("pageProps", {}).get("oddsResponse") or {}
                hdp = odds_resp.get("hdpDetails") or []
                if hdc and hdc.get("line_label"):
                    hk_val = line_value(hdc.get("condition_raw"))
                    books = tipsme_books_for_line(hdp, hk_val)
                    basis, basis_note = market_basis(books)
                    cons = consensus(books)
                else:
                    books, basis, basis_note, cons = [], None, "馬會未有可用讓球主盤", None
                overseas = {
                    "source": "tipsme",
                    "tipsme_id": tid,
                    "url": TIPSME_MATCH.format(id=tid),
                    "last_updated": odds_resp.get("lastUpdatedTime"),
                    "matched_line": hdc["line_label"] if hdc else None,
                    "basis": basis,
                    "basis_note": basis_note,
                    "consensus": cons,
                    "n_books": len(books),
                }
                if not books:
                    notes.append(basis_note)
            except Exception as e:
                notes.append(f"Tipsme 賽事頁抓取失敗：{type(e).__name__}")
            time.sleep(0.3)
        else:
            notes.append("未在 Tipsme 公開賽事表對上同一場，故無外圍讓球比較。")
            unmatched.append(meta["frontEndId"])

        # official settled result wins over the in-play runningResult
        off = official_results.get(str(mid)) or official_results.get(str(meta["frontEndId"])) or {}
        score = None
        if off:
            score = {"homeScore": off["home_score"], "awayScore": off["away_score"]}
        elif meta.get("runningResult"):
            score = {"homeScore": (meta.get("runningResult") or {}).get("homeScore"),
                     "awayScore": (meta.get("runningResult") or {}).get("awayScore")}
        status = "FINISHED" if off else meta["status"]

        comparisons.append({
            "frontEndId": meta["frontEndId"],
            "id": mid,
            "match": f"{meta['home_ch']} vs {meta['away_ch']}",
            "home_ch": meta["home_ch"], "away_ch": meta["away_ch"],
            "home_en": meta["home_en"], "away_en": meta["away_en"],
            "league": meta["league_ch"], "league_en": meta["league_en"],
            "kickOff": meta["kickOffTime"],
            "status": status,
            "score": score,
            "settled": bool(off),
            "payout_confirmed": off.get("payout_confirmed") if off else None,
            "sellingPools": meta["sellingPools"],
            "official_had": had,
            "official_hdc": hdc,
            "official_hil": hil,
            "overseas": overseas,
            "label_home": None,
            "label_away": None,
            "notes": notes,
            "market_basis": overseas.get("basis") if overseas else None,
        })

    comparisons.sort(key=lambda c: c.get("kickOff") or "")
    (ROOT / "comparisons.json").write_text(
        json.dumps(comparisons, ensure_ascii=False, indent=2), encoding="utf-8")

    n_with_hdc = sum(1 for c in comparisons if c.get("official_hdc"))
    n_with_os = sum(1 for c in comparisons if c.get("overseas") and c["overseas"].get("consensus"))
    meta_out = {
        "generated_at_hkt": iso_hkt(started),
        "finished_at_hkt": iso_hkt(),
        "sources": {
            "hkjc_graphql": GQL,
            "hkjc_front": "https://bet.hkjc.com/ch/football",
            "tipsme_list": TIPSME_ODDS,
            "tipsme_match": TIPSME_MATCH,
        },
        "official_batches": fetched,
        "n_official": len(comparisons),
        "n_with_hdc": n_with_hdc,
        "n_with_overseas": n_with_os,
        "unmatched_frontEndIds": unmatched,
        "timezone": "Asia/Hong_Kong",
    }
    (ROOT / "fetch-meta.json").write_text(
        json.dumps(meta_out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("DONE comparisons", len(comparisons), "unmatched", len(unmatched))
    print("with hdc", n_with_hdc, "with overseas", n_with_os)

    # 4. append this sweep's prices to odds_history.json (the smart-money
    #    engine in post_race_report.py needs open -> close trajectories; a
    #    single comparisons.json snapshot has no time dimension).
    try:
        append_odds_history(comparisons, iso_hkt())
    except Exception as e:
        print("HISTORY WRITE FAIL", type(e).__name__, str(e)[:120])

    # 5. dual-write into Cloudflare D1 (local JSON stays the fallback cache).
    #    Silently skipped when no transport env vars are configured.
    try:
        import db_sync
        payload = db_sync.build_payload(comparisons)
        transport = db_sync.get_transport()
        if transport is None:
            print("D1 SKIP: no transport configured (local JSON only)")
        else:
            res = db_sync.sync_payload(payload, transport)
            print("D1 SYNC", json.dumps(res, ensure_ascii=False)[:300])
    except Exception as e:
        print("D1 SYNC SKIP", type(e).__name__, str(e)[:160])


if __name__ == "__main__":
    main()