#!/usr/bin/env python3
"""Recompute comparisons (cached raw files) and generate the public page + Worker draft."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

import os

ROOT = Path(os.environ.get("ODDS_ROOT", "/opt/data/hkjc-odds-14day"))
RAW = ROOT / "raw"
HKT = timezone(timedelta(hours=8))
SKIP_BOOKS = {"最小值", "最大值", "馬*", "馬會", "香港馬*", "HKJC", "hkjc"}

# 盤口解析與配對一律用 run_daily 的實作，避免兩份邏輯各自漂移。
import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_daily import (  # noqa: E402
    cap_to_value,
    line_label,
    line_value,
    tipsme_books_for_line as _books_for_line,
)

LINE_TOLERANCE = 0.001


def tipsme_books_for_line(hdp_details, hk_value):
    """兼容舊呼叫：接受 HKJC condition 字串或已算好的數值。"""
    if isinstance(hk_value, str):
        hk_value = line_value(hk_value)
    return _books_for_line(hdp_details, hk_value)


# --- shared helpers (kept in this file so the snapshot can be rebuilt offline) ---

def now_hkt() -> datetime:
    return datetime.now(HKT)

def iso_hkt(dt: datetime | None = None) -> str:
    d = dt or now_hkt()
    return d.strftime("%Y-%m-%d %H:%M:%S") + "（香港時間）"

def parse_kickoff(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(HKT)
    except Exception:
        return None

def fmt_ko(s: str | None) -> str:
    dt = parse_kickoff(s)
    if not dt:
        return "—"
    wd = "一二三四五六日"[dt.weekday()]
    return dt.strftime(f"%m 月 %d 日（週{wd}）%H:%M")

def fmt_ts(s: str | None, assume_hkt: bool = False) -> str:
    if not s:
        return "—"
    try:
        if assume_hkt and ("+" not in s[10:] and "Z" not in s and "T" in s):
            # 2026-11-30T17:57:07.427383  → treat as HKT
            dt = datetime.fromisoformat(s.split("+")[0]).replace(tzinfo=HKT)
            return dt.strftime("%Y-%m-%d %H:%M:%S") + "（香港時間，按頁面時間解讀）"
        dt = datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(HKT)
        return dt.strftime("%Y-%m-%d %H:%M:%S") + "（香港時間）"
    except Exception:
        return s + ("（原樣）" if not assume_hkt else "（香港時間，按頁面時間解讀）")

def line_label_hdc(condition: str | None) -> str:
    """讓球盤標籤:方向(受讓)同數值由 run_daily.line_label 統一處理。"""
    return line_label(condition)


def line_label_hil(condition: str | None) -> str:
    if not condition:
        return "—"
    return f"{condition} 球"

def water_tag(diff: float | None) -> str:
    if diff is None:
        return "無外圍"
    if diff >= 0.05:
        return "高水"
    if diff <= -0.05:
        return "低水"
    return "近水"

def fnum(x):
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None

def status_zh(status: str | None) -> str:
    return {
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
        "MATCHVOIDED": "賽事作廢",
    }.get(status or "", status or "—")

def extract_pool(match: dict, odds_type: str) -> dict | None:
    pools = match.get("foPools") or []
    cousins = {"HAD": ["HAD", "EHA"], "HDC": ["HDC", "EDC"], "HIL": ["HIL", "EHL"]}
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
    main = next((ln for ln in lines if ln.get("main")), lines[0] if lines else None)
    if not main:
        return None

    def comb(sel: str):
        for c in main.get("combinations") or []:
            if c.get("str") == sel:
                return c
            if any(s.get("str") == sel for s in (c.get("selections") or [])):
                return c
        return None

    raw_strs = [c.get("str") for c in (main.get("combinations") or [])]
    out = {}
    if odds_type in ("HIL", "EHL"):
        for c in main.get("combinations") or []:
            s = (c.get("str") or "").upper()
            names = " ".join((sel.get("name_en") or "") + (sel.get("name_ch") or "") for sel in (c.get("selections") or []))
            if s in ("H", "HIGH", "O", "OVER") or "大" in names or "Over" in names or "High" in names:
                out["H"] = c
            elif s in ("L", "LOW", "U", "UNDER") or "細" in names or "Under" in names or "Low" in names:
                out["L"] = c
        if "H" not in out:
            c = comb("H")
            if c:
                out["H"] = c
        if "L" not in out:
            c = comb("L")
            if c:
                out["L"] = c
    else:
        for k in (("H", "D", "A") if odds_type in ("HAD", "EHA") else ("H", "A")):
            c = comb(k)
            if c:
                out[k] = c

    def dec_water(c):
        if not c:
            return None, None
        dec = fnum(c.get("currentOdds"))
        if dec is None:
            return None, None
        return dec, round(dec - 1, 3)

    parsed = {
        "oddsType": chosen.get("oddsType"),
        "pool_status": chosen.get("status"),
        "inplay": chosen.get("inplay"),
        "updateAt": chosen.get("updateAt"),
        "condition_raw": main.get("condition"),
        "line_label": (line_label_hil if odds_type in ("HIL", "EHL") else line_label_hdc)(str(main.get("condition") or "")),
        "line_status": main.get("status"),
        "main": bool(main.get("main")),
    }
    if odds_type in ("HAD", "EHA"):
        for k, name in (("H", "home"), ("D", "draw"), ("A", "away")):
            dec, w = dec_water(out.get(k))
            parsed[f"decimal_{name}"] = dec
            parsed[f"water_{name}"] = w
    elif odds_type in ("HDC", "EDC"):
        for k, name in (("H", "home"), ("A", "away")):
            dec, w = dec_water(out.get(k))
            parsed[f"decimal_{name}"] = dec
            parsed[f"water_{name}"] = w
    else:
        for k, name in (("H", "high"), ("L", "low")):
            dec, w = dec_water(out.get(k))
            parsed[f"decimal_{name}"] = dec
            parsed[f"water_{name}"] = w
    return parsed

def line_label_hil(condition: str | None) -> str:
    if not condition:
        return "—"
    return f"{condition} 球"

def water_tag(diff: float | None) -> str:
    if diff is None:
        return "無外圍"
    if diff >= 0.05:
        return "高水"
    if diff <= -0.05:
        return "低水"
    return "近水"

def fnum(x):
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None

def status_zh(status: str | None) -> str:
    return {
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
        "MATCHVOIDED": "賽事作廢",
    }.get(status or "", status or "—")

def extract_pool(match: dict, odds_type: str) -> dict | None:
    pools = match.get("foPools") or []
    cousins = {"HAD": ["HAD", "EHA"], "HDC": ["HDC", "EDC"], "HIL": ["HIL", "EHL"]}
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
    main = next((ln for ln in lines if ln.get("main")), lines[0] if lines else None)
    if not main:
        return None

    def comb(sel: str):
        for c in main.get("combinations") or []:
            if c.get("str") == sel:
                return c
            if any(s.get("str") == sel for s in (c.get("selections") or [])):
                return c
        return None

    raw_strs = [c.get("str") for c in (main.get("combinations") or [])]
    out = {}
    if odds_type in ("HIL", "EHL"):
        for c in main.get("combinations") or []:
            s = (c.get("str") or "").upper()
            names = " ".join((sel.get("name_en") or "") + (sel.get("name_ch") or "") for sel in (c.get("selections") or []))
            if s in ("H", "HIGH", "O", "OVER") or "大" in names or "Over" in names or "High" in names:
                out["H"] = c
            elif s in ("L", "LOW", "U", "UNDER") or "細" in names or "Under" in names or "Low" in names:
                out["L"] = c
        if "H" not in out:
            c = comb("H")
            if c:
                out["H"] = c
        if "L" not in out:
            c = comb("L")
            if c:
                out["L"] = c
    else:
        for k in (("H", "D", "A") if odds_type in ("HAD", "EHA") else ("H", "A")):
            c = comb(k)
            if c:
                out[k] = c

    def dec_water(c):
        if not c:
            return None, None
        dec = fnum(c.get("currentOdds"))
        if dec is None:
            return None, None
        return dec, round(dec - 1, 3)

    parsed = {
        "oddsType": chosen.get("oddsType"),
        "pool_status": chosen.get("status"),
        "inplay": chosen.get("inplay"),
        "updateAt": chosen.get("updateAt"),
        "condition_raw": main.get("condition"),
        "line_label": (line_label_hil if odds_type in ("HIL", "EHL") else line_label_hdc)(str(main.get("condition") or "")),
        "line_status": main.get("status"),
        "main": bool(main.get("main")),
    }
    if odds_type in ("HAD", "EHA"):
        for k, name in (("H", "home"), ("D", "draw"), ("A", "away")):
            dec, w = dec_water(out.get(k))
            parsed[f"decimal_{name}"] = dec
            parsed[f"water_{name}"] = w
    elif odds_type in ("HDC", "EDC"):
        for k, name in (("H", "home"), ("A", "away")):
            dec, w = dec_water(out.get(k))
            parsed[f"decimal_{name}"] = dec
            parsed[f"water_{name}"] = w
    else:
        for k, name in (("H", "high"), ("L", "low")):
            dec, w = dec_water(out.get(k))
            parsed[f"decimal_{name}"] = dec
            parsed[f"water_{name}"] = w
    return parsed

def market_basis(books):
    pin = next((b for b in books if b["book"] in {"平*", "平博", "Pinnacle", "PINNACLE"}), None)
    if pin:
        return pin, "同一盤口的平*（平博／Pinnacle，Tipsme 轉寫）最新水位"
    if not books:
        return None, "無同一盤口外圍數字"
    if len(books) == 1:
        return books[0], f"同一盤口僅得 {books[0]['book']} 報價（非平*），樣本很薄"
    mid = {
        "book": "外圍中位",
        "line": books[0]["line"],
        "home": round(median([b["home"] for b in books]), 3),
        "away": round(median([b["away"] for b in books]), 3),
    }
    return mid, "同一盤口外圍莊家中位（已剔除馬*、最小值、最大值及空白）"

def parse_next_data(html: bytes | str) -> dict:
    text = html.decode("utf-8", "replace") if isinstance(html, bytes) else html
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', text)
    if not m:
        raise ValueError("no __NEXT_DATA__")
    return json.loads(m.group(1))

def recompute():
    old = json.loads((ROOT / "comparisons.json").read_text())
    official_by_id = {}
    for p in sorted(RAW.glob("odds_*.json")):
        if p.name.endswith(".fetched_at.txt"):
            continue
        data = json.loads(p.read_text())
        for m in (data.get("data") or {}).get("matches") or []:
            mid = m.get("id")
            if mid not in official_by_id:
                official_by_id[mid] = m
            else:
                # each odds-type batch only carries its own foPools; merge them
                official_by_id[mid]["foPools"] = (
                    (official_by_id[mid].get("foPools") or []) + (m.get("foPools") or [])
                )

    out = []
    for c in old:
        mid = c["id"]
        rawm = official_by_id.get(mid) or {}
        had = extract_pool(rawm, "HAD")
        hdc = extract_pool(rawm, "HDC")
        hil = extract_pool(rawm, "HIL")
        overseas = c.get("overseas")
        notes = []
        if overseas and overseas.get("tipsme_id"):
            tid = overseas["tipsme_id"]
            html_path = RAW / f"tipsme_{tid}.body"
            if html_path.exists():
                mnd = parse_next_data(html_path.read_bytes())
                odds_resp = (mnd.get("props") or {}).get("pageProps", {}).get("oddsResponse") or {}
                hdp = odds_resp.get("hdpDetails") or []
                last_upd = odds_resp.get("lastUpdatedTime")
                if hdc and hdc.get("line_label"):
                    books = tipsme_books_for_line(hdp, line_value(hdc.get("condition_raw")))
                    basis, basis_note = market_basis(books)
                else:
                    books, basis, basis_note = [], None, "馬會未有可用讓球主盤"
                overseas = dict(overseas)
                overseas.update({
                    "lastUpdatedTime": last_upd,
                    "books_same_line": books,
                    "basis": basis,
                    "basis_note": basis_note,
                })
            else:
                notes.append("Tipsme 賽事頁本地快取缺失。")
        else:
            notes.append("未在 Tipsme 公開賽事表對上同一場，故無外圍讓球比較。")
            overseas = None

        label_home = label_away = None
        market_note = None
        if hdc and overseas and overseas.get("basis"):
            b = overseas["basis"]
            d_h = None if hdc.get("water_home") is None else round(hdc["water_home"] - b["home"], 3)
            d_a = None if hdc.get("water_away") is None else round(hdc["water_away"] - b["away"], 3)
            label_home = {"label": water_tag(d_h), "hk_water": hdc.get("water_home"), "market_water": b["home"], "diff": d_h}
            label_away = {"label": water_tag(d_a), "hk_water": hdc.get("water_away"), "market_water": b["away"], "diff": d_a}
            market_note = overseas.get("basis_note")
            if (hdc.get("inplay") or c["status"] not in ("PREEVENT", "MATCHVOIDED")) and overseas.get("lastUpdatedTime"):
                notes.append("此場已開賽或非賽前盤：馬會數字為當下報價，Tipsme／外圍可能仍是開賽前最後一報，時間不完全相同。")

        nc = dict(c)
        nc.update({
            "official_had": had,
            "official_hdc": hdc,
            "official_hil": hil,
            "overseas": overseas,
            "label_home": label_home,
            "label_away": label_away,
            "notes": notes,
            "market_basis": market_note,
        })
        out.append(nc)
    out.sort(key=lambda x: (x.get("kickOff") or "", x.get("frontEndId") or ""))
    (ROOT / "comparisons.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def esc(s) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )

def odds_cell(v) -> str:
    if v is None or v == "":
        return "—"
    if isinstance(v, float):
        return f"{v:.2f}".rstrip("0").rstrip(".") if v != int(v) else f"{v:.2f}" if v < 10 else str(int(v)) if v == int(v) else f"{v:.2f}"
    return esc(v)

def fmt_dec(v) -> str:
    if v is None:
        return "—"
    return f"{v:.2f}"

def fmt_w(v) -> str:
    if v is None:
        return "—"
    return f"{v:.2f}"

def badge(label: str | None) -> str:
    if not label:
        return '<span class="badge muted">無比較</span>'
    cls = {"高水": "high", "低水": "low", "近水": "near", "無外圍": "muted"}.get(label, "muted")
    return f'<span class="badge {cls}">{esc(label)}</span>'

def section_for(title: str, comps: list, empty: str) -> str:
    if not comps:
        return f'<section class="block"><h2>{esc(title)}</h2><p class="empty">{esc(empty)}</p></section>'
    cards = "\n".join(render_card(c) for c in comps)
    return f'<section class="block"><h2>{esc(title)}</h2><div class="cards">{cards}</div></section>'

def render_card(c: dict) -> str:
    had, hdc, hil = c.get("official_had") or {}, c.get("official_hdc") or {}, c.get("official_hil") or {}
    lh, la = c.get("label_home") or {}, c.get("label_away") or {}
    ov = c.get("overseas") or {}
    score = c.get("score") or {}
    if isinstance(score, (list, tuple)):
        score = {"homeScore": score[0] if len(score) > 0 else None,
                 "awayScore": score[1] if len(score) > 1 else None}
    score_s = ""
    if score and (score.get("homeScore") is not None):
        score_s = f'<span class="score">{score.get("homeScore")}–{score.get("awayScore")}</span>'
    st = c.get("status")
    st_cls = "pre" if st == "PREEVENT" else ("void" if st == "MATCHVOIDED" else "live")
    ko = fmt_ko(c.get("kickOff"))
    off_upd = hdc.get("updateAt") or had.get("updateAt") or hil.get("updateAt")
    os_upd = ov.get("lastUpdatedTime")
    basis = c.get("market_basis") or (ov.get("basis_note") if ov else "未對上外圍公開頁")

    hdc_rows = ""
    if hdc:
        hdc_rows = f"""
        <tr>
          <th>讓球 {esc(hdc.get("line_label") or "—")}</th>
          <td>{fmt_dec(hdc.get("decimal_home"))}<small>水位 {fmt_w(hdc.get("water_home"))}</small></td>
          <td class="dim">—</td>
          <td>{fmt_dec(hdc.get("decimal_away"))}<small>水位 {fmt_w(hdc.get("water_away"))}</small></td>
        </tr>"""
        if lh:
            hdc_rows += f"""
        <tr class="cmp">
          <th>外圍基準同盤</th>
          <td>{fmt_w(lh.get("market_water"))}<small>差 {lh.get("diff"):+.2f} {badge(lh.get("label"))}</small></td>
          <td class="dim">—</td>
          <td>{fmt_w(la.get("market_water"))}<small>差 {la.get("diff"):+.2f} {badge(la.get("label"))}</small></td>
        </tr>"""
    else:
        hdc_rows = '<tr><th>讓球</th><td colspan="3" class="dim">官方 GraphQL 未傳回仍開售的讓球主盤</td></tr>'

    had_row = ""
    if had:
        had_row = f"""
        <tr>
          <th>主客和</th>
          <td>{fmt_dec(had.get("decimal_home"))}</td>
          <td>{fmt_dec(had.get("decimal_draw"))}</td>
          <td>{fmt_dec(had.get("decimal_away"))}</td>
        </tr>"""
    hil_row = ""
    if hil:
        hil_row = f"""
        <tr>
          <th>大／細 {esc(hil.get("line_label") or "—")}</th>
          <td colspan="1">{fmt_dec(hil.get("decimal_high"))}<small>大 水位 {fmt_w(hil.get("water_high"))}</small></td>
          <td class="dim">—</td>
          <td>{fmt_dec(hil.get("decimal_low"))}<small>細 水位 {fmt_w(hil.get("water_low"))}</small></td>
        </tr>"""

    notes = "".join(f"<li>{esc(n)}</li>" for n in (c.get("notes") or []))
    tipsme_link = ""
    if ov.get("url"):
        tipsme_link = f'<a href="{esc(ov["url"])}" rel="noopener noreferrer">Tipsme 公開頁</a>'
    books = (ov.get("books_same_line") or []) if ov else []
    spread = ""
    if books:
        hs=[b["home"] for b in books]; als=[b["away"] for b in books]
        spread = (f'<p class="times">同一盤口外圍共 {len(books)} 間：主水位 {min(hs):.2f}–{max(hs):.2f}，'
                  f'客水位 {min(als):.2f}–{max(als):.2f}'
                  + ("。基準為中位，莊家之間差距較大，解讀高水時宜一併看區間。" if len(books)>=3 and (max(hs)-min(hs)>=0.15 or max(als)-min(als)>=0.15) and (ov.get("basis") or {}).get("book")=="外圍中位" else "。")
                  + "</p>")
    water_summary = ""
    if lh or la:
        water_summary = f'<div class="waterline">{esc(c["home_ch"])} {badge(lh.get("label"))}　{esc(c["away_ch"])} {badge(la.get("label"))}</div>'

    high_flag = "true" if ((lh.get("label") == "高水") or (la.get("label") == "高水")) else "false"
    search_text = " ".join([
        str(c.get("frontEndId") or ""),
        str(c.get("home_ch") or ""),
        str(c.get("away_ch") or ""),
        str(c.get("home_en") or ""),
        str(c.get("away_en") or ""),
        str(c.get("league") or ""),
    ]).lower()
    ko_date = (parse_kickoff(c.get("kickOff")) or now_hkt()).date().isoformat()
    return f"""<article class="card" id="{esc(c['frontEndId'])}" data-status="{esc(st or '')}" data-date="{esc(ko_date)}" data-league="{esc(c.get('league') or '')}" data-high="{high_flag}" data-search="{esc(search_text)}">
  <header class="card-h">
    <div>
      <p class="meta"><span class="id">{esc(c['frontEndId'])}</span> · {esc(c.get('league') or '')} · <time>{esc(ko)}</time></p>
      <h3>{esc(c['home_ch'])} <span class="vs">對</span> {esc(c['away_ch'])} {score_s}</h3>
      <p class="en">{esc(c.get('home_en') or '')} vs {esc(c.get('away_en') or '')}</p>
    </div>
    <span class="status {st_cls}">{esc(status_zh(st))}</span>
  </header>
  {water_summary}
  <div class="table-wrap" tabindex="0" role="region" aria-label="盤口比較">
  <table class="odds">
    <thead><tr><th></th><th>主</th><th>和</th><th>客</th></tr></thead>
    <tbody>
      {had_row}
      {hdc_rows}
      {hil_row}
    </tbody>
  </table>
  </div>
  <p class="basis">比較基準：{esc(basis or "—")}。馬會讓球／大細為十進制（含本金），香港盤水位＝十進制 − 1。外圍 Tipsme 報價已是水位。</p>
  <p class="times">官方盤口時間：{esc(fmt_ts(off_upd))}。外圍時間：{esc(fmt_ts(os_upd, assume_hkt=True) if os_upd else "無")}。{tipsme_link}</p>
  {spread}
  {f'<ul class="notes">{notes}</ul>' if notes else ''}
</article>
"""

def build_html(comps: list) -> str:
    generated = iso_hkt()
    # load fetch meta
    meta = {}
    mp = ROOT / "fetch-meta.json"
    if mp.exists():
        meta = json.loads(mp.read_text())
    official_from = "2026-11-30 18:01:00–18:01:10（香港時間）"
    tipsme_from = "2026-11-30 約 18:01–18:02（香港時間）"
    if meta.get("official_batches"):
        times = list(meta["official_batches"].values())
        official_from = times[0] + " 至 " + times[-1]
    if meta.get("finished_at_hkt"):
        tipsme_from = meta.get("generated_at_hkt", "") + " 至 " + meta["finished_at_hkt"]

    voided, live, upcoming_tonight, acl, later = [], [], [], [], []
    cutoff_acl_start = datetime(2026, 12, 1, 12, 0, tzinfo=HKT)
    dawn = datetime(2026, 12, 1, 12, 0, tzinfo=HKT)
    now = now_hkt()
    for c in comps:
        st = c.get("status")
        ko = parse_kickoff(c.get("kickOff"))
        if st == "MATCHVOIDED":
            voided.append(c)
        elif st and st != "PREEVENT":
            live.append(c)
        elif ko and ko.date() == datetime(2026, 11, 30, tzinfo=HKT).date() or (ko and ko < cutoff_acl_start and ko.date() == datetime(2026, 12, 1, tzinfo=HKT).date()):
            upcoming_tonight.append(c)
        elif ko and ko.date() == datetime(2026, 12, 1, tzinfo=HKT).date():
            acl.append(c)
        else:
            later.append(c)

    # high water list (pre-event only, with comparison)
    highs = []
    for c in comps:
        if c.get("status") != "PREEVENT":
            continue
        for side, key, team in (("主", "label_home", c["home_ch"]), ("客", "label_away", c["away_ch"])):
            lab = c.get(key) or {}
            if lab.get("label") == "高水":
                highs.append((c, side, team, lab, (c.get("official_hdc") or {}).get("line_label")))
    highs.sort(key=lambda x: (-(x[3].get("diff") or 0), x[0].get("kickOff") or ""))

    high_items = []
    for c, side, team, lab, line in highs[:12]:
        high_items.append(
            f'<li><a href="#{esc(c["frontEndId"])}">{esc(fmt_ko(c["kickOff"]))} · {esc(c["match"])} · {esc(side)}隊 {esc(team)} · {esc(line)} · '
            f'馬會水位 {fmt_w(lab.get("hk_water"))}／外圍 {fmt_w(lab.get("market_water"))}（差 {lab.get("diff"):+.2f}）</a></li>'
        )
    high_html = "<ul class='highlist'>" + "\n".join(high_items) + "</ul>" if high_items else "<p class='empty'>今次擷取未見符合＋0.05 或以上的高水盤。</p>"

    n_hdc = sum(1 for c in comps if c.get("official_hdc"))
    n_os = sum(1 for c in comps if (c.get("overseas") or {}).get("basis"))

    statuses = sorted({c.get("status") or "" for c in comps})
    dates = sorted({(parse_kickoff(c.get("kickOff")) or now_hkt()).date().isoformat() for c in comps})
    status_options = '<option value="all">全部狀態</option>' + ''.join(
        f'<option value="{esc(s)}">{esc(status_zh(s))}</option>' for s in statuses
    )
    date_options = '<option value="all">全部日期</option>' + ''.join(
        f'<option value="{esc(d)}">{esc(d)}</option>' for d in dates
    )
    filters_html = f'''<section class="filters" aria-label="篩選賽事">
      <h2>篩選賽事</h2>
      <div class="filter-grid">
        <label>搜尋<input id="match-search" type="search" placeholder="隊名、聯賽、編號" autocomplete="off"></label>
        <label>狀態<select id="status-filter">{status_options}</select></label>
        <label>日期<select id="date-filter">{date_options}</select></label>
        <label class="check"><input type="checkbox" id="high-only"> 只看高水</label>
        <button type="button" id="high-water-btn" class="filter-btn" aria-pressed="false">高水</button>
        <button type="button" id="reset-filters">重設</button>
      </div>
      <p id="filter-count" aria-live="polite" class="filter-count">顯示全部 {len(comps)} 場</p>
    </section>'''

    script_html = """  <script>
    (function () {
      const cards = Array.from(document.querySelectorAll('.card'));
      const sections = Array.from(document.querySelectorAll('main .block'));
      const search = document.getElementById('match-search');
      const statusFilter = document.getElementById('status-filter');
      const dateFilter = document.getElementById('date-filter');
      const highOnly = document.getElementById('high-only');
      const highWaterBtn = document.getElementById('high-water-btn');
      const reset = document.getElementById('reset-filters');
      const count = document.getElementById('filter-count');
      function apply() {
        const q = (search.value || '').trim().toLowerCase();
        const status = statusFilter.value;
        const date = dateFilter.value;
        let visible = 0;
        cards.forEach(card => {
          const ok = (!q || (card.dataset.search || '').includes(q)) &&
            (status === 'all' || card.dataset.status === status) &&
            (date === 'all' || card.dataset.date === date) &&
            (!highOnly.checked || card.dataset.high === 'true');
          card.hidden = !ok;
          if (ok) visible++;
        });
        sections.forEach(section => {
          const sectionCards = section.querySelectorAll('.card');
          if (sectionCards.length) {
            section.hidden = !Array.from(sectionCards).some(card => !card.hidden);
          }
        });
        count.textContent = '顯示 ' + visible + ' / ' + cards.length + ' 場';
      }
      [search, statusFilter, dateFilter, highOnly].forEach(el => el.addEventListener('input', apply));
      highWaterBtn.addEventListener('click', function () {
        highOnly.checked = !highOnly.checked;
        highWaterBtn.setAttribute('aria-pressed', highOnly.checked ? 'true' : 'false');
        apply();
      });
      reset.addEventListener('click', function () {
        search.value = '';
        statusFilter.value = 'all';
        dateFilter.value = 'all';
        highOnly.checked = false;
        highWaterBtn.setAttribute('aria-pressed', 'false');
        apply();
      });
      apply();
    })();
  </script>"""
    return f"""<!DOCTYPE html>
<html lang="zh-HK">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>⚽ 馬會足智彩高低水對比 · 14 日測試</title>
  <meta name="description" content="香港馬會足智彩讓球盤與外圍亞洲盤同一盤口水位對比。資料時間以香港時間標示。">
  <meta name="robots" content="noindex, nofollow">
  <style>
    :root {{
      --paper: #f3efe4;
      --ink: #1c1916;
      --muted: #5e584f;
      --rule: #d2c9b6;
      --band: #14261f;
      --cream: #f7f3ea;
      --high-bg: #d7efe4;
      --high: #0c5b40;
      --low-bg: #f3d7d4;
      --low: #8d1d1d;
      --near-bg: #ece6d8;
      --near: #4f4a42;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{ margin: 0; padding: 0; background: var(--paper); color: var(--ink);
      font-family: "Noto Sans TC", "PingFang HK", "Hiragino Sans CNS", "Source Han Sans TC", "Microsoft JhengHei", sans-serif;
      line-height: 1.55; }}
    a {{ color: #154c3a; }}
    header.top {{ background: var(--band); color: var(--cream); padding: 2rem 1.25rem 1.6rem; }}
    header.top .wrap, main.wrap, footer.wrap {{ max-width: 1100px; margin: 0 auto; }}
    header.top p.kicker {{ letter-spacing: .18em; font-size: .72rem; text-transform: uppercase; margin: 0 0 .4rem; color: #c9d7cf; }}
    header.top h1 {{ font-family: "Noto Serif TC", "Source Han Serif TC", "Songti TC", "PMingLiU", serif;
      font-weight: 700; font-size: clamp(1.6rem, 3vw, 2.2rem); margin: 0 0 .5rem; line-height: 1.25; }}
    header.top .lead, header.top .stamp {{ margin: .25rem 0; color: #dce6e0; font-size: .95rem; }}
    header.top .stamp strong {{ color: #fff; }}
    main.wrap {{ padding: 1.5rem 1.25rem 3rem; }}
    .intro, .method {{ background: #fffdf7; border: 1px solid var(--rule); padding: 1rem 1.1rem; margin: 0 0 1.25rem; }}
    .method h2, .block h2 {{ font-family: "Noto Serif TC", "Source Han Serif TC", serif; font-size: 1.15rem; margin: 0 0 .6rem; }}
    .method ul {{ margin: .3rem 0 .2rem 1.1rem; padding: 0; color: var(--muted); font-size: .92rem; }}
    .block {{ margin: 2rem 0; }}
    .cards {{ display: grid; gap: 1rem; }}
    .card {{ background: #fffdf7; border: 1px solid var(--rule); padding: 1rem 1.05rem 1.1rem; }}
    .card-h {{ display: flex; justify-content: space-between; gap: 1rem; align-items: flex-start; }}
    .card-h h3 {{ margin: .15rem 0; font-size: 1.2rem; font-family: "Noto Serif TC", "Source Han Serif TC", serif; }}
    .card-h .vs {{ color: var(--muted); font-weight: 500; }}
    .card-h .en, .card-h .meta {{ margin: 0; color: var(--muted); font-size: .82rem; }}
    .id {{ font-variant-numeric: tabular-nums; letter-spacing: .02em; }}
    .score {{ display: inline-block; margin-left: .4rem; font-variant-numeric: tabular-nums; }}
    .status {{ flex: none; font-size: .78rem; padding: .15rem .5rem; border: 1px solid var(--rule); }}
    .status.pre {{ background: var(--high-bg); color: var(--high); border-color: #b7d8c8; }}
    .status.live {{ background: var(--low-bg); color: var(--low); border-color: #e0b4b0; }}
    .status.void {{ background: var(--near-bg); color: var(--near); }}
    .waterline {{ margin: .7rem 0 .5rem; }}
    .badge {{ display: inline-block; padding: .05rem .4rem; font-size: .75rem; font-weight: 700; letter-spacing: .04em; }}
    .badge.high {{ background: var(--high-bg); color: var(--high); }}
    .badge.low {{ background: var(--low-bg); color: var(--low); }}
    .badge.near {{ background: var(--near-bg); color: var(--near); }}
    .badge.muted {{ background: #e8e4da; color: var(--muted); }}
    table.odds {{ width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: .92rem; margin: .3rem 0; }}
    table.odds th, table.odds td {{ text-align: left; padding: .4rem .35rem; border-top: 1px solid var(--rule); vertical-align: top; }}
    table.odds thead th {{ font-size: .75rem; color: var(--muted); font-weight: 600; border-top: none; }}
    table.odds tbody th {{ width: 34%; font-weight: 600; }}
    table.odds small {{ display: block; color: var(--muted); font-weight: 400; }}
    table.odds .dim {{ color: var(--muted); }}
    .basis, .times, .notes, .empty {{ font-size: .8rem; color: var(--muted); margin: .4rem 0 0; }}
    .notes {{ margin-left: 1rem; }}
    .highlist {{ margin: 0; padding-left: 1.15rem; }}
    .highlist li {{ margin: .25rem 0; }}
    footer {{ border-top: 1px solid var(--rule); padding: 1.5rem 1.25rem 2.5rem; color: var(--muted); font-size: .8rem; }}
      .filters {{ background: #fffdf7; border: 1px solid var(--rule); padding: 1rem 1.05rem; margin: 0 0 1.25rem; }}
    .filter-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: .6rem; align-items: end; }}
    .filter-grid label {{ display: grid; gap: .25rem; font-size: .85rem; color: var(--muted); }}
    .filter-grid input, .filter-grid select {{ font: inherit; padding: .45rem .5rem; border: 1px solid var(--rule); background: #fff; color: var(--ink); }}
    .filter-grid .check {{ display: flex; align-items: center; gap: .4rem; padding: .45rem 0; }}
    .filter-grid button {{ padding: .45rem .75rem; border: 1px solid var(--band); background: var(--band); color: var(--cream); cursor: pointer; }}
    .filter-count {{ margin-top: .5rem; }}
    .table-wrap {{ overflow-x: auto; -webkit-overflow-scrolling: touch; border: 1px solid var(--rule); }}
    table.odds {{ min-width: 520px; border-collapse: separate; border-spacing: 0; }}
    table.odds thead th {{ position: sticky; top: 0; background: #fffdf7; z-index: 1; }}
    table.odds tbody th {{ position: sticky; left: 0; background: #fffdf7; z-index: 0; }}
    @media (max-width: 640px) {{
      .card-h {{ flex-direction: column; gap: .4rem; }}
      table.odds tbody th {{ width: 30%; }}
      .table-wrap {{ border: none; }}
    }}
  </style>
</head>
<body>
  <header class="top">
    <div class="wrap">
      <p class="kicker">14 日測試　2026-11-30 至 2026-12-14</p>
      <h1>⚽ 馬會足智彩高低水對比</h1>
      <p class="lead">官方讓球盤對同一盤口外圍亞洲盤水位。只標盤口對比，不是派彩保證，實際以馬會公布為準。</p>
      <p class="stamp">頁面生成：<strong>{esc(generated)}</strong><br>
      官方 GraphQL 擷取：<strong>{esc(official_from)}</strong><br>
      Tipsme 公開頁擷取：<strong>{esc(tipsme_from)}</strong><br>
      本頁共 {len(comps)} 場；其中 {n_hdc} 場有官方讓球主盤，{n_os} 場完成同一盤口外圍比較。</p>
    </div>
  </header>
  <main class="wrap">
    <section class="method">
      <h2>讀法</h2>
      <ul>
        <li>只比較「同一讓球盤口」的香港盤水位。馬會 currentOdds 為十進制（含本金），水位＝十進制 − 1；Tipsme 公開頁報價已是水位。</li>
        <li>外圍基準優先用同一盤口的平*（平博／Pinnacle，Tipsme 轉寫）；若無平*，則用同一盤口外圍莊家中位（剔除馬*、最小值、最大值及空白）。</li>
        <li>馬會水位 − 外圍基準：高於或等於 ＋0.05 為<b>高水</b>（對投注者較優）；低於或等於 −0.05 為<b>低水</b>；其間為<b>近水</b>。</li>
        <li>來源：馬會公開 GraphQL（https://info.cld.hkjc.com/graphql/base/，HAD／HDC／HIL），以及 Tipsme 公開賽事頁（https://tipsme.hk/ 及各場 /match/{{id}}/odds）。不用需金鑰的 REST API。</li>
        <li>官方盤口的 updateAt 是 GraphQL 傳回的時間，部分未開賽場次可能較舊；外圍 Tipsme 的 lastUpdatedTime 無時區標示，按香港時間解讀。兩組時間未必相同，開賽後尤其明顯。</li>
      </ul>
    </section>
    {filters_html}
    <section class="block">
      <h2>本次高水一覽（未開賽、同一盤口差 ≥ ＋0.05）</h2>
      {high_html}
    </section>
    {section_for("今日已開賽或進行中", live, "目前沒有進行中的場次。")}
    {section_for("今晚至明日中午前未開賽", upcoming_tonight, "這時段沒有未開賽場次。")}
    {section_for("12 月 1 日下午及晚上（亞冠精英盃等）", acl, "這時段沒有場次。")}
    {section_for("12 月 2 日及之後", later, "未有更後場次。")}
    {section_for("作廢場次", voided, "沒有作廢場次。")}
  </main>
  <footer>
    <div class="wrap">
      <p>此頁為 14 日測試用每日對比快照，資料可能在開賽前變動。高低水是盤口對比標籤，並非投注建議，亦不保證派彩。請以馬會官方公布及投注時賠率為準。</p>
      <p>唔好用此頁代替官方投注站。測試期至 2026 年 12 月 14 日。</p>
    </div>
  </footer>
  {script_html}
</body>
</html>
"""


def terminal_redirect_html() -> str:
    """terminal.html is now a redirect: the Terminal UI lives at index.html.

    Kept as a file (rather than deleted) so old links/bookmarks keep working.
    """
    return """<!DOCTYPE html>
<html lang="zh-HK">
<head>
<meta charset="utf-8">
<title>馬會足智彩高低水對比（14 日測試）</title>
<meta http-equiv="refresh" content="0; url=index.html">
<link rel="canonical" href="index.html">
<meta name="robots" content="noindex,nofollow">
</head>
<body>
<p>已搬去 <a href="index.html">馬會足智彩高低水對比（14 日測試）</a>。</p>
</body>
</html>
"""


def write_worker(html: str) -> None:
    """Write the generated HTML snapshot to src/snapshot.js.

    src/worker_kv.js is the hand-maintained API layer (see the file header)
    and is NOT overwritten by this script — it imports the snapshot from here.
    wrangler.toml is likewise source-controlled now, so the KV binding and any
    routes survive regeneration.
    """
    src = ROOT / "src"
    src.mkdir(parents=True, exist_ok=True)
    # JSON-encode the HTML so it is a safe JS string
    literal = json.dumps(html, ensure_ascii=False)
    (src / "snapshot.js").write_text(
        "// GENERATED by generate_site.py — do not edit by hand.\n"
        "// The daily HTML snapshot served at / by src/worker.js.\n"
        f"export const HTML = {literal};\n",
        encoding="utf-8",
    )
    # NOTE: wrangler.toml used to be rewritten here, which silently dropped the
    # D1 binding and any custom routes. It is now maintained in the repo.
    wrangler = ROOT / "wrangler.toml"
    if not wrangler.exists():
        wrangler.write_text(
            """name = "hkjc-odds-14day"
main = "src/worker.js"
compatibility_date = "2026-11-30"
""",
            encoding="utf-8",
        )


def main():
    comps = recompute()
    legacy_html = build_html(comps)

    # Phase 5: the light Tabler UI is the page served at /. Built from the
    # same comparisons plus odds_history.json / latest_report.json.
    # render_page takes the history dict so the 14-day tab can render.
    page = None
    try:
        import render_ui
        history = render_ui.load_history(ROOT / "odds_history.json")
        report = render_ui.load_report(ROOT / "latest_report.json")
        model = render_ui.build_model(comps, history, report)
        try:
            meta = json.loads((ROOT / "fetch-meta.json").read_text(encoding="utf-8"))
        except Exception:
            meta = {}
        page = render_ui.render_page(model, meta, history)
        # terminal.html is a redirect to index.html (old Terminal filename).
        (ROOT / "terminal.html").write_text(terminal_redirect_html(), encoding="utf-8")
        print("terminal.html redirect written",
              "matches", len(model["matches"]), "movers", len(model["movers"]))
    except Exception as e:
        import traceback
        print("TERMINAL UI FAIL", type(e).__name__, str(e)[:200])
        traceback.print_exc()

    html = page or legacy_html
    (ROOT / "index.html").write_text(html, encoding="utf-8")
    # the worker's / route serves whatever snapshot.js holds, so it must be
    # written *after* the UI is decided or / shows a stale page
    write_worker(html)
    # reprint high water after 两/兩 fix
    print("Recomputed. High-water PREEVENT:")
    for c in comps:
        if c.get("status") != "PREEVENT":
            continue
        for side, key, team in (("主", "label_home", c["home_ch"]), ("客", "label_away", c["away_ch"])):
            lab = c.get(key) or {}
            if lab.get("label") == "高水":
                line = (c.get("official_hdc") or {}).get("line_label")
                print(c["frontEndId"], c["kickOff"], c["match"], side, team, line, lab, c.get("market_basis"))
        # also show newly compared previously missing
    print("\nPreviously missing labels after 两/兩 fix (tonight/tomorrow):")
    for c in comps:
        ko = (c.get("kickOff") or "")[:10]
        if ko in ("2026-11-30", "2026-12-01"):
            hdc = c.get("official_hdc") or {}
            print(c["frontEndId"], c["match"], hdc.get("line_label"), c.get("label_home"), c.get("label_away"), c.get("market_basis"))
    print("Wrote", ROOT / "index.html", "bytes", (ROOT / "index.html").stat().st_size)
    print("Wrote worker", (ROOT / "src" / "worker.js").stat().st_size)


if __name__ == "__main__":
    main()
