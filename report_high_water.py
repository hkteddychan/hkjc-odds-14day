#!/usr/bin/env python3
"""Report high-water / low-water picks from the latest comparisons.json.

Water diff convention: diff = HKJC water - overseas water.
  diff >= +0.10  -> 高水 (HKJC offers notably better than market)
  diff <= -0.10  -> 低水

Prints a compact plain-text report for Telegram.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path("/opt/data/hkjc-odds-14day")
THRESH = 0.10


def kickoff_label(s: str | None) -> str:
    if not s:
        return "—"
    d = s.replace("T", " ").replace("Z", "")
    try:
        return d[:16]
    except Exception:
        return s


def main() -> None:
    comp = json.loads((ROOT / "comparisons.json").read_text(encoding="utf-8"))
    meta = {}
    mp = ROOT / "fetch-meta.json"
    if mp.exists():
        meta = json.loads(mp.read_text(encoding="utf-8"))

    alerts = []
    for c in comp:
        hdc = c.get("official_hdc") or {}
        line = hdc.get("line_label") or ""
        for side, key in (("主", "label_home"), ("客", "label_away")):
            lab = c.get(key) or {}
            diff = lab.get("diff")
            if diff is None:
                continue
            if diff >= THRESH or diff <= -THRESH:
                alerts.append({
                    "id": c.get("frontEndId"),
                    "match": c.get("match"),
                    "league": c.get("league"),
                    "kickoff": kickoff_label(c.get("kickOff")),
                    "line": line,
                    "side": side,
                    "label": lab.get("label"),
                    "hk_water": lab.get("hk_water"),
                    "market_water": lab.get("market_water"),
                    "diff": diff,
                })

    alerts.sort(key=lambda a: -abs(a["diff"]))

    n_total = len(comp)
    n_hdc = sum(1 for c in comp if c.get("official_hdc"))
    n_os = sum(1 for c in comp if c.get("overseas"))
    n_lab = sum(1 for c in comp if c.get("label_home") or c.get("label_away"))

    lines = []
    lines.append(f"📊 HKJC 14 日賠率更新（{meta.get('generated_at_hkt', '—')}）")
    lines.append(f"總場數 {n_total}｜有讓球盤 {n_hdc}｜外圍配對 {n_os}｜水位標籤 {n_lab}")
    lines.append("")

    if not alerts:
        lines.append(f"⚪ 無場次水位差超過 {THRESH:.2f}（無明顯高水／低水）")
    else:
        high = [a for a in alerts if a["diff"] > 0]
        low = [a for a in alerts if a["diff"] < 0]
        if high:
            lines.append(f"🔴 高水 {len(high)} 個（馬會水位高過外圍 ≥{THRESH:.2f}）")
            for a in high:
                lines.append(
                    f"  • [{a['id']}] {a['match']}（{a['league']}，{a['kickoff']}）\n"
                    f"    盤口 {a['line']}｜{a['side']}隊｜馬會 {a['hk_water']} vs 外圍 {a['market_water']}"
                    f"｜差 +{a['diff']:.2f}"
                )
            lines.append("")
        if low:
            lines.append(f"🔵 低水 {len(low)} 個（馬會水位低過外圍 ≥{THRESH:.2f}）")
            for a in low:
                lines.append(
                    f"  • [{a['id']}] {a['match']}（{a['league']}，{a['kickoff']}）\n"
                    f"    盤口 {a['line']}｜{a['side']}隊｜馬會 {a['hk_water']} vs 外圍 {a['market_water']}"
                    f"｜差 {a['diff']:.2f}"
                )

    lines.append("")
    lines.append("🔗 https://hkteddychan.github.io/hkjc-odds-14day/")
    print("\n".join(lines))


if __name__ == "__main__":
    main()