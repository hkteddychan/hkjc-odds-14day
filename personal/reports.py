"""Traditional Chinese text reports. Analysis only, not a staking advice."""
from __future__ import annotations

from typing import Any

DISCLAIMER = "只作盤口分析，不是投注建議，亦非香港賽馬會或 Polymarket 的官方網站。"


def _n(value, digits=2) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _signed(value) -> str:
    if value is None:
        return "—"
    return f"{float(value):+.2f}"


def grade_match(match: dict) -> tuple[str, str]:
    had = match.get("had") or {}
    hdc = match.get("hdc") or {}
    has_had = had.get("home") is not None
    has_hdc = hdc.get("line") not in (None, "—") and hdc.get("home_water") is not None
    compared = hdc.get("comparison") == "有比較"
    pre = match.get("status") == "PREEVENT"
    if has_had and has_hdc and compared and pre:
        return "甲", "賽前，主客和、讓球及同一盤口外圍基準齊全"
    if has_had or has_hdc:
        why = "有馬會賠率"
        if not compared:
            why += "，讓球未有同一盤口外圍比較"
        if not pre:
            why += "，已非賽前盤"
        return "乙", why
    return "丙", "未有可用主客和或讓球賠率"


def match_report(match: dict, changes: list[dict] | None = None) -> dict[str, Any]:
    grade, reason = grade_match(match)
    had = match.get("had") or {}
    hdc = match.get("hdc") or {}
    hil = match.get("hil") or {}
    home_l = hdc.get("home") or {}
    away_l = hdc.get("away") or {}
    paras = [
        (
            f"【{match.get('id')}】{match.get('home')} 對 {match.get('away')}"
            f"（{match.get('league') or '—'}）"
        ),
        (
            f"開賽 {match.get('kickoff_label') or '—'}，狀態 {match.get('status_zh') or '—'}。"
            + (
                f" 比分 {match['score']['home']}–{match['score']['away']}。"
                if (match.get("score") or {}).get("home") is not None
                else ""
            )
        ),
        f"級別 {grade}等：{reason}。",
    ]
    if had.get("home") is not None:
        probs = had.get("probs") or [None, None, None]
        paras.append(
            "主客和（十進制，含水）"
            f" 主 {_n(had.get('home'))}、和 {_n(had.get('draw'))}、客 {_n(had.get('away'))}。"
            f" 隱含概率約 {_pct(probs[0])} / {_pct(probs[1])} / {_pct(probs[2])}（未除去水）。"
            f" 馬會更新 {had.get('update_label') or '—'}。"
        )
    else:
        paras.append("主客和：這次快照未有報價。")

    if hdc.get("line"):
        paras.append(
            f"讓球 {hdc.get('line')}（條件 {hdc.get('condition') or '—'}）。"
            f" 主隊水位 {_n(hdc.get('home_water'))}"
            + _label_clause(home_l)
            + f"；客隊水位 {_n(hdc.get('away_water'))}"
            + _label_clause(away_l)
            + "。"
        )
        if hdc.get("comparison") == "有比較":
            paras.append(
                f"外圍基準：{hdc.get('basis_note') or '—'}。"
                f" 基準 {hdc.get('basis_book') or '—'} "
                f"主 {_n(hdc.get('market_home'))}／客 {_n(hdc.get('market_away'))}。"
                f" 外圍報價時間 {hdc.get('overseas_update_label') or '—'}；"
                f"馬會讓球更新 {hdc.get('update_label') or '—'}。"
            )
            for note in hdc.get("time_notes") or []:
                paras.append(note)
            if hdc.get("flat_high_side"):
                paras.append(f"平手盤的高水在{hdc['flat_high_side']}隊。")
        else:
            paras.append(hdc.get("basis_note") or "讓球未有同一盤口外圍比較。")
    else:
        paras.append("讓球：這次快照未有主盤。")

    paras.append(
        f"入球大細 {hil.get('line') or '—'}："
        f"大 {_n(hil.get('high'))}／細 {_n(hil.get('low'))}。"
        f" {hil.get('note') or '無比較。'}"
    )

    parsed = [p for p in match.get("pools") or [] if p.get("state") == "已解析"]
    named = [p for p in match.get("pools") or [] if p.get("state") == "未解析"]
    raw = [p for p in match.get("pools") or [] if p.get("state") == "只見代碼"]
    paras.append(
        f"盤種：已解析 {len(parsed)} 項（{'、'.join(p.get('name') or p['code'] for p in parsed) or '無'}）。"
        f" 已點名但未解析 {len(named)} 項（{'、'.join(p.get('name') or p['code'] for p in named) or '無'}）。"
        f" 其餘只見開售代碼 {len(raw)} 項，未逐項核實中文名同賠率。"
    )

    moves = [c for c in (changes or []) if c.get("kind") == "改水"]
    opens = [c for c in (changes or []) if c.get("kind") == "開盤"]
    if opens:
        bits = "；".join(
            f"{c['side']}隊{c['field']} {_n(c.get('to'))}（{c.get('at') or '—'}）" for c in opens[:4]
        )
        paras.append(f"本庫最早報價（未必係馬會真正開盤）：{bits}。")
    if moves:
        bits = "；".join(
            f"{c['side']}隊{c['field']} {_n(c.get('from'))} → {_n(c.get('to'))}（{c.get('at') or '—'}）"
            for c in moves[-6:]
        )
        paras.append(f"其後輪詢見到改水 {len(moves)} 次，最近：{bits}。這是偵測時間，不是逐口時鐘。")
    else:
        paras.append("本庫未見這場在兩次輪詢之間改水；不能因此說馬會沒有改過價。")

    conclusion = _conclusion(match)
    paras.append(conclusion)
    paras.append(DISCLAIMER)
    return {
        "grade": grade,
        "grade_reason": reason,
        "paragraphs": paras,
        "text": "\n".join(paras),
    }


def _label_clause(label: dict) -> str:
    if not label or not label.get("label") or label.get("label") == "無外圍":
        return "（無比較）"
    return f"（{label['label']} {_signed(label.get('diff'))}）"


def _pct(value) -> str:
    if value is None:
        return "—"
    return f"{round(float(value) * 100):.0f}%"


def _conclusion(match: dict) -> str:
    hdc = match.get("hdc") or {}
    highs = []
    for side, key in (("主", "home"), ("客", "away")):
        label = hdc.get(key) or {}
        if label.get("label") == "高水":
            highs.append(f"{side}隊高水 {_signed(label.get('diff'))}")
        elif label.get("label") == "低水":
            highs.append(f"{side}隊低水 {_signed(label.get('diff'))}")
    if highs and hdc.get("comparison") == "有比較":
        return "對照：" + "，".join(highs) + "。高水只表示馬會水位高過所選外圍基準，不是預測勝出。"
    if match.get("had", {}).get("home") is not None:
        return "這場有馬會賠率，但讓球未有可用的同一盤口外圍對照。"
    return "這場未有足夠賠率做對照。"


def day_report(matches: list[dict], date: str, *, as_of: str) -> dict[str, Any]:
    rows = [m for m in matches if m.get("date") == date]
    high = []
    for m in rows:
        hdc = m.get("hdc") or {}
        for side, key in (("主", "home"), ("客", "away")):
            label = hdc.get(key) or {}
            if label.get("label") == "高水":
                high.append(
                    f"{m['id']} {m['home']} 對 {m['away']} {hdc.get('line') or ''} "
                    f"{side}隊 {_signed(label.get('diff'))}"
                )
    compared = sum(1 for m in rows if (m.get("hdc") or {}).get("comparison") == "有比較")
    with_odds = sum(1 for m in rows if (m.get("had") or {}).get("home") is not None or (m.get("hdc") or {}).get("line"))
    settled = [m for m in rows if m.get("settled")]
    paras = [
        f"【{date} 賽日報告】快照時間 {as_of}。",
        f"當日場次 {len(rows)}，其中有賠率 {with_odds}，讓球有同一盤口比較 {compared}，已完場 {len(settled)}。",
    ]
    if high:
        paras.append("高水（未把已開賽場次剔除時以快照標籤為準）：")
        paras.extend(f"－ {line}" for line in high[:30])
    else:
        paras.append("這一日的快照未見讓球高水。")
    if settled:
        bits = "；".join(
            f"{m['home']} {m['score']['home']}–{m['score']['away']} {m['away']}"
            for m in settled
            if (m.get("score") or {}).get("home") is not None
        )
        paras.append(f"復盤：已完場 {bits or '無比分'}。樣本不足以總結一日策略。")
    else:
        paras.append("復盤：這一日尚未有已確認完場場次。")
    paras.append(DISCLAIMER)
    return {"date": date, "paragraphs": paras, "text": "\n".join(paras)}


def market_report(market: dict) -> dict[str, Any]:
    outcomes = market.get("outcomes") or []
    bits = "、".join(
        f"{o.get('name')} {_pct(o.get('price'))}" for o in outcomes
    ) or "未有價格"
    move = market.get("price_move")
    move_txt = "這次收集只有一個價，未能計算自上次收集以來的變動。"
    if move:
        move_txt = (
            f"相對上一次收集，首個選項價格由 {_pct(move.get('from'))} 到 {_pct(move.get('to'))}。"
        )
    day = market.get("change_1d")
    day_txt = ""
    if day is not None:
        day_txt = f" Gamma 所報一日價格變動 {float(day):+.3f}（沿用來源欄位，未再驗證）。"
    bucket = "香港非體育" if market.get("bucket") == "hk_non_sport" else "香港體育相關"
    paras = [
        f"【預測市場 {market.get('id')}】{market.get('question') or market.get('event_title')}",
        f"分類 {bucket}。關聯程度：{market.get('relevance') or '—'}。",
        f"價格：{bits}。成交量 {_n(market.get('volume'), 0)}，流動性 {_n(market.get('liquidity'), 0)}。",
        f"截止 {market.get('end_label') or '—'}。狀態 {'已結束' if market.get('closed') else '未結束'}。",
        move_txt + day_txt,
        "沒有落注、錢包或訂單功能。價格是公開讀數，不是概率預測的保證。",
        DISCLAIMER,
    ]
    return {"paragraphs": paras, "text": "\n".join(paras), "grade": "參考"}
