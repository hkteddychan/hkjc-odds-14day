"""Validated HKJC vs offshore handicap water rules.

These match the labels already produced for the public page
(`generate_site.market_basis` / `water_tag`):

- Compare the same handicap only (numeric line, including 受 / 讓).
- Prefer 平* (Pinnacle as transcribed by Tipsme).
- Otherwise use the median of the remaining books. 馬*, 最小值, 最大值
  and blank names are already removed by `tipsme_books_for_line`.
- diff = HKJC water − offshore water.
- >= +0.05 高水, <= −0.05 低水, otherwise 近水.
- HKJC decimal prices include stake; water = decimal − 1.
- Simplified 「两」 is normalised to 「兩」 by the shared cap parser.

Totals (入球大細) are not compared. Callers must keep the explicit
「無比較」 marker and must not invent a number.
"""
from __future__ import annotations

from statistics import median
from typing import Any

from run_daily import cap_to_value, line_value, tipsme_books_for_line

HIGH_AT = 0.05
LOW_AT = -0.05

PIN_BOOKS = {"平*", "平博", "Pinnacle", "PINNACLE"}

HIL_NO_COMPARE = (
    "同一大細線的外圍比較仍未證明可用（公開 Tipsme 頁主要帶出讓球）。"
    "這裡標示無比較，不會估算數字。"
)


def decimal_to_water(decimal: float | None) -> float | None:
    if decimal is None:
        return None
    return round(float(decimal) - 1, 3)


def water_tag(diff: float | None) -> str:
    if diff is None:
        return "無外圍"
    if diff >= HIGH_AT:
        return "高水"
    if diff <= LOW_AT:
        return "低水"
    return "近水"


def market_basis(books: list[dict]) -> tuple[dict | None, str]:
    """Pick the offshore reference for one HKJC handicap line."""
    pin = next((b for b in books if b.get("book") in PIN_BOOKS), None)
    if pin:
        return pin, "同一盤口的平*（平博／Pinnacle，Tipsme 轉寫）最新水位"
    if not books:
        return None, "無同一盤口外圍數字"
    if len(books) == 1:
        return books[0], f"同一盤口僅得 {books[0]['book']} 報價（非平*），樣本很薄"
    mid = {
        "book": "外圍中位",
        "line": books[0].get("line"),
        "line_value": books[0].get("line_value"),
        "home": round(median([b["home"] for b in books]), 3),
        "away": round(median([b["away"] for b in books]), 3),
    }
    return mid, "同一盤口外圍莊家中位（已剔除馬*、最小值、最大值及空白）"


def side_label(hk_water: float | None, market_water: float | None) -> dict | None:
    if hk_water is None or market_water is None:
        return None
    diff = round(float(hk_water) - float(market_water), 3)
    return {
        "label": water_tag(diff),
        "hk_water": hk_water,
        "market_water": market_water,
        "diff": diff,
    }


def labels_for_line(
    hk_home: float | None,
    hk_away: float | None,
    books: list[dict],
) -> dict[str, Any]:
    basis, note = market_basis(books)
    if not basis:
        return {
            "comparison": "無比較",
            "basis": None,
            "basis_note": note,
            "home": None,
            "away": None,
        }
    return {
        "comparison": "有比較",
        "basis": basis,
        "basis_note": note,
        "home": side_label(hk_home, basis.get("home")),
        "away": side_label(hk_away, basis.get("away")),
    }


def hil_comparison() -> dict[str, Any]:
    return {
        "comparison": "無比較",
        "market_water_high": None,
        "market_water_low": None,
        "diff_high": None,
        "diff_low": None,
        "note": HIL_NO_COMPARE,
    }


def normalise_cap(cap: str | None) -> float | None:
    """Public wrapper so tests lock 「两」 → 「兩」 through the shared parser."""
    return cap_to_value(cap)


def same_line_books(hdp_details: list, hk_condition: str | None) -> list[dict]:
    return tipsme_books_for_line(hdp_details, line_value(hk_condition))
