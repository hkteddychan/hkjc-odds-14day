#!/usr/bin/env python3
"""render_ui.py — Dark-mode Racing Terminal UI for hkjc-odds-14day.

Renders a self-contained, mobile-first, zero-build HTML page (Phase 4 of
Issue #1) from the same `comparisons` list that generate_site.py already
builds. Nothing here touches the network: the page is static output, with
optional D1 API calls at runtime that degrade gracefully when offline.

Design system
  bg #0B0F19 | card #111827 | border #1F2937 | tabular-nums everywhere
  emerald #10B981 sharp drop | rose #F43F5E sharp drift | amber #F59E0B watch

Tabs
  1 即時賠率      race pills + runner table + inline SVG sparklines + watchlist
  2 異動雷達      cross-race movers, filters >20% / <5倍 / 心水
  3 賽後報告      KPI cards + Traditional Chinese narrative
  4 歷史與回測    /api/history + /api/backtest forms

The page works with zero backend: tabs 1-3 are fully static, tab 4 falls back
to a clear "需要 D1" notice when the API is unavailable.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

HKT = timezone(timedelta(hours=8))


def esc(s) -> str:
    if s is None:
        return ""
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def fnum(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def parse_ko(s):
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=HKT)
    return dt.astimezone(HKT)


def drop_pct(open_odds, close_odds):
    """Positive = price shortened (money came in)."""
    if not open_odds or not close_odds or open_odds <= 0:
        return None
    return (open_odds - close_odds) / open_odds * 100.0


def movement_class(pct):
    if pct is None:
        return "mv-flat"
    if pct >= 20:
        return "mv-hot"      # sharp drop
    if pct >= 8:
        return "mv-warm"     # moderate backing
    if pct <= -25:
        return "mv-cold"     # sharp drift
    if pct <= -8:
        return "mv-cool"
    return "mv-flat"


def fmt_pct(pct):
    if pct is None:
        return "—"
    return f"{pct:+.1f}%"


def fmt_odds(v):
    return "—" if v is None else f"{v:.2f}"


# --------------------------------------------------------------------------- #
# loaders
# --------------------------------------------------------------------------- #

def load_history(path: Path) -> dict:
    """Group odds_history.json snapshots by (race_id, horse_no), time-ordered.

    Returns {} when the file is missing so the UI simply renders without
    sparklines instead of failing.
    """
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}
    rows = raw.get("snapshots") if isinstance(raw, dict) else raw
    if not isinstance(rows, list):
        return {}
    grouped: dict[tuple[str, int], list[dict]] = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        rid = r.get("race_id")
        no = r.get("horse_no")
        if rid is None or no is None:
            continue
        try:
            no_int = int(no)
        except (TypeError, ValueError):
            continue
        grouped.setdefault((str(rid), no_int), []).append(r)
    for snaps in grouped.values():
        snaps.sort(key=lambda x: str(x.get("captured_at") or ""))
    return grouped


def load_report(path: Path) -> dict:
    """Load latest_report.json; {} when absent or malformed."""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


# --------------------------------------------------------------------------- #
# data shaping
# --------------------------------------------------------------------------- #

def build_model(comps: list[dict], history: dict | None = None,
                report: dict | None = None) -> dict:
    """Normalise comparisons.json into the view model the page renders."""
    history = history or {}
    matches = []
    for c in comps:
        had = c.get("official_had") or {}
        hdc = c.get("official_hdc") or {}
        hil = c.get("official_hil") or {}
        ov = c.get("overseas") or {}
        cons = ov.get("consensus") or {}
        ko = parse_ko(c.get("kickOff"))
        raw_score = c.get("score")
        score: dict = raw_score if isinstance(raw_score, dict) else {}
        race_id = str(c.get("frontEndId") or c.get("id") or "")
        league = c.get("league") or c.get("league_en") or "未分類"

        sides = []
        for no, side, name in ((1, "主", c.get("home_ch")), (2, "客", c.get("away_ch"))):
            win = fnum(had.get(f"decimal_{'home' if no == 1 else 'away'}"))
            place = fnum(hdc.get(f"decimal_{'home' if no == 1 else 'away'}"))
            snaps = history.get((race_id, no)) or []
            open_o = fnum(snaps[0].get("win_odds")) if snaps else None
            close_o = fnum(snaps[-1].get("win_odds")) if snaps else None
            # fall back to HKJC's own opening/current pair when only one sweep exists
            pct = drop_pct(open_o, close_o) if (open_o and close_o and len(snaps) > 1) else None
            sides.append({
                "no": no, "side": side, "name": name or "",
                "win": win, "place": place,
                "implied": (100.0 / win) if win and win > 1 else None,
                "open": open_o, "close": close_o, "pct": pct,
                "trail": [fnum(s.get("win_odds")) for s in snaps][-24:],
            })
        # price rank inside the match (1 = favourite)
        priced = [(s["implied"] or 0, s["no"]) for s in sides if s["implied"]]
        priced.sort(reverse=True)
        rank = {no: i + 1 for i, (_p, no) in enumerate(priced)}
        for s in sides:
            s["rank"] = rank.get(s["no"])

        home_w = fnum(had.get("water_home"))
        away_w = fnum(had.get("water_away"))
        ov_home = fnum(cons.get("median_home"))
        diff_h = (home_w - ov_home) if (home_w is not None and ov_home is not None) else None
        hs = score.get("homeScore")
        as_ = score.get("awayScore")

        # ---- 亞洲盤(讓球)高低水 ---- label_home/label_away 由 generate_site.py 產出，
        # 內含 label / hk_water / market_water / diff。平手盤(cond ~ 0/0)兩隊同線，
        # 高水必須標明屬邊一隊，故加 is_flat flag + 各自 diff。
        cond_raw = str(hdc.get("condition_raw") or "")
        try:
            _parts = [float(p) for p in cond_raw.replace("+", "").split("/")]
        except ValueError:
            _parts = []
        # 真·平手盤 = 所有讓球值都係 0.0（例如 "0.0" 或 "0.0/0.0"）。
        # 平/半 = "0.0/-0.5" 屬四分之一盤，唔係平手，唔可以當 flat。
        is_flat = bool(_parts) and all(p == 0.0 for p in _parts)
        lbl_home = c.get("label_home") or {}
        lbl_away = c.get("label_away") or {}
        hdc_diff_home = lbl_home.get("diff")
        hdc_diff_away = lbl_away.get("diff")
        # 平手盤下誰是高水：比較兩邊 hk 水位，高者勝
        # 邊一隊係高水：優先用「高水」標籤；兩隊都唔係高水就比較馬會水位
        high_side = None
        if lbl_home.get("label") == "高水":
            high_side = "home"
        elif lbl_away.get("label") == "高水":
            high_side = "away"
        elif lbl_home.get("hk_water") is not None and lbl_away.get("hk_water") is not None:
            high_side = "home" if lbl_home["hk_water"] > lbl_away["hk_water"] else "away"
        flat_high_side = high_side

        matches.append({
            "race_id": race_id,
            "league": league,
            "match": c.get("match") or "",
            "home_ch": c.get("home_ch") or "",
            "away_ch": c.get("away_ch") or "",
            "ko": ko.strftime("%m-%d %H:%M") if ko else "—",
            "ko_iso": ko.isoformat() if ko else "",
            "status": c.get("status") or "",
            "settled": bool(c.get("settled")),
            "score": (f"{hs}–{as_}" if hs is not None else None),
            "had_line": had.get("line_label") or "—",
            "had_open": fnum(had.get("decimal_home")),
            "hdc_line": hdc.get("line_label") or "—",
            "hil_line": hil.get("line_label") or "—",
            "ov_line": ov.get("matched_line") or "—",
            "ov_home": fnum(cons.get("median_home")),
            "ov_away": fnum(cons.get("median_away")),
            "n_books": cons.get("n_books") or 0,
            "diff_home": diff_h,
            "lbl_home": lbl_home,
            "lbl_away": lbl_away,
            "is_flat": is_flat,
            "flat_high_side": flat_high_side,
            "high_side": high_side,
            "notes": c.get("notes") or [],
            "sides": sides,
        })
    matches.sort(key=lambda m: (m["ko_iso"] or ""))

    # cross-race movers feed
    movers = []
    for m in matches:
        for s in m["sides"]:
            if s["pct"] is None:
                continue
            movers.append({
                "race_id": m["race_id"], "match": m["match"], "league": m["league"],
                "ko": m["ko"], "name": s["name"], "side": s["side"],
                "side_no": s["no"], "rank": s.get("rank"),
                "open": s["open"], "close": s["close"], "pct": s["pct"],
                "win": s["win"], "implied": s["implied"],
            })
    movers.sort(key=lambda x: -x["pct"])
    return {"matches": matches, "movers": movers, "report": report or {}}


# --------------------------------------------------------------------------- #
# html
# --------------------------------------------------------------------------- #

CSS = """
:root{
  --bg:#0B0F19; --card:#111827; --card2:#0F1523; --line:#1F2937;
  --ink:#E5E7EB; --dim:#9CA3AF; --faint:#6B7280;
  --emerald:#10B981; --rose:#F43F5E; --amber:#F59E0B; --sky:#38BDF8;
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;padding:0;background:var(--bg);color:var(--ink);
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans HK",
  "PingFang HK","Microsoft JhengHei",Roboto,sans-serif;
  font-size:15px;line-height:1.5}
body{padding-bottom:72px}
.num{font-variant-numeric:tabular-nums;font-feature-settings:"tnum" 1}
.wrap{max-width:1080px;margin:0 auto;padding:0 12px}

/* sticky top bar */
.top{position:sticky;top:0;z-index:40;background:rgba(11,15,25,.94);
  backdrop-filter:blur(12px);border-bottom:1px solid var(--line)}
.top-row{display:flex;align-items:center;gap:10px;padding:10px 12px;max-width:1080px;margin:0 auto}
.brand{font-weight:700;letter-spacing:.02em;font-size:15px;white-space:nowrap}
.brand span{color:var(--emerald)}
.spacer{flex:1}
.pill{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--dim);
  background:var(--card);border:1px solid var(--line);border-radius:999px;padding:4px 10px}
.dot{width:7px;height:7px;border-radius:50%;background:var(--emerald);
  box-shadow:0 0 0 0 rgba(16,185,129,.6);animation:pulse 2.4s infinite}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(16,185,129,.5)}
  70%{box-shadow:0 0 0 7px rgba(16,185,129,0)}100%{box-shadow:0 0 0 0 rgba(16,185,129,0)}}
select{background:var(--card);color:var(--ink);border:1px solid var(--line);
  border-radius:9px;padding:6px 9px;font-size:13px;max-width:56vw}

/* tabs */
.tabs{display:flex;gap:4px;overflow-x:auto;padding:0 12px 8px;max-width:1080px;margin:0 auto;
  scrollbar-width:none}
.tabs::-webkit-scrollbar{display:none}
.tab{flex:0 0 auto;border:1px solid var(--line);background:var(--card);color:var(--dim);
  border-radius:10px;padding:7px 13px;font-size:13px;font-weight:600;cursor:pointer;
  transition:.15s;white-space:nowrap}
.tab.on{background:linear-gradient(180deg,#132033,#0E1726);color:#fff;
  border-color:#2A4A6B;box-shadow:0 0 0 1px rgba(56,189,248,.25) inset}
.panel{display:none;padding-top:12px}
.panel.on{display:block}

/* race pills */
.pills{display:flex;gap:7px;overflow-x:auto;padding:2px 0 10px;scrollbar-width:none}
.pills::-webkit-scrollbar{display:none}
.rpill{flex:0 0 auto;border:1px solid var(--line);background:var(--card);color:var(--dim);
  border-radius:9px;padding:6px 11px;font-size:12px;font-weight:600;cursor:pointer}
.rpill.on{color:#0B0F19;background:var(--sky);border-color:var(--sky);font-weight:700}

/* cards */
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;
  padding:13px;margin-bottom:11px}
.card.done{border-color:#1E3B33}
.mhead{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;margin-bottom:3px}
.teams{font-weight:700;font-size:15px;letter-spacing:.01em}
.score{background:#0A2A22;color:var(--emerald);border:1px solid #14483A;
  border-radius:7px;padding:1px 8px;font-weight:700;font-size:13px}
.meta{color:var(--faint);font-size:11.5px;display:flex;gap:9px;flex-wrap:wrap;margin-bottom:10px}
.meta b{color:var(--dim);font-weight:600}

/* runner table */
table{width:100%;border-collapse:collapse}
th,td{padding:6px 4px;text-align:right;font-size:13px;border-bottom:1px solid #161E2E}
th{color:var(--faint);font-weight:600;font-size:11px;text-transform:uppercase;letter-spacing:.05em}
th:first-child,td:first-child{text-align:left}
tbody tr:last-child td{border-bottom:none}
tbody tr.exp{cursor:pointer}
tbody tr.exp:hover{background:#0D1421}
.team{display:flex;align-items:center;gap:7px}
.rank{width:17px;height:17px;border-radius:5px;background:#182234;color:var(--faint);
  font-size:10px;font-weight:700;display:grid;place-items:center;flex:0 0 auto}
.rank.fav{background:#0A2A22;color:var(--emerald);border:1px solid #14483A}
.star{cursor:pointer;color:#2A3446;font-size:14px;line-height:1;user-select:none}
.star.on{color:var(--amber);text-shadow:0 0 8px rgba(245,158,11,.55)}

/* movement pills */
.mv{display:inline-block;min-width:56px;text-align:center;border-radius:6px;
  padding:2px 6px;font-size:12px;font-weight:700}
.mv-hot{background:#06281F;color:var(--emerald);border:1px solid #0F4A38}
.mv-warm{background:#0A2419;color:#34D399;border:1px solid #12402E}
.mv-flat{background:#151B28;color:var(--faint);border:1px solid #212B3D}
.mv-cool{background:#2A1220;color:#FB7185;border:1px solid #4A1B2B}
.mv-cold{background:#31101C;color:var(--rose);border:1px solid #5A1425}

/* sparkline */
.spark{display:block}

/* kpi */
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:13px}
.kpi{background:linear-gradient(180deg,#131C2C,#0E1520);border:1px solid var(--line);
  border-radius:13px;padding:12px}
.kpi .k{color:var(--faint);font-size:11px;text-transform:uppercase;letter-spacing:.06em}
.kpi .v{font-size:21px;font-weight:800;margin-top:3px}
.kpi .s{color:var(--dim);font-size:11.5px;margin-top:2px}
.pos{color:var(--emerald)} .neg{color:var(--rose)} .warn{color:var(--amber)}

/* narrative */
.narr{background:var(--card2);border:1px solid var(--line);border-radius:13px;padding:14px;
  white-space:pre-wrap;font-size:13.5px;line-height:1.75;color:#CBD5E1}

/* forms */
.row{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:9px}
input,button.btn{background:var(--card);border:1px solid var(--line);color:var(--ink);
  border-radius:10px;padding:9px 11px;font-size:13px;font-family:inherit}
input{flex:1;min-width:110px}
input:focus{outline:none;border-color:#2A4A6B;box-shadow:0 0 0 3px rgba(56,189,248,.12)}
button.btn{cursor:pointer;font-weight:700;background:linear-gradient(180deg,#17293F,#101A29);
  border-color:#2A4A6B;color:#DBEAFE}
button.btn:active{transform:translateY(1px)}
.btn.on{background:var(--emerald);color:#000;}
.hint{color:var(--faint);font-size:11.5px;margin:2px 0 10px}
/* 亞洲盤高低水標籤 */
.wtag{display:inline-block;font-size:11px;font-weight:600;line-height:1;padding:3px 7px;border-radius:5px;margin-left:4px;white-space:nowrap}
.wtag.high{background:rgba(16,185,129,.18);color:var(--emerald);border:1px solid rgba(16,185,129,.4)}
.wtag.low{background:rgba(244,63,94,.16);color:var(--rose);border:1px solid rgba(244,63,94,.38)}
.wtag.near{background:rgba(107,114,128,.18);color:var(--dim);border:1px solid rgba(107,114,128,.35)}
.wflat{display:inline-block;font-size:10.5px;padding:2px 6px;border-radius:4px;margin-left:6px;background:rgba(56,189,248,.16);color:var(--sky);border:1px solid rgba(56,189,248,.35);white-space:nowrap}
.flatbanner{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:12.5px;padding:6px 9px;margin-top:6px;border-radius:7px;background:rgba(56,189,248,.08);border:1px solid rgba(56,189,248,.22);color:var(--ink)}
.flatbanner b{color:var(--sky)}
.h2hline{display:inline-flex;align-items:baseline;gap:5px;margin:0 8px}
.h2hwater{font-size:12px;color:var(--dim)}
.h2hdiff{font-size:12px;font-weight:600}
.out{background:var(--card2);border:1px solid var(--line);border-radius:11px;padding:11px;
  font-size:12.5px;color:#CBD5E1;overflow-x:auto;white-space:pre-wrap}
.empty{color:var(--faint);text-align:center;padding:26px 10px;font-size:13px}
.foot{color:var(--faint);font-size:11px;text-align:center;padding:18px 12px 8px;line-height:1.7}
a{color:var(--sky);text-decoration:none}
"""

JS = r"""
const DATA = window.__DATA__;
const WKEY = 'hkjc14_watch_v1';
let watch = new Set();
try { watch = new Set(JSON.parse(localStorage.getItem(WKEY) || '[]')); } catch(e) {}
function saveWatch(){ try{ localStorage.setItem(WKEY, JSON.stringify([...watch])); }catch(e){} }
function keyOf(m, s){ return m.race_id + ':' + s.no; }
function isWatched(m, s){ return watch.has(keyOf(m, s)); }

function sparkline(vals, w, h){
  const pts = (vals||[]).filter(v => typeof v === 'number' && isFinite(v));
  if (pts.length < 2) return '<span style="color:#374151">·</span>';
  const min = Math.min(...pts), max = Math.max(...pts);
  const span = (max - min) || 1;
  const step = w / (pts.length - 1);
  let d = '';
  pts.forEach((v, i) => {
    const x = (i * step).toFixed(1);
    const y = (h - ((v - min) / span) * (h - 3) - 1.5).toFixed(1);
    d += (i ? ' L' : 'M') + x + ',' + y;
  });
  // falling price = money coming in -> emerald; rising = rose
  const trend = pts[pts.length-1] - pts[0];
  const col = trend < 0 ? '#10B981' : (trend > 0 ? '#F43F5E' : '#6B7280');
  return '<svg class="spark" width="'+w+'" height="'+h+'" viewBox="0 0 '+w+' '+h+'">' +
    '<path d="'+d+'" fill="none" stroke="'+col+'" stroke-width="1.6" ' +
    'stroke-linejoin="round" stroke-linecap="round"/></svg>';
}

function mvClass(p){ if(p===null||p===undefined) return 'mv-flat';
  if(p>=20) return 'mv-hot'; if(p>=8) return 'mv-warm';
  if(p<=-25) return 'mv-cold'; if(p<=-8) return 'mv-cool'; return 'mv-flat'; }
function fmtPct(p){ return (p===null||p===undefined) ? '—' : (p>0?'+':'') + p.toFixed(1) + '%'; }
function o(v){ return (v===null||v===undefined) ? '—' : Number(v).toFixed(2); }
function esc(s){ return String(s==null?'':s).replace(/[&<>"']/g, c =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }

/* ---------- tab 1 : live odds ---------- */
let curLgFilter = '__all';
let highWaterFilter = 'all';
function renderRacePills(){
  const box = document.getElementById('pills');
  const leagues = [...new Set(DATA.matches.map(m => m.league))];
  let html = '<button class="rpill on" data-lg="__all">全部</button>';
  leagues.forEach(lg => { html += '<button class="rpill" data-lg="'+esc(lg)+'">'+esc(lg)+'</button>'; });
  box.innerHTML = html;
  box.querySelectorAll('.rpill').forEach(b => b.onclick = () => {
    box.querySelectorAll('.rpill').forEach(x => x.classList.remove('on'));
    b.classList.add('on');
    curLgFilter = b.dataset.lg;
    renderMatches(curLgFilter);
  });

  const btnHighWater = document.getElementById('btnHighWater');
  if (btnHighWater) {
    btnHighWater.onclick = () => {
      highWaterFilter = highWaterFilter === 'all' ? 'high' : 'all';
      btnHighWater.setAttribute('aria-pressed', highWaterFilter === 'high');
      btnHighWater.classList.toggle('on', highWaterFilter === 'high');
      renderMatches(curLgFilter);
    };
  }
}

function renderMatches(filter){
  const box = document.getElementById('matches');
  let rows = DATA.matches;
  if(filter && filter !== '__all') rows = rows.filter(m => m.league === filter);
  if(highWaterFilter === 'high') rows = rows.filter(m => m.diff_home != null && m.diff_home >= 0.05);
  if(!rows.length){ box.innerHTML = '<div class="empty">此聯賽暫無賽事。</div>'; return; }
  box.innerHTML = rows.map(m => {
    const done = m.settled && m.score;
    const body = m.sides.map(s => {
      const w = isWatched(m, s);
      const pct = s.pct;
      return '<tr class="exp" data-race="'+esc(m.race_id)+'" data-no="'+s.no+'">' +
        '<td><div class="team"><span class="star'+(w?' on':'')+'" data-k="'+esc(keyOf(m,s))+'">★</span>' +
        '<span class="rank'+(s.rank===1?' fav':'')+'">'+(s.rank||'–')+'</span>' +
        '<span>'+esc(s.name)+'</span></div></td>' +
        '<td class="num">'+o(s.win)+'</td>' +
        '<td class="num">'+(s.implied? s.implied.toFixed(1)+'%' : '—')+'</td>' +
        '<td class="num">'+o(s.open)+'</td>' +
        '<td><span class="mv '+mvClass(pct)+'">'+fmtPct(pct)+'</span></td>' +
        '<td>'+sparkline(s.trail, 62, 20)+'</td></tr>';
    }).join('');
    return '<div class="card'+(done?' done':'')+'">' +
      '<div class="mhead"><span class="teams">'+esc(m.home_ch)+' <span style="color:#4B5563">vs</span> '+esc(m.away_ch)+'</span>' +
      (m.score? '<span class="score num">'+esc(m.score)+'</span>' : '') + '</div>' +
      '<div class="meta"><span><b>'+esc(m.ko)+'</b></span><span>'+esc(m.league)+'</span>' +
        '<span>主客和 '+esc(m.had_line)+'</span><span>讓球 '+esc(m.hdc_line)+'</span>' +
        (m.ov_line!=='—'? '<span>外圍 '+esc(m.ov_line)+' · '+m.n_books+' 家</span>':'') +
        (m.diff_home!==null && m.diff_home!==undefined ?
          '<span class="'+(m.diff_home>=0.05?'pos':(m.diff_home<=-0.05?'neg':''))+'">水位差 '+(m.diff_home>=0?'+':'')+Number(m.diff_home).toFixed(2)+'</span>':'') +
      '</div>' +
      '<table><thead><tr><th>球隊</th><th>主客和</th><th>隱含</th><th>開盤</th><th>異動</th><th>走勢</th></tr></thead>' +
      '<tbody>'+body+'</tbody></table></div>';
  }).join('');

  box.querySelectorAll('.star').forEach(st => st.onclick = ev => {
    ev.stopPropagation();
    const k = st.dataset.k;
    if(watch.has(k)){ watch.delete(k); st.classList.remove('on'); }
    else { watch.add(k); st.classList.add('on'); }
    saveWatch();
  });
  box.querySelectorAll('tr.exp').forEach(tr => tr.onclick = () => openChart(tr.dataset.race));
}

function openChart(raceId){
  const m = DATA.matches.find(x => x.race_id === raceId);
  if(!m) return;
  const box = document.getElementById('chartbox');
  const series = m.sides.map(s => ({name: s.name, vals: s.trail}));
  box.innerHTML = '<div class="card"><div class="mhead"><span class="teams">'+
    esc(m.home_ch)+' vs '+esc(m.away_ch)+'</span><span class="meta" style="margin:0">賠率走勢</span></div>'+
    multiLine(series, 660, 180)+
    '<div class="hint" style="margin-top:6px">綠線下跌＝有錢入；紅線上升＝回飛。</div></div>';
  box.scrollIntoView({behavior:'smooth', block:'nearest'});
}

function multiLine(series, w, h){
  const all = series.flatMap(s => (s.vals||[]).filter(v => typeof v==='number'));
  if(all.length < 4) return '<div class="empty">未夠賠率時間序列（需要至少兩次抓取）。</div>';
  const min = Math.min(...all), max = Math.max(...all), span = (max-min)||1;
  const pad = 8, iw = w - pad*2, ih = h - pad*2;
  const cols = ['#38BDF8','#F59E0B','#10B981','#F43F5E'];
  let paths = '', legend = '';
  series.forEach((s, si) => {
    const vals = (s.vals||[]).filter(v => typeof v==='number');
    if(vals.length < 2) return;
    const step = iw / (vals.length - 1);
    let d = '';
    vals.forEach((v, i) => {
      const x = (pad + i*step).toFixed(1);
      const y = (pad + ih - ((v-min)/span)*ih).toFixed(1);
      d += (i?' L':'M') + x + ',' + y;
    });
    const c = cols[si % cols.length];
    paths += '<path d="'+d+'" fill="none" stroke="'+c+'" stroke-width="2" stroke-linejoin="round"/>';
    legend += '<span style="color:'+c+';font-size:11.5px;margin-right:12px">■ '+esc(s.name)+'</span>';
  });
  return '<svg width="100%" height="'+h+'" viewBox="0 0 '+w+' '+h+'" preserveAspectRatio="none">'+
    '<rect x="'+pad+'" y="'+pad+'" width="'+iw+'" height="'+ih+'" fill="none" stroke="#1F2937"/>'+
    paths+'</svg><div style="margin-top:4px">'+legend+'</div>';
}

/* ---------- tab 2 : movers ---------- */
let moverFilter = 'all';
function renderMovers(){
  const box = document.getElementById('movers');
  let rows = DATA.movers.slice();
  if(moverFilter === 'drop20') rows = rows.filter(x => x.pct >= 20);
  // "獨贏 <5倍" should isolate actual short-priced favourites, not every runner
  // under 5.0 (which is most of them). rank===1 pins it to the market leader.
  if(moverFilter === 'short') rows = rows.filter(x => x.close && x.close < 5 && x.rank === 1);
  if(moverFilter === 'watch') rows = rows.filter(x => watch.has(x.race_id + ':' + x.side_no));
  if(!rows.length){ box.innerHTML = '<div class="empty">無符合條件的異動。</div>'; return; }
  box.innerHTML = rows.slice(0, 60).map(x =>
    '<div class="card"><div class="mhead"><span class="teams">'+esc(x.name)+'</span>'+
    '<span class="mv '+mvClass(x.pct)+'">'+fmtPct(x.pct)+'</span>'+
    (x.rank===1? '<span class="rank fav">1</span>' : '')+'</div>'+
    '<div class="meta"><span>'+esc(x.match)+'</span><span>'+esc(x.league)+'</span>'+
    '<span>'+esc(x.ko)+'</span><span>'+esc(x.side)+'</span></div>'+
    '<div class="num" style="font-size:13px;color:#9CA3AF">開 '+o(x.open)+' → 現 '+o(x.close)+'</div></div>'
  ).join('');
}

/* ---------- tab 4 : history / backtest ---------- */
async function api(path){
  const r = await fetch(path, {headers:{'accept':'application/json'}});
  const j = await r.json();
  if(!r.ok || j.ok === false) throw new Error(j.error || ('HTTP '+r.status));
  return j;
}
async function runHistory(){
  const out = document.getElementById('histOut');
  const q = new URLSearchParams();
  const h = document.getElementById('qHorse').value.trim();
  const j = document.getElementById('qJockey').value.trim();
  const d = document.getElementById('qDrop').value.trim();
  if(!h && !j){ out.textContent = '請輸入球隊或聯賽。'; return; }
  if(h) q.set('horse', h);
  if(j) q.set('jockey', j);
  if(d) q.set('min_drop', d);
  out.textContent = '查詢中…';
  try{
    const j2 = await api('/api/history?' + q.toString());
    out.textContent = '共 ' + j2.count + ' 條　ROI ' +
      (j2.roi_pct===null?'—':j2.roi_pct.toFixed(1)+'%') + '\n' +
      (j2.items||[]).slice(0,20).map(it =>
        [it.race_date, it.horse_name, '開'+o(it.open_odds), '收'+o(it.close_odds),
         (it.drop_pct===null?'—':it.drop_pct.toFixed(1)+'%'),
         (it.placing!==null&&it.placing!==undefined?('排名 '+it.placing):'未結算')].join('  ')
      ).join('\n');
  }catch(e){ out.textContent = '未能連線 D1 API：' + e.message + '\n（靜態頁仍可看第 1–3 頁）'; }
}
async function runBacktest(){
  const out = document.getElementById('btOut');
  const q = new URLSearchParams();
  const d = document.getElementById('bDrop').value.trim();
  const m = document.getElementById('bMax').value.trim();
  if(d) q.set('min_drop', d);
  if(m) q.set('max_odds', m);
  out.textContent = '回測中…';
  try{
    const j = await api('/api/backtest?' + q.toString());
    out.textContent = '總投注 ' + j.total_bets + '　勝 ' + j.wins + '　位 ' + j.places +
      '\n勝率 ' + (j.win_strike_rate_pct===null?'—':j.win_strike_rate_pct.toFixed(1)+'%') +
      '　位置率 ' + (j.place_strike_rate_pct===null?'—':j.place_strike_rate_pct.toFixed(1)+'%') +
      '\n投注額 ' + j.staked + '　回收 ' + j.returned + '　盈虧 ' + j.pnl +
      '　ROI ' + (j.roi_pct===null?'—':j.roi_pct.toFixed(1)+'%');
  }catch(e){ out.textContent = '未能連線 D1 API：' + e.message + '\n（需要部署 Worker + D1 才有歷史回測）'; }
}

/* ---------- 讓球盤對比 (亞洲盤高低水) ---------- */
function wtagHtml(lbl){
  if(!lbl || !lbl.label) return '<span class="wtag near">無數據</span>';
  const cls = lbl.label === '高水' ? 'high' : (lbl.label === '低水' ? 'low' : 'near');
  const d = (typeof lbl.diff === 'number') ? ((lbl.diff>=0?'+':'')+lbl.diff.toFixed(2)) : '—';
  return '<span class="wtag '+cls+'">'+esc(lbl.label)+' '+d+'</span>';
}
function renderH2H(){
  const box = document.getElementById('h2hMatches');
  if(!box) return;
  // 過濾條件
  let rows = DATA.matches.filter(m => m.lbl_home && m.lbl_away && m.lbl_home.label && m.lbl_away.label);
  const hName = (document.getElementById('qH2HHome')||{}).value?.trim();
  const aName = (document.getElementById('qH2HAway')||{}).value?.trim();
  const minDrop = parseFloat((document.getElementById('qH2HDrop')||{}).value);
  if(hName) rows = rows.filter(m => (m.home_ch||'').includes(hName) || (m.away_ch||'').includes(aName||'\u0000'));
  if(aName) rows = rows.filter(m => (m.away_ch||'').includes(aName) || (m.home_ch||'').includes(hName||'\u0000'));
  if(!isNaN(minDrop)){
    rows = rows.filter(m => {
      const dh = Math.abs(m.lbl_home.diff||0), da = Math.abs(m.lbl_away.diff||0);
      return Math.max(dh,da) >= minDrop;
    });
  }
  if(!rows.length){ box.innerHTML = '<div class="empty">無符合條件嘅賽事。</div>'; return; }
  box.innerHTML = rows.map(m => {
    const hdcLine = m.hdc_line || '—';
    // 平手盤：兩隊同線，必須明示高水屬邊一隊
    // 高水隊伍：明示係邊一隊（平手盤時更加重要，兩隊同線）
    const hs = m.high_side;
    const hiName = hs === 'home' ? m.home_ch : m.away_ch;
    const hiLbl  = hs === 'home' ? m.lbl_home : m.lbl_away;
    const loName = hs === 'home' ? m.away_ch : m.home_ch;
    const loLbl  = hs === 'home' ? m.lbl_away : m.lbl_home;
    const hiW = hiLbl.hk_water, loW = loLbl.hk_water;
    const hiTag = hiLbl.label || '—';
    const loTag = loLbl.label || '—';
    let flatNote = '';
    if(m.is_flat){
      flatNote = '<div class="flatbanner">⚖️ <b>平手盤（兩隊同線）</b>　'+
        '高水：<b>'+esc(hiName||'?')+'</b> '+esc(hiTag)+' '+Number(hiW||0).toFixed(2)+
        '　｜　低水：<b>'+esc(loName||'?')+'</b> '+esc(loTag)+' '+Number(loW||0).toFixed(2)+'</div>';
    } else {
      flatNote = '<div class="flatbanner">📌 亞洲盤高水：<b>'+esc(hiName||'?')+'</b>（'+esc(hiTag)+'，水位 '+Number(hiW||0).toFixed(2)+'）</div>';
    }
    const homeTag = wtagHtml(m.lbl_home);
    const awayTag = wtagHtml(m.lbl_away);
    const hDiff = (typeof m.lbl_home.diff==='number') ? ((m.lbl_home.diff>=0?'+':'')+m.lbl_home.diff.toFixed(2)) : '—';
    const aDiff = (typeof m.lbl_away.diff==='number') ? ((m.lbl_away.diff>=0?'+':'')+m.lbl_away.diff.toFixed(2)) : '—';
    return '<div class="card"><div class="mhead"><span class="teams">'+esc(m.home_ch)+' <span style="color:#4B5563">vs</span> '+esc(m.away_ch)+'</span>'+
      (m.score? '<span class="score num">'+esc(m.score)+'</span>':'') +'</div>'+
      '<div class="meta"><span><b>'+esc(m.ko)+'</b></span><span>'+esc(m.league)+'</span>'+
        '<span class="h2hline">讓球 <b>'+esc(hdcLine)+'</b></span>'+
        (m.is_flat?'<span class="wflat">平手</span>':'')+
        '<span class="h2hwater">外圍線 '+esc(m.ov_line||'—')+' · '+m.n_books+' 家</span></div>'+
      flatNote +
      '<table><thead><tr><th>隊伍</th><th>水位</th><th>外圍基準</th><th>水位差</th><th>標籤</th></tr></thead><tbody>'+
      '<tr><td><b>'+esc(m.home_ch||'主')+'</b><span class="wflat">主隊</span>'+(hs==='home'?' <span class="wtag high">高水隊</span>':'')+'</td>'+
        '<td class="num">'+Number(m.lbl_home.hk_water||0).toFixed(2)+'</td>'+
        '<td class="num">'+(m.lbl_home.market_water!=null?Number(m.lbl_home.market_water).toFixed(2):'—')+'</td>'+
        '<td class="num '+(m.lbl_home.diff>=0.05?'pos':(m.lbl_home.diff<=-0.05?'neg':''))+'">'+hDiff+'</td>'+
        '<td>'+homeTag+'</td></tr>'+
      '<tr><td><b>'+esc(m.away_ch||'客')+'</b><span class="wflat">客隊</span>'+(hs==='away'?' <span class="wtag high">高水隊</span>':'')+'</td>'+
        '<td class="num">'+Number(m.lbl_away.hk_water||0).toFixed(2)+'</td>'+
        '<td class="num">'+(m.lbl_away.market_water!=null?Number(m.lbl_away.market_water).toFixed(2):'—')+'</td>'+
        '<td class="num '+(m.lbl_away.diff>=0.05?'pos':(m.lbl_away.diff<=-0.05?'neg':''))+'">'+aDiff+'</td>'+
        '<td>'+awayTag+'</td></tr>'+
      '</tbody></table></div>';
  }).join('');
}

/* ---------- tabs ---------- */
function showTab(id){
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('on', t.dataset.t === id));
  document.querySelectorAll('.panel').forEach(p => p.classList.toggle('on', p.id === 'p-' + id));
  window.scrollTo({top:0, behavior:'smooth'});
}

document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('.tab').forEach(t => t.onclick = () => showTab(t.dataset.t));
  document.querySelectorAll('[data-mf]').forEach(b => b.onclick = () => {
    document.querySelectorAll('[data-mf]').forEach(x => x.classList.remove('on'));
    b.classList.add('on'); moverFilter = b.dataset.mf; renderMovers();
  });
  renderRacePills(); renderMatches('__all'); renderMovers();
  renderH2H();
  const bh2h = document.getElementById('btnH2H'); if(bh2h) bh2h.onclick = renderH2H;
  document.getElementById('btnHist').onclick = runHistory;
  document.getElementById('btnBt').onclick = runBacktest;
});
"""


def render_page(model: dict, meta: dict | None = None) -> str:
    meta = meta or {}
    data_json = json.dumps(model, ensure_ascii=False, separators=(",", ":"))
    # guard against breaking out of the <script> block
    data_json = data_json.replace("</", "<\\/")

    report = model.get("report") or {}
    summary = report.get("summary") or {}
    narrative = report.get("narrative_zh") or ""

    def kpi(label, value, sub="", cls=""):
        return (f'<div class="kpi"><div class="k">{esc(label)}</div>'
                f'<div class="v num {cls}">{esc(value)}</div>'
                f'<div class="s">{esc(sub)}</div></div>')

    # KPIs are derived from post_race_report.py's summary, which uses fixed
    # keys (smart_money / false_favorites / side_leaderboard). Deriving here
    # keeps the report schema untouched.
    sm = summary.get("smart_money") or {}
    ff = summary.get("false_favorites") or {}
    sw = summary.get("stealth_winners") or {}
    settled_n = summary.get("settled_matches") or 0
    total_n = summary.get("matches") or 0

    roi = sm.get("roi_pct")
    roi_txt = f"{roi:+.1f}%" if isinstance(roi, (int, float)) else "—"
    roi_cls = "pos" if isinstance(roi, (int, float)) and roi > 0 else (
        "neg" if isinstance(roi, (int, float)) and roi < 0 else "")
    sr = sm.get("strike_rate_pct")
    sr_txt = f"{sr:.0f}% 命中" if isinstance(sr, (int, float)) else "未有揀選"

    kpi_html = ('<div class="kpis">'
                + kpi("聰明錢 ROI", roi_txt,
                      f"{sm.get('wins', 0)}/{sm.get('bets', 0)} 注 · {sr_txt}", roi_cls)
                + kpi("大熱倒灶", str(ff.get("count", 0)), "低於 2.8 倍熱門落敗")
                + kpi("冷門起飛", str(sw.get("count", 0)), "回飛 25% 仍勝出")
                + kpi("已結算賽事", f"{settled_n}/{total_n}", "當日全部場次")
                + '</div>')

    gen = meta.get("generated_at_hkt") or datetime.now(HKT).strftime("%Y-%m-%d %H:%M")
    n_matches = len(model.get("matches") or [])
    n_movers = len(model.get("movers") or [])
    leagues = sorted({m["league"] for m in (model.get("matches") or [])})

    lg_opts = "".join(f'<option value="{esc(x)}">{esc(x)}</option>' for x in leagues)

    return f"""<!DOCTYPE html>
<html lang="zh-HK">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>⚽ 賽馬雷達 · 足智彩盤口情報</title>
<meta name="description" content="香港馬會足智彩與外圍亞洲盤即時賠率對比、異動雷達、賽後報告與策略回測。">
<meta name="theme-color" content="#0B0F19">
<meta name="robots" content="noindex,nofollow">
<style>{CSS}</style>
</head>
<body>

<div class="top">
  <div class="top-row">
    <div class="brand">⚽ 賽馬<span>雷達</span></div>
    <div class="spacer"></div>
    <span class="pill"><span class="dot"></span>即時</span>
    <select id="meetingSel" title="聯賽篩選">{lg_opts}</select>
  </div>
  <div class="tabs">
    <button class="tab on" data-t="live">即時賠率</button>
    <button class="tab" data-t="radar">異動雷達</button>
    <button class="tab" data-t="report">賽後報告</button>
    <button class="tab" data-t="hist">歷史與回測</button>
    <button class="tab" data-t="h2h">讓球盤對比</button>
  </div>
</div>

<div class="wrap">

  <div class="panel on" id="p-live">
    <div class="pills" id="pills"></div>
    <div class="row" style="margin-top:8px"><button class="btn" id="btnHighWater" aria-pressed="false">⚽ 只看高水</button></div>
    <div id="matches"></div>
    <div id="chartbox"></div>
  </div>

  <div class="panel" id="p-radar">
    <div class="row" style="margin-bottom:11px">
      <button class="btn on" data-mf="all">全部異動</button>
      <button class="btn" data-mf="drop20">跌幅 &gt;20%</button>
      <button class="btn" data-mf="short">獨贏 &lt;5倍</button>
      <button class="btn" data-mf="watch">心水馬</button>
    </div>
    <div id="movers"></div>
  </div>

  <div class="panel" id="p-report">
    {kpi_html}
    <div class="narr">{esc(narrative) if narrative else "尚未有賽後報告。當日賽事全部結算後會自動生成。"}</div>
    <div class="hint" style="margin-top:9px">報告由 post_race_report.py 產生，資料來源為馬會官方賽果。</div>
  </div>

  <div class="panel" id="p-hist">
  <div class="panel" id="p-h2h">
    <div class="row" style="margin-top:11px">
      <button class="btn on" data-h2h="all">全部異動</button>
      <button class="btn" data-h2h="drop20">跌幅 >20%</button>
      <button class="btn" data-h2h="short">獨贏 <5倍</button>
      <button class="btn" data-h2h="watch">心水馬</button>
    </div>
    <div class="row" style="margin-top:11px">
      <input type="text" id="qH2HHome" placeholder="主隊/主馬名">
      <input type="text" id="qH2HAway" placeholder="客隊/客馬名">
      <input type="text" id="qH2HDrop" placeholder="最小跌幅 %" style="max-width:120px">
      <button class="btn" id="btnH2H">查詢對比</button>
    </div>
    <div class="row" style="margin-top:11px">
      <div id="h2hMatches"></div>
    </div>
    <div class="hint" style="margin-top:9px">
      顯示每隊的官方亞洲盤（HKJC）與海外盤（Tipsme/Pinnacle）的讓球線，以及高水/低水/近水標籤。
    </div>
  </div>
    <div class="card">
      <div class="mhead"><span class="teams">歷史搜尋</span></div>
      <div class="row">
        <input id="qHorse" placeholder="球隊 / 馬名（部分符合）">
        <input id="qJockey" placeholder="主/客 HOME / AWAY">
        <input id="qDrop" placeholder="最小跌幅 %" style="max-width:120px">
      </div>
      <div class="row"><button class="btn" id="btnHist">查詢 D1</button></div>
      <div class="hint">搜尋歷史 runners、賠率異動、名次與平注 ROI。</div>
      <div class="out" id="histOut">未查詢。</div>
    </div>

    <div class="card">
      <div class="mhead"><span class="teams">策略回測</span></div>
      <div class="row">
        <input id="bDrop" placeholder="最小跌幅 %" value="25" style="max-width:140px">
        <input id="bMax" placeholder="最高賠率" value="10" style="max-width:140px">
      </div>
      <div class="row"><button class="btn" id="btnBt">執行回測</button></div>
      <div class="hint">平注 $100：追蹤由開盤至收市跌幅達門檻的球隊。</div>
      <div class="out" id="btOut">未執行。</div>
    </div>
  </div>

  <div class="foot">
    共 {n_matches} 場 · {n_movers} 個賠率異動 · 更新 {esc(gen)}（香港時間）<br>
    資料來源：馬會 GraphQL 公開盤口、Tipsme 公開頁。只作盤口分析，並非投注建議。
  </div>
</div>

<script>window.__DATA__ = {data_json};</script>
<script>{JS}</script>
</body>
</html>"""
