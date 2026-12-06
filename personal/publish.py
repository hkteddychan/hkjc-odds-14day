"""Pack the personal snapshot for the personal Worker KV.

This does not deploy a worker, does not write the live ODDS_KV namespace,
and does not commit the snapshot. Uploads happen only when
CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN and PERSONAL_KV_NAMESPACE_ID
are set, and the namespace is not the live public one.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from personal.build import refresh_network, repo_root, summarise
from personal.telegram_report import render

LIVE_WORKER_NAME = "hkjc-odds-14day"
HISTORY_CAP = 60000
MAX_VALUE_BYTES = 20_000_000
HEX_ID = re.compile(r"\b[0-9a-fA-F]{32}\b")


def live_kv_ids(wrangler_text: str) -> set[str]:
    return set(HEX_ID.findall(wrangler_text))


def assert_personal_namespace(namespace_id: str, live_ids: set[str]) -> None:
    if not namespace_id or namespace_id in live_ids:
        raise RuntimeError("拒絕寫入 live worker 的 KV。請用另一個 PERSONAL_KV_NAMESPACE_ID。")
    if namespace_id == "REPLACE_WITH_PERSONAL_KV_NAMESPACE_ID":
        raise RuntimeError("PERSONAL_KV_NAMESPACE_ID 仍是佔位符，沒有上傳。")


def scrub(text: str) -> str:
    cleaned = HEX_ID.sub("[id]", text or "")
    cleaned = re.sub(r"Bearer\s+\S+", "Bearer [redacted]", cleaned)
    return cleaned


def merge_history(local_rows: list, remote_rows: list, cap: int = HISTORY_CAP) -> list[dict]:
    merged: list[dict] = []
    seen: set[tuple] = set()
    for row in list(remote_rows) + list(local_rows):
        if not isinstance(row, dict):
            continue
        key = (row.get("race_id"), row.get("horse_no"), row.get("captured_at"))
        if key in seen:
            continue
        seen.add(key)
        merged.append(row)
    merged.sort(key=lambda row: str(row.get("captured_at") or ""))
    if len(merged) > cap:
        merged = merged[-cap:]
    return merged


def _rows(payload) -> list:
    if isinstance(payload, dict):
        rows = payload.get("snapshots") or []
    else:
        rows = payload or []
    return [row for row in rows if isinstance(row, dict)]


def hosted_schedule(football_status: dict | None) -> dict:
    cadence = (
        "GitHub Actions 約每 30 分鐘向公開來源抓一次足球、預測市場同新聞，寫入個人 KV。"
        "GitHub 排程可能延遲。這不是逐口改水。"
        "水位史沿用現有 6 萬行上限，所以高頻輪詢只保留最近數日，不是完整球季。"
    )
    if football_status and football_status.get("ok") is False:
        cadence += " 最近一輪足球來源未更新，沿用工作區裡已有的 comparisons.json。"
    elif not football_status:
        cadence += " 這次沒有另外跑足球抓取，用的是工作區裡現有的 comparisons.json。"
    return {
        "enabled": True,
        "cadence": cadence,
        "existing_public_job": "每日公開頁 workflow 未改，亦未接上這個個人站。",
        "telegram": "只組稿，不發送。",
    }


def football_status(root: Path) -> dict | None:
    path = root / "personal" / "data" / "football-refresh-status.json"
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"ok": False, "error": "status_unreadable"}
    if not isinstance(payload, dict):
        return {"ok": False, "error": "status_unreadable"}
    return {"ok": bool(payload.get("ok")), "error": str(payload.get("error") or "")[:80]}


def documents_from_snapshot(snapshot: dict) -> dict[str, str]:
    """Pack small keys so the default pages do not parse multi-megabyte JSON.

    About 15 keys keeps a 30-minute refresh under the free KV write quota.
    Market reports are rendered by the worker from the stored fields.
    """
    football = snapshot.get("football") or {}
    matches = list(football.get("matches") or [])
    changes = list(football.get("changes") or [])
    markets = [dict(market) for market in (snapshot.get("polymarket") or {}).get("markets") or []]
    for market in markets:
        market.pop("report_text", None)
        market.pop("report_paragraphs", None)
    market_docs, market_index = _chunk(markets, "desk:markets", 1_500_000, "markets")
    football_docs, football_index = _football_chunks(matches, changes)
    assistant = [
        row for row in markets
        if row.get("bucket") == "hk_non_sport" and not row.get("closed") and row.get("relevance") != "description"
    ]
    assistant.sort(key=lambda row: -(row.get("volume") or 0))
    home_rows = [_public_market(row) for row in assistant]
    news = snapshot.get("news") or {}
    stats = (snapshot.get("polymarket") or {}).get("stats") or {}
    fetched = (snapshot.get("polymarket") or {}).get("fetched_at_hkt")
    meta = {
        "generated_at_hkt": snapshot.get("generated_at_hkt"),
        "timezone": "Asia/Hong_Kong",
        "football_meta": football.get("meta") or {},
        "polymarket_stats": stats,
        "polymarket_fetched_at": fetched,
        "news_sources": news.get("sources") or [],
        "news_fetched_at": news.get("fetched_at_hkt"),
        "limits": snapshot.get("limits") or [],
        "schedule": snapshot.get("schedule") or {},
        "telegram_text": render(snapshot),
        "assistant_markets": [
            {
                "id": row.get("id"),
                "question": row.get("question"),
                "volume": row.get("volume") or 0,
                "outcomes": row.get("outcomes") or [],
            }
            for row in assistant[:12]
        ],
        "market_parts": list(market_docs),
        "market_index": market_index,
        "football_shards": football_index,
        "football_refresh": snapshot.get("football_refresh"),
    }
    alerts = football.get("alerts") or []
    docs = {
        "desk:meta": _dump(meta),
        "desk:football-list": _dump({
            "matches": [_slim_match(match) for match in matches],
            "meta": football.get("meta") or {},
            "alerts": alerts[:200],
            "alert_count": len(alerts),
            "day_reports": football.get("day_reports") or {},
        }),
        "desk:changes": _dump([row for row in changes if row.get("kind") == "改水"]),
        "desk:market-home": _dump({
            "markets": home_rows[:200],
            "matched": len(home_rows),
            "limited": len(home_rows) > 200,
            "stats": stats,
            "fetched_at_hkt": fetched,
        }),
        "desk:news": _dump({
            "items": news.get("items") or [],
            "sources": news.get("sources") or [],
            "fetched_at_hkt": news.get("fetched_at_hkt"),
        }),
        "desk:backtest": _dump(snapshot.get("backtest") or {}),
    }
    docs.update(football_docs)
    docs.update(market_docs)
    for key, value in docs.items():
        size = len(value.encode("utf-8"))
        if size > MAX_VALUE_BYTES:
            raise RuntimeError(f"{key} 超過 KV 單筆上限（{size} bytes），沒有上傳。")
    return docs


def _public_market(market: dict) -> dict:
    return {key: value for key, value in market.items() if key not in {"report_text", "report_paragraphs"}}


def _slim_match(match: dict) -> dict:
    hdc = dict(match.get("hdc") or {})
    hdc.pop("books", None)
    out = {key: value for key, value in match.items() if key not in {"report_paragraphs", "report_text", "notes"}}
    out["hdc"] = hdc
    return out


def _chunk(rows: list[dict], prefix: str, max_bytes: int, field: str) -> tuple[dict[str, str], dict[str, int]]:
    docs: dict[str, str] = {}
    index: dict[str, int] = {}
    chunk: list[dict] = []
    size = 2
    number = 0

    def flush() -> None:
        nonlocal chunk, size, number
        if not chunk:
            return
        docs[f"{prefix}:{number}"] = _dump({field: chunk})
        chunk = []
        size = 2
        number += 1

    for row in rows:
        encoded = len(json.dumps(row, ensure_ascii=False).encode("utf-8"))
        if chunk and size + encoded > max_bytes:
            flush()
        index[str(row.get("id"))] = number
        chunk.append(row)
        size += encoded
    flush()
    if not docs:
        docs[f"{prefix}:0"] = _dump({field: []})
    return docs, index


def _football_chunks(matches: list[dict], changes: list[dict]) -> tuple[dict[str, str], dict[str, int]]:
    grouped: dict[str, list] = {}
    for change in changes:
        grouped.setdefault(str(change.get("match_id")), []).append(change)
    docs: dict[str, str] = {}
    index: dict[str, int] = {}
    chunk_matches: list[dict] = []
    chunk_changes: dict[str, list] = {}
    size = 2
    number = 0

    def flush() -> None:
        nonlocal chunk_matches, chunk_changes, size, number
        if not chunk_matches and not chunk_changes:
            return
        docs[f"desk:football:{number}"] = _dump({"matches": chunk_matches, "changes": chunk_changes})
        chunk_matches = []
        chunk_changes = {}
        size = 2
        number += 1

    for match in matches:
        match_id = str(match.get("id"))
        owned = grouped.get(match_id) or []
        encoded = len(json.dumps({"match": match, "changes": owned}, ensure_ascii=False).encode("utf-8"))
        if chunk_matches and size + encoded > 500_000:
            flush()
        index[match_id] = number
        chunk_matches.append(match)
        chunk_changes[match_id] = owned
        size += encoded
    flush()
    if not docs:
        docs["desk:football:0"] = _dump({"matches": [], "changes": {}})
    return docs, index


def _dump(payload) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def apply_remote_history(root: Path, remote_text: str | None) -> int:
    if not remote_text:
        return 0
    local_path = root / "odds_history.json"
    local_rows = _rows(json.loads(local_path.read_text(encoding="utf-8"))) if local_path.exists() else []
    remote_rows = _rows(json.loads(remote_text))
    merged = merge_history(local_rows, remote_rows)
    local_path.write_text(_dump({"snapshots": merged}), encoding="utf-8")
    return len(merged)


class KvClient:
    def __init__(self, account_id: str, namespace_id: str, token: str, live_ids: set[str]):
        assert_personal_namespace(namespace_id, live_ids)
        if not account_id or not token:
            raise RuntimeError("缺少 CLOUDFLARE_ACCOUNT_ID 或 CLOUDFLARE_API_TOKEN，沒有上傳。")
        self.account_id = account_id
        self.namespace_id = namespace_id
        self.token = token

    def _request(self, method: str, url: str, body: bytes | None = None) -> tuple[int, str]:
        req = urllib.request.Request(url, data=body, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "User-Agent": "hkjc-personal-publish",
            "Accept": "application/json",
        })
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            return exc.code, raw

    def get_text(self, key: str) -> str | None:
        url = (
            "https://api.cloudflare.com/client/v4/accounts/"
            f"{urllib.parse.quote(self.account_id)}/storage/kv/namespaces/"
            f"{urllib.parse.quote(self.namespace_id)}/values/{urllib.parse.quote(key, safe='')}"
        )
        status, raw = self._request("GET", url)
        if status == 404:
            return None
        if status >= 400:
            raise RuntimeError(f"讀取個人 KV 失敗（HTTP {status}）：{scrub(raw)[:300]}")
        return raw

    def put_bulk(self, docs: dict[str, str]) -> None:
        url = (
            "https://api.cloudflare.com/client/v4/accounts/"
            f"{urllib.parse.quote(self.account_id)}/storage/kv/namespaces/"
            f"{urllib.parse.quote(self.namespace_id)}/bulk"
        )
        payload = [{"base64": False, "key": key, "value": value} for key, value in docs.items()]
        if any(not key.startswith("desk:") for key, _value in docs.items()):
            raise RuntimeError("只可以寫 desk: 鍵，避免覆蓋登入或私人紀錄。")
        status, raw = self._request("PUT", url, json.dumps(payload).encode("utf-8"))
        if status >= 400:
            raise RuntimeError(f"寫入個人 KV 失敗（HTTP {status}）：{scrub(raw)[:300]}")
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {}
        if isinstance(parsed, dict) and parsed.get("success") is False:
            raise RuntimeError(f"寫入個人 KV 被拒絕：{scrub(json.dumps(parsed.get('errors'), ensure_ascii=False))[:300]}")


def client_from_env(root: Path) -> KvClient:
    account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    namespace = os.environ.get("PERSONAL_KV_NAMESPACE_ID", "").strip()
    missing = [
        name for name, value in (
            ("CLOUDFLARE_ACCOUNT_ID", account),
            ("CLOUDFLARE_API_TOKEN", token),
            ("PERSONAL_KV_NAMESPACE_ID", namespace),
        ) if not value
    ]
    if missing:
        raise RuntimeError("未設定 " + "、".join(missing) + "，沒有上傳。不會使用預設密碼或 live KV。")
    live = live_kv_ids((root / "wrangler.toml").read_text(encoding="utf-8"))
    return KvClient(account, namespace, token, live)


def prepare_snapshot(root: Path, *, network: bool, history_text: str | None) -> dict:
    root = Path(root)
    if network:
        refresh_network(root)
    if history_text:
        count = apply_remote_history(root, history_text)
        print("odds_history merged rows", count)
    snapshot = summarise(root)
    status = football_status(root)
    snapshot["football_refresh"] = status
    snapshot["schedule"] = hosted_schedule(status)
    return snapshot


def write_bundle(directory: Path, docs: dict[str, str]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for key, value in docs.items():
        (directory / (key.replace(":", "_") + ".json")).write_text(value, encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="把個人快照寫入個人 KV")
    parser.add_argument("--network", action="store_true", help="抓公開 Polymarket 同 RSS")
    parser.add_argument("--dry-run", action="store_true", help="只寫本地 bundle，不上傳")
    parser.add_argument("--merge-kv-history", action="store_true", help="合併個人 KV 裡的水位史")
    parser.add_argument("--root", default=None)
    args = parser.parse_args(argv)
    try:
        _run(args)
    except RuntimeError as exc:
        print(scrub(str(exc)), file=sys.stderr)
        raise SystemExit(2) from None


def _run(args) -> None:
    root = Path(args.root) if args.root else repo_root()
    history_text = None
    client = None
    if not args.dry_run:
        client = client_from_env(root)
        if args.merge_kv_history:
            history_text = client.get_text("desk:odds_history")
    elif args.merge_kv_history:
        print("dry-run: skip kv history merge")
    snapshot = prepare_snapshot(root, network=args.network, history_text=history_text)
    docs = documents_from_snapshot(snapshot)
    history_path = root / "odds_history.json"
    if history_path.exists():
        history_raw = history_path.read_text(encoding="utf-8")
        if len(history_raw.encode("utf-8")) > MAX_VALUE_BYTES:
            raise RuntimeError("odds_history 超過 KV 單筆上限，沒有上傳。")
        docs["desk:odds_history"] = history_raw
    total = sum(len(value.encode("utf-8")) for value in docs.values())
    print("personal bundle", len(docs), "keys", total, "bytes")
    for key in sorted(docs):
        print(f"  {key} {len(docs[key].encode('utf-8'))}")
    if args.dry_run:
        write_bundle(root / "personal" / "data" / "kv-bundle", docs)
        print("dry-run: 沒有上傳")
        return
    assert client is not None
    client.put_bulk(docs)
    print("uploaded personal desk keys only")


if __name__ == "__main__":
    main()
