"""Refresh caches and write personal/data/snapshot.json.

`--network` reads public Polymarket and RSS endpoints. It does not deploy
and does not send messages.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from personal.catalogue import build_snapshot, load_json
from personal.news import collect as collect_news
from personal.polymarket import collect as collect_markets


def repo_root() -> Path:
    return Path(os.environ.get("ODDS_ROOT", Path(__file__).resolve().parents[1]))


def summarise(root: Path) -> dict:
    """Build the in-memory snapshot. The combined file is not written:
    Polymarket rows stay in personal/data/polymarket.json, and reports are
    rendered on request so the repo does not gain a second multi-megabyte copy.
    """
    return build_snapshot(root)


def refresh_network(root: Path) -> None:
    data = root / "personal" / "data"
    data.mkdir(parents=True, exist_ok=True)
    previous = load_json(data / "polymarket.json", None)
    markets = collect_markets(previous if isinstance(previous, dict) else None)
    (data / "polymarket.json").write_text(
        json.dumps(markets, ensure_ascii=False), encoding="utf-8"
    )
    news = collect_news()
    (data / "news.json").write_text(json.dumps(news, ensure_ascii=False), encoding="utf-8")
    stats = markets.get("stats") or {}
    print(
        "polymarket markets",
        stats.get("markets_kept"),
        "non-sport",
        stats.get("hk_non_sport"),
        "sport",
        stats.get("hk_sport"),
        "errors",
        len(stats.get("errors") or []),
    )
    print("news items", (news.get("stats") or {}).get("items"), "sources", news.get("sources"))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="建立個人分析快照")
    parser.add_argument("--network", action="store_true", help="抓公開 Polymarket 同 RSS")
    parser.add_argument("--root", default=None)
    args = parser.parse_args(argv)
    root = Path(args.root) if args.root else repo_root()
    if args.network:
        refresh_network(root)
    snapshot = summarise(root)
    fb = snapshot["football"]["meta"]
    print(
        "snapshot",
        snapshot["generated_at_hkt"],
        "matches",
        fb.get("n_matches"),
        "compared",
        fb.get("n_compared"),
        "high",
        fb.get("n_high"),
        "backtest picks",
        snapshot["backtest"].get("n_picks"),
    )


if __name__ == "__main__":
    main()
