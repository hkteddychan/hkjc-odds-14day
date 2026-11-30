#!/usr/bin/env python3
"""Fetch HKJC + Tipsme public odds and build the 14-day test page snapshot. No API keys."""
from __future__ import annotations

import json
import re
import time
import urllib.request
import urllib.error
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any

ROOT = Path("/workspace/hkjc-odds-14day-20261130")
RAW = ROOT / "raw"
PREV_GQL = Path("/workspace/hkjc-odds-20261128/raw")
HKT = timezone(timedelta(hours=8))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
GQL = "https://info.cld.hkjc.com/graphql/base/"
TIPSME_ODDS = "https://tipsme.hk/odds"
TIPSME_MATCH = "https://tipsme.hk/match/{id}/odds"

SKIP_BOOKS = {"最小值", "最大值", "馬*", "馬會", "香港馬*", "HKJC", "hkjc"}


def now_hkt() -> datetime:
    return datetime.now(HKT)


def iso_hkt(dt: datetime | None = None) -> str:
    d = dt or now_hkt()
    return d.strftime("%Y-%m-%d %H:%M:%S") + "（香港時間）"


def http_get(url: str, dest: Path | None = None, timeout: int = 30) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-HK,zh-TW,zh;q=0.9,en;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        enc = resp.headers.get("Content-Encoding", "")
        if enc == "gzip":
            import gzip
            data = gzip.decompress(data)
    if dest:
        dest.write_bytes(data)
    return data


def http_json_post(url: str, payload: dict, dest: Path | None = None, timeout: int = 30) -> dict:
    body = json.dumps(payload).encode()
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "User-Agent": UA,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": "https://bet.hkjc.com",
            "Referer": "https://bet.hkjc.com/ch/football",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        enc = resp.headers.get("Content-Encoding", "")
        if enc == "gzip":
            import gzip
            data = gzip.decompress(data)
    if dest:
        dest.write_bytes(data)
    return json.loads(data.decode())


def load_gql(name: str) -> str:
    return (PREV_GQL / name).read_text()


def parse_kickoff(s: str | None) -> datetime | None:
    if not s:
        return None
    # 2026-11-30T21:30:00.000+08:00
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(HKT)
    except Exception:
        return None


def line_label(condition: str | None) -> str:
    """Map HKJC handicap condition (home perspective) to 香港盤中文標籤."""
    if not condition:
        return "—"
    c = condition.strip()
    # already chinese?
    if any("\u4e00" <= ch <= "\u9fff" for ch in c):
        return c
    mapping_single = {
        "0.0": "平手",
        "0": "平手",
        "-0.5": "半球",
        "+0.5": "受半球",
        "-1.0": "一球",
        "+1.0": "受一球",
        "-1.5": "球半",
        "+1.5": "受球半",
        "-2.0": "兩球",
        "+2.0": "受兩球",
        "-2.5": "兩球半",
        "+2.5": "受兩球半",
        "-3.0": "三球",
        "+3.0": "受三球",
        "-3.5": "三球半",
        "+3.5": "受三球半",
        "-4.0": "四球",
        "+4.0": "受四球",
        "-0.25": "平/半",
        "0.0/-0.5": "平/半",
        "-0.5/0.0": "平/半",  # unusual
        "+0.25": "受平/半",
        "0.0/+0.5": "受平/半",
        "+0.5/0.0": "受平/半",
        "-0.75": "半/一",
        "-0.5/-1.0": "半/一",
        "+0.75": "受半/一",
        "+0.5/+1.0": "受半/一",
        "-1.25": "一/球半",
        "-1.0/-1.5": "一/球半",
        "+1.25": "受一/球半",
        "+1.0/+1.5": "受一/球半",
        "-1.75": "球半/兩",
        "-1.5/-2.0": "球半/兩",
        "+1.75": "受球半/兩",
        "+1.5/+2.0": "受球半/兩",
        "-2.25": "兩/兩球半",
        "-2.0/-2.5": "兩/兩球半",
        "+2.25": "受兩/兩球半",
        "+2.0/+2.5": "受兩/兩球半",
        "-2.75": "兩球半/三",
        "-2.5/-3.0": "兩球半/三",
        "+2.75": "受兩球半/三",
        "+2.5/+3.0": "受兩球半/三",
        "-3.25": "三/三球半",
        "-3.0/-3.5": "三/三球半",
        "+3.25": "受三/三球半",
        "+3.0/+3.5": "受三/三球半",
        "-3.75": "三球半/四",
        "-3.5/-4.0": "三球半/四",
        "+3.75": "受三球半/四",
        "+3.5/+4.0": "受三球半/四",
        "+0.0/+0.5": "受平/半",
        "-0.0/-0.5": "平/半",
    }
    if c in mapping_single:
        return mapping_single[c]
    # split a/b form
    if "/" in c:
        parts = c.split("/")
        try:
            a, b = float(parts[0]), float(parts[1])
        except ValueError:
            return c
        # average to quarter line then map
        avg = (a + b) / 2
        # determine sign from the more extreme (home give/receive)
        return line_label(f"{avg:.2f}".replace("-0.00", "0.0").replace("+", "+" if avg > 0 else ""))
    try:
        v = float(c)
    except ValueError:
        return c
    # quarters already handled; leftover wholes/halves
    sign = "-" if v < 0 else ("+" if v > 0 else "")
    absv = abs(v)
    base = {
        0.0: "平手",
        0.25: "平/半",
        0.5: "半球",
        0.75: "半/一",
        1.0: "一球",
        1.25: "一/球半",
        1.5: "球半",
        1.75: "球半/兩",
        2.0: "兩球",
        2.25: "兩/兩球半",
        2.5: "兩球半",
        2.75: "兩球半/三",
        3.0: "三球",
        3.25: "三/三球半",
        3.5: "三球半",
        3.75: "三球半/四",
        4.0: "四球",
    }.get(absv)
    if not base:
        return c
    if v > 0:
        return "受" + base
    return base


def normalize_label(s: str | None) -> str:
    if not s:
        return ""
    t = s.strip().replace(" ", "")
    # unify 受讓 wording
    t = t.replace("受讓", "受")
    t = t.replace("受让", "受")
    return t


def water_tag(diff: float | None) -> str:
    if diff is None:
        return "無外圍"
    if diff >= 0.05:
        return "高水"
    if diff <= -0.05:
        return "低水"
    return "近水"


def fnum(x: Any) -> float | None:
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def status_zh(status: str | None) -> str:
    m = {
        "PREEVENT": "未開賽",
        "FIRSTHALF": "上半場",
        "FIRSTHALFCOMPLETED": "中場",
        "SECONDHALF": "下半場",
        "FULLTIME": "完場",
        "POSTPONED": "延期",
        "CANCELLED": "取消",
        "INTERRUPTED": "中斷",
        "ABANDONED": "腰斬",
        "KICKEDOFF": "已開賽",
    }
    return m.get(status or "", status or "—")


def extract_pool(match: dict, odds_type: str) -> dict | None:
    pools = match.get("foPools") or []
    # Prefer exact type, then early-settlement cousins
    cousins = {
        "HAD": ["HAD", "EHA"],
        "HDC": ["HDC", "EDC"],
        "HIL": ["HIL", "EHL"],
    }
    want = cousins.get(odds_type, [odds_type])
    chosen = None
    for p in pools:
        if p.get("oddsType") in want:
            chosen = p
            if p.get("oddsType") == odds_type:
                break
    if not chosen:
        return None
    lines = chosen.get("lines") or []
    main = None
    for ln in lines:
        if ln.get("main"):
            main = ln
            break
    if main is None and lines:
        main = lines[0]
    if not main:
        return None

    def comb(sel: str) -> dict | None:
        for c in main.get("combinations") or []:
            if c.get("str") == sel:
                return c
            sels = c.get("selections") or []
            if any(s.get("str") == sel for s in sels):
                return c
        return None

    if odds_type in ("HAD", "EHA"):
        keys = ("H", "D", "A")
    elif odds_type in ("HDC", "EDC"):
        keys = ("H", "A")
    else:
        keys = ("H", "L")  # HIL high/low; confirm below

    out_combs = {}
    # inspect actual strs if unexpected
    raw_strs = [c.get("str") for c in (main.get("combinations") or [])]
    if odds_type in ("HIL", "EHL") and not any(s in raw_strs for s in ("H", "L")):
        # sometimes HIGH/LOW or O/U
        for c in main.get("combinations") or []:
            s = (c.get("str") or "").upper()
            names = " ".join(
                (sel.get("name_en") or "") + (sel.get("name_ch") or "")
                for sel in (c.get("selections") or [])
            )
            if s in ("H", "HIGH", "O", "OVER") or "大" in names or "Over" in names or "High" in names:
                out_combs["H"] = c
            elif s in ("L", "LOW", "U", "UNDER") or "細" in names or "Under" in names or "Low" in names:
                out_combs["L"] = c
    else:
        for k in keys:
            c = comb(k)
            if c:
                out_combs[k] = c

    def dec_water(c):
        if not c:
            return None, None
        dec = fnum(c.get("currentOdds"))
        if dec is None:
            return None, None
        # HKJC currentOdds is decimal including stake
        return dec, round(dec - 1, 3)

    parsed = {
        "oddsType": chosen.get("oddsType"),
        "pool_status": chosen.get("status"),
        "inplay": chosen.get("inplay"),
        "updateAt": chosen.get("updateAt"),
        "condition_raw": main.get("condition"),
        "line_label": line_label(str(main.get("condition") or "")),
        "line_status": main.get("status"),
        "main": bool(main.get("main")),
        "raw_strs": raw_strs,
    }
    if odds_type in ("HAD", "EHA"):
        for k, name in (("H", "home"), ("D", "draw"), ("A", "away")):
            dec, w = dec_water(out_combs.get(k))
            parsed[f"decimal_{name}"] = dec
            parsed[f"water_{name}"] = w  # not typically used for 1X2
    elif odds_type in ("HDC", "EDC"):
        for k, name in (("H", "home"), ("A", "away")):
            dec, w = dec_water(out_combs.get(k))
            parsed[f"decimal_{name}"] = dec
            parsed[f"water_{name}"] = w
    else:
        for k, name in (("H", "high"), ("L", "low")):
            dec, w = dec_water(out_combs.get(k))
            parsed[f"decimal_{name}"] = dec
            parsed[f"water_{name}"] = w
    return parsed


def fetch_official_odds(match_ids: list[str], odds_types: list[str], tag: str) -> dict:
    q = load_gql("query_matchList_full.graphql")
    # also need fbOddsTypesM same as fbOddsTypes typically
    payload = {
        "query": q,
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
    return data


def parse_next_data(html: bytes | str) -> dict:
    if isinstance(html, bytes):
        text = html.decode("utf-8", "replace")
    else:
        text = html
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', text)
    if not m:
        raise ValueError("no __NEXT_DATA__")
    return json.loads(m.group(1))


def tipsme_books_for_line(hdp_details: list, line_label_zh: str) -> list[dict]:
    want = normalize_label(line_label_zh)
    rows = []
    for b in hdp_details or []:
        cap = normalize_label(b.get("hdpEndCap") or "")
        if cap != want:
            continue
        name = (b.get("companyName") or b.get("companyNameOriginal") or "").strip()
        if not name or name in SKIP_BOOKS or "馬" in name and name.endswith("*"):
            # still skip 馬*
            if name in SKIP_BOOKS or name in {"馬*", "香港馬*"}:
                continue
        h = fnum(b.get("hdpEndHomeOdds"))
        a = fnum(b.get("hdpEndAwayOdds"))
        if h is None or a is None:
            continue
        rows.append({"book": name, "line": cap, "home": h, "away": a})
    return rows


def market_basis(books: list[dict]) -> tuple[dict | None, str]:
    pin = next((b for b in books if b["book"] in {"平*", "平博", "Pinnacle", "PINNACLE"}), None)
    if pin:
        return pin, "同一盤口的平*（平博／Pinnacle，Tipsme 轉寫）最新水位"
    if not books:
        return None, "無同一盤口外圍數字"
    # median excluding min/max already skipped; also drop extremes if many books?
    # methodology: 剔除香港馬*、最小值、最大值及空白, then median
    hs = [b["home"] for b in books]
    as_ = [b["away"] for b in books]
    mid = {
        "book": "外圍中位",
        "line": books[0]["line"],
        "home": round(median(hs), 3),
        "away": round(median(as_), 3),
    }
    return mid, "同一盤口外圍莊家中位（已剔除馬*、最小值、最大值及空白）"


def team_key(s: str | None) -> str:
    if not s:
        return ""
    t = s.strip().lower()
    # strip common suffixes / punctuation
    for ch in " .-'":
        t = t.replace(ch, "")
    t = t.replace("fc", "").replace("afc", "")
    return t


# Common name aliases HKJC <-> Tipsme (filled as we observe mismatches)
ALIASES = {
    # will extend after seeing unmatched
}


def names_match(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    if team_key(a) == team_key(b):
        return True
    # substring for longer names
    if a in b or b in a:
        return True
    aa, bb = ALIASES.get(a, a), ALIASES.get(b, b)
    if aa == bb or aa in bb or bb in aa:
        return True
    return False


def match_tipsme(hk: dict, schedules: list[dict]) -> dict | None:
    h_ch, a_ch = hk["home_ch"], hk["away_ch"]
    h_en, a_en = hk["home_en"], hk["away_en"]
    ko = parse_kickoff(hk["kickOffTime"])
    cands = []
    for s in schedules:
        sh = s.get("home") or s.get("homeOriginal") or ""
        sa = s.get("away") or s.get("awayOriginal") or ""
        home_ok = names_match(h_ch, sh) or names_match(h_en, sh)
        away_ok = names_match(a_ch, sa) or names_match(a_en, sa)
        if not (home_ok and away_ok):
            continue
        score = 2
        # kickoff proximity
        ft = s.get("fullMatchTime") or ""
        try:
            st = datetime.strptime(ft, "%Y-%m-%d %H:%M:%S").replace(tzinfo=HKT)
        except Exception:
            st = None
        if ko and st:
            delta = abs((ko - st).total_seconds())
            if delta <= 15 * 60:
                score += 2
            elif delta <= 3 * 3600:
                score += 1
            else:
                score -= 1
        if s.get("isHkjc"):
            score += 1
        cands.append((score, s))
    if not cands:
        return None
    cands.sort(key=lambda x: -x[0])
    return cands[0][1]


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    started = now_hkt()
    print("START", iso_hkt(started))

    # 1. official match list (already fetched)
    allm_path = RAW / "allMatchList.body"
    allm = json.loads(allm_path.read_text())
    matches = allm["data"]["matches"]
    print("official matches", len(matches))

    # keep those with kickoff from yesterday late through +4 days, actually all 44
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
    official_by_id = {}
    official_fetched = {}
    # batch 10, three market types can be fetched together
    types = ["HAD", "EHA", "HDC", "EDC", "HIL", "EHL"]
    for i in range(0, len(ids), 10):
        batch = ids[i : i + 10]
        tag = f"HAD_HDC_HIL_{i//10+1}"
        print("fetch official batch", tag, batch)
        try:
            data = fetch_official_odds(batch, types, tag)
        except Exception as e:
            print("BATCH FAIL", tag, e)
            time.sleep(1)
            data = fetch_official_odds(batch, types, tag)
        official_fetched[tag] = iso_hkt()
        for m in (data.get("data") or {}).get("matches") or []:
            official_by_id[m.get("id")] = m
        time.sleep(0.4)

    # 2. Tipsme listing
    print("fetch tipsme listing")
    tipsme_html = http_get(TIPSME_ODDS, RAW / "tipsme_odds.body")
    (RAW / "tipsme_odds.fetched_at.txt").write_text(iso_hkt() + "\n")
    nd = parse_next_data(tipsme_html)
    schedules = nd["props"]["pageProps"].get("currentMatchSchedules") or []
    print("tipsme schedules", len(schedules), "isHkjc", sum(1 for s in schedules if s.get("isHkjc")))
    (RAW / "tipsme_schedules.json").write_text(json.dumps(schedules, ensure_ascii=False, indent=2), encoding="utf-8")

    # also try a couple of other public list pages if coverage is thin
    extra_urls = [
        "https://tipsme.hk/",
        "https://tipsme.hk/football",
        "https://tipsme.hk/schedule",
        "https://tipsme.hk/matches",
        "https://tipsme.hk/hkjc",
    ]
    for url in extra_urls:
        try:
            raw = http_get(url, RAW / f"tipsme_extra_{re.sub(r'[^a-z]+','_', url)}.body")
            if b"__NEXT_DATA__" in raw:
                nd2 = parse_next_data(raw)
                pp = nd2.get("props", {}).get("pageProps", {})
                for key in ("currentMatchSchedules", "matchSchedules", "matches", "schedules"):
                    extra = pp.get(key)
                    if isinstance(extra, list) and extra and isinstance(extra[0], dict) and "matchId" in extra[0]:
                        print("extra list", url, key, len(extra))
                        # merge unique
                        have = {s.get("matchId") for s in schedules}
                        for s in extra:
                            if s.get("matchId") not in have:
                                schedules.append(s)
                                have.add(s.get("matchId"))
        except Exception as e:
            print("extra fail", url, type(e).__name__, e)
        time.sleep(0.3)

    print("tipsme schedules after extras", len(schedules))

    # 3. pair and fetch match pages for paired + leftover listing if names close
    comparisons = []
    unmatched = []
    tipsme_used = {}
    for meta in official_meta:
        mid = meta["id"]
        rawm = official_by_id.get(mid) or {}
        had = extract_pool(rawm, "HAD")
        hdc = extract_pool(rawm, "HDC")
        hil = extract_pool(rawm, "HIL")
        tips = match_tipsme(meta, schedules)
        overseas = None
        notes = []
        if tips:
            tid = tips.get("matchId")
            try:
                print("fetch tipsme match", tid, meta["frontEndId"], meta["home_ch"], meta["away_ch"])
                html = http_get(TIPSME_MATCH.format(id=tid), RAW / f"tipsme_{tid}.body")
                (RAW / f"tipsme_{tid}.fetched_at.txt").write_text(iso_hkt() + "\n")
                mnd = parse_next_data(html)
                odds_resp = (mnd.get("props") or {}).get("pageProps", {}).get("oddsResponse") or {}
                hdp = odds_resp.get("hdpDetails") or []
                last_upd = odds_resp.get("lastUpdatedTime")
                if hdc and hdc.get("line_label"):
                    books = tipsme_books_for_line(hdp, hdc["line_label"])
                    basis, basis_note = market_basis(books)
                else:
                    books, basis, basis_note = [], None, "馬會未有可用讓球主盤"
                overseas = {
                    "source": "tipsme",
                    "tipsme_id": tid,
                    "url": TIPSME_MATCH.format(id=tid),
                    "lastUpdatedTime": last_upd,
                    "isHkjc": tips.get("isHkjc"),
                    "tipsme_home": tips.get("home"),
                    "tipsme_away": tips.get("away"),
                    "books_same_line": books,
                    "basis": basis,
                    "basis_note": basis_note,
                }
                tipsme_used[tid] = meta["frontEndId"]
            except Exception as e:
                notes.append(f"Tipsme 賽事頁讀取失敗：{type(e).__name__}")
                print("tipsme match fail", tid, e)
            time.sleep(0.35)
        else:
            unmatched.append(meta["frontEndId"])
            notes.append("未在 Tipsme 公開賽事表對上同一場，故無外圍讓球比較。")

        label_home = label_away = None
        market_note = None
        if hdc and overseas and overseas.get("basis"):
            b = overseas["basis"]
            d_h = None if hdc.get("water_home") is None else round(hdc["water_home"] - b["home"], 3)
            d_a = None if hdc.get("water_away") is None else round(hdc["water_away"] - b["away"], 3)
            label_home = {"label": water_tag(d_h), "hk_water": hdc.get("water_home"), "market_water": b["home"], "diff": d_h}
            label_away = {"label": water_tag(d_a), "hk_water": hdc.get("water_away"), "market_water": b["away"], "diff": d_a}
            market_note = overseas.get("basis_note")
            if (hdc.get("inplay") or meta["status"] not in ("PREEVENT",)) and overseas.get("lastUpdatedTime"):
                notes.append("此場已開賽或非賽前盤：馬會數字為當下報價，Tipsme／外圍可能仍是開賽前最後一報，時間不完全相同。")

        comparisons.append({
            "frontEndId": meta["frontEndId"],
            "id": mid,
            "match": f"{meta['home_ch']} vs {meta['away_ch']}",
            "home_ch": meta["home_ch"],
            "away_ch": meta["away_ch"],
            "home_en": meta["home_en"],
            "away_en": meta["away_en"],
            "league": meta["league_ch"],
            "league_en": meta["league_en"],
            "kickOff": meta["kickOffTime"],
            "status": meta["status"],
            "score": meta["runningResult"],
            "sellingPools": meta["sellingPools"],
            "official_had": had,
            "official_hdc": hdc,
            "official_hil": hil,
            "overseas": overseas,
            "label_home": label_home,
            "label_away": label_away,
            "notes": notes,
            "market_basis": market_note,
        })

    comparisons.sort(key=lambda c: (c.get("kickOff") or "", c.get("frontEndId") or ""))
    (ROOT / "comparisons.json").write_text(json.dumps(comparisons, ensure_ascii=False, indent=2), encoding="utf-8")
    meta_out = {
        "generated_at_hkt": iso_hkt(started),
        "finished_at_hkt": iso_hkt(),
        "sources": {
            "hkjc_graphql": GQL,
            "hkjc_front": "https://bet.hkjc.com/ch/football",
            "tipsme_list": TIPSME_ODDS,
            "tipsme_match": "https://tipsme.hk/match/{id}/odds",
        },
        "official_batches": official_fetched,
        "n_official": len(official_meta),
        "n_with_hdc": sum(1 for c in comparisons if c.get("official_hdc")),
        "n_with_overseas": sum(1 for c in comparisons if c.get("overseas") and c["overseas"].get("basis")),
        "unmatched_frontEndIds": unmatched,
        "timezone": "Asia/Hong_Kong",
    }
    (ROOT / "fetch-meta.json").write_text(json.dumps(meta_out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("DONE comparisons", len(comparisons), "unmatched", unmatched)
    print("with hdc", meta_out["n_with_hdc"], "with overseas", meta_out["n_with_overseas"])
    # print upcoming briefly
    for c in comparisons:
        ko = c["kickOff"]
        if ko and ko[:10] in ("2026-11-30", "2026-12-01"):
            hdc = c.get("official_hdc") or {}
            lh, la = c.get("label_home") or {}, c.get("label_away") or {}
            print(c["frontEndId"], ko[11:16], c["status"], c["match"],
                  hdc.get("line_label"), lh.get("label"), la.get("label"),
                  "tipsme" if c.get("overseas") else "no-os")


if __name__ == "__main__":
    main()
