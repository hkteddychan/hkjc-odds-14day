"""Format a Telegram report. Sending is disabled until a destination is confirmed.

This module must not call the Telegram API, must not embed a bot token,
and must not embed a webhook or chat id.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from personal.reports import DISCLAIMER, day_report


class TelegramDisabled(RuntimeError):
    """Raised for every send attempt. The destination is not confirmed."""


def render(snapshot: dict) -> str:
    football = snapshot.get("football") or {}
    meta = football.get("meta") or {}
    as_of = meta.get("as_of") or "—"
    date = (meta.get("as_of_date") or "")[:10]
    matches = football.get("matches") or []
    body = day_report(matches, date, as_of=as_of)["text"] if date else "未有賽日。"
    highs = []
    for match in matches:
        if match.get("status") != "PREEVENT":
            continue
        hdc = match.get("hdc") or {}
        for side, key in (("主", "home"), ("客", "away")):
            label = hdc.get(key) or {}
            if label.get("label") != "高水":
                continue
            highs.append(
                f"• {match.get('id')} {match.get('home')} 對 {match.get('away')} "
                f"{hdc.get('line') or ''} {side}隊 {label.get('diff'):+.2f}"
            )
    lines = [
        f"盤口研習｜足球快照 {as_of}",
        "這是待發稿。目的地未確認，程式不會發送。",
        "",
        body,
        "",
        f"未開賽高水 {len(highs)} 項" if highs else "未開賽高水：無",
    ]
    lines.extend(highs[:40])
    poly = (snapshot.get("polymarket") or {}).get("stats") or {}
    lines.append("")
    lines.append(
        "預測市場（香港相關，公開讀數）"
        f" 非體育 {poly.get('hk_non_sport', 0)}，體育 {poly.get('hk_sport', 0)}。"
    )
    lines.append(DISCLAIMER)
    return "\n".join(lines)


def stage(text: str, directory: Path) -> Path:
    """Write an outbox file. This does not send it."""
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = directory / f"{stamp}.txt"
    path.write_text(
        "狀態：未發送\n原因：Telegram 目的地未確認\n\n" + text + "\n",
        encoding="utf-8",
    )
    return path


def send(*_args, **_kwargs) -> None:
    raise TelegramDisabled("Telegram 目的地未確認，禁止發送。")
