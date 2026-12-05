"""Authenticated local API and the phase-1 pages.

Binds to 127.0.0.1 unless PERSONAL_BIND is set. There is no default
password. Unauthenticated callers get the login shell only.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from personal.assistant import answer as answer_question
from personal.auth import (
    check_password,
    clear_cookie,
    cookie_value,
    fresh_expiry,
    new_token,
    password_from_env,
    session_cookie,
)
from personal.build import repo_root
from personal.catalogue import build_snapshot
from personal.reports import market_report
from personal.store import private_dir, read_json, write_json
from personal.telegram_report import TelegramDisabled, render, send, stage

HKT = timezone(timedelta(hours=8))
STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/app.css": "app.css",
    "/app.js": "app.js",
    "/favicon.svg": "favicon.svg",
}
RESULTS = {"未結算", "贏", "輸", "走水", "半贏", "半輸"}


def now_label() -> str:
    return datetime.now(HKT).strftime("%Y-%m-%d %H:%M:%S") + "（香港時間）"


class App:
    def __init__(self, root: Path, snapshot: dict, password: str):
        self.root = Path(root)
        self.snapshot = snapshot
        self.password = password
        self.sessions: dict[str, float] = {}
        self.failures: dict[str, list[float]] = {}
        self.requests = 0
        self.lock = threading.RLock()
        self.static = self.root / "personal" / "static"

    def handle(self, method: str, target: str, headers, body: bytes, client_ip: str):
        parsed = urlparse(target)
        path = parsed.path or "/"
        query = parse_qs(parsed.query)
        if path in STATIC_FILES and method == "GET":
            return self._static(path)
        if path == "/api/session" and method == "GET":
            return self._json(200, {"ok": True, "authenticated": self._auth(headers), "server_now_hkt": now_label()})
        if path == "/api/session" and method == "POST":
            return self._login(headers, body, client_ip)
        if path == "/api/session" and method == "DELETE":
            if not self._auth(headers):
                return self._json(401, {"ok": False, "error": "未登入"})
            token = cookie_value(headers.get("Cookie"))
            with self.lock:
                self.sessions.pop(token, None)
            return self._json(200, {"ok": True}, extra={"Set-Cookie": clear_cookie()})
        if not path.startswith("/api/"):
            return self._json(404, {"ok": False, "error": "找不到頁面"})
        if not self._auth(headers):
            return self._json(401, {"ok": False, "error": "未登入"})
        with self.lock:
            self.requests += 1
        try:
            return self._api(method, path, query, body)
        except TelegramDisabled as exc:
            return self._json(403, {"ok": False, "error": str(exc), "sent": False})
        except ValueError as exc:
            return self._json(400, {"ok": False, "error": str(exc)})

    def _auth(self, headers) -> bool:
        token = cookie_value(headers.get("Cookie"))
        if not token:
            return False
        with self.lock:
            expiry = self.sessions.get(token)
            if not expiry or expiry < time.time():
                self.sessions.pop(token, None)
                return False
        return True

    def _login(self, headers, body: bytes, client_ip: str):
        now = time.time()
        with self.lock:
            recent = [stamp for stamp in self.failures.get(client_ip, []) if now - stamp < 600]
            self.failures[client_ip] = recent
            if len(recent) >= 8:
                return self._json(429, {"ok": False, "error": "嘗試太密，請稍後再登入"})
        try:
            payload = json.loads(body.decode() or "{}")
        except json.JSONDecodeError:
            return self._json(400, {"ok": False, "error": "登入內容不是 JSON"})
        if not check_password(str(payload.get("password") or ""), self.password):
            with self.lock:
                self.failures.setdefault(client_ip, []).append(now)
            return self._json(401, {"ok": False, "error": "密碼不正確"})
        token = new_token()
        with self.lock:
            self.sessions[token] = fresh_expiry(now)
            self.failures.pop(client_ip, None)
        secure = (headers.get("X-Forwarded-Proto") or "").lower() == "https"
        return self._json(
            200,
            {"ok": True, "authenticated": True, "server_now_hkt": now_label()},
            extra={"Set-Cookie": session_cookie(token, secure=secure)},
        )

    def _api(self, method: str, path: str, query, body: bytes):
        football = self.snapshot["football"]
        if path == "/api/matches" and method == "GET":
            match_id = _one(query, "id")
            if match_id:
                match = next((m for m in football["matches"] if m["id"] == match_id), None)
                if not match:
                    return self._json(404, {"ok": False, "error": "找不到場次"})
                changes = [c for c in football["changes"] if c["match_id"] == match_id]
                return self._json(200, {"ok": True, "match": match, "changes": changes})
            matches = _filter_matches(football["matches"], query)
            return self._json(200, {
                "ok": True,
                "matches": [_slim_match(m) for m in matches],
                "meta": football["meta"],
                "alerts": football["alerts"][:200],
                "alert_count": len(football["alerts"]),
            })
        if path == "/api/report" and method == "GET":
            return self._report(query)
        if path == "/api/changes" and method == "GET":
            rows = [c for c in football["changes"] if c.get("kind") == "改水"]
            match_id = _one(query, "match_id")
            if match_id:
                rows = [c for c in rows if c["match_id"] == match_id]
            if _one(query, "significant") == "1":
                rows = [c for c in rows if c.get("significant") or c.get("near_kickoff")]
            rows = list(reversed(rows))[:120]
            return self._json(200, {"ok": True, "changes": rows})
        if path == "/api/alerts" and method == "GET":
            return self._json(200, {"ok": True, "alerts": football["alerts"][:200]})
        if path == "/api/markets" and method == "GET":
            return self._markets(query)
        if path == "/api/news" and method == "GET":
            return self._json(200, {"ok": True, **self.snapshot["news"]})
        if path == "/api/backtest" and method == "GET":
            return self._json(200, {"ok": True, "backtest": self.snapshot["backtest"]})
        if path == "/api/sources" and method == "GET":
            return self._json(200, {"ok": True, "sources": self._sources()})
        if path == "/api/schedule" and method == "GET":
            return self._json(200, {"ok": True, "schedule": self.snapshot["schedule"]})
        if path == "/api/assistant" and method == "POST":
            payload = _body(body)
            result = answer_question(str(payload.get("question") or ""), self.snapshot)
            return self._json(200, {"ok": True, **result})
        if path == "/api/watchlist":
            return self._watch(method, query, body)
        if path == "/api/stakes":
            return self._stakes(method, query, body)
        if path == "/api/telegram/preview" and method == "GET":
            text = render(self.snapshot)
            return self._json(200, {"ok": True, "sent": False, "destination": "未確認", "text": text})
        if path == "/api/telegram/stage" and method == "POST":
            text = render(self.snapshot)
            path_out = stage(text, private_dir(self.root) / "outbox")
            return self._json(200, {
                "ok": True,
                "sent": False,
                "staged": True,
                "file": path_out.name,
            })
        if path == "/api/telegram/send" and method == "POST":
            send(render(self.snapshot))
            return self._json(500, {"ok": False, "sent": False, "error": "發送路徑不應執行到這裡"})
        return self._json(404, {"ok": False, "error": "沒有這個接口"})

    def _report(self, query):
        match_id = _one(query, "match_id")
        market_id = _one(query, "market_id")
        date = _one(query, "date")
        if match_id:
            match = next((m for m in self.snapshot["football"]["matches"] if m["id"] == match_id), None)
            if not match:
                return self._json(404, {"ok": False, "error": "找不到場次"})
            return self._json(200, {
                "ok": True,
                "grade": match.get("grade"),
                "grade_reason": match.get("grade_reason"),
                "paragraphs": match.get("report_paragraphs") or [],
                "text": match.get("report_text") or "",
            })
        if market_id:
            market = next((m for m in self.snapshot["polymarket"]["markets"] if m["id"] == market_id), None)
            if not market:
                return self._json(404, {"ok": False, "error": "找不到市場"})
            report = market_report(market)
            return self._json(200, {"ok": True, **report})
        if date:
            report = (self.snapshot["football"].get("day_reports") or {}).get(date)
            if not report:
                return self._json(404, {"ok": False, "error": "這一日沒有場次"})
            return self._json(200, {"ok": True, **report})
        return self._json(400, {"ok": False, "error": "要指定場次、市場或日期"})

    def _markets(self, query):
        market_id = _one(query, "id")
        markets = self.snapshot["polymarket"]["markets"]
        if market_id:
            market = next((m for m in markets if m["id"] == market_id), None)
            if not market:
                return self._json(404, {"ok": False, "error": "找不到市場"})
            return self._json(200, {"ok": True, "market": _with_market_report(market)})
        bucket = _one(query, "bucket")
        relevance = _one(query, "relevance")
        closed = _one(query, "closed")
        q = (_one(query, "q") or "").strip().lower()
        rows = []
        for market in markets:
            if bucket and market.get("bucket") != bucket:
                continue
            if relevance == "primary" and market.get("relevance") == "description":
                continue
            if closed == "open" and market.get("closed"):
                continue
            if closed == "closed" and not market.get("closed"):
                continue
            if q and q not in f"{market.get('question') or ''} {market.get('event_title') or ''}".lower():
                continue
            rows.append(_slim_market(market))
        matched = len(rows)
        return self._json(200, {
            "ok": True,
            "markets": rows[:200],
            "matched": matched,
            "limited": matched > 200,
            "stats": self.snapshot["polymarket"].get("stats") or {},
            "fetched_at_hkt": self.snapshot["polymarket"].get("fetched_at_hkt"),
        })

    def _sources(self) -> dict:
        meta = self.snapshot["football"]["meta"]
        return {
            "server_now_hkt": now_label(),
            "as_of": meta.get("as_of"),
            "timezone": "Asia/Hong_Kong",
            "hkjc": {
                "matches": meta.get("n_matches"),
                "with_odds": meta.get("n_with_odds"),
                "compared": meta.get("n_compared"),
                "high": meta.get("n_high"),
                "sweeps": meta.get("n_sweeps"),
                "history_first": meta.get("history_first"),
                "history_last": meta.get("history_last"),
                "pool_coverage": meta.get("pool_coverage"),
            },
            "polymarket": self.snapshot["polymarket"].get("stats") or {},
            "polymarket_fetched_at": self.snapshot["polymarket"].get("fetched_at_hkt"),
            "news": self.snapshot["news"].get("sources") or [],
            "news_fetched_at": self.snapshot["news"].get("fetched_at_hkt"),
            "limits": self.snapshot.get("limits") or [],
            "schedule": self.snapshot.get("schedule") or {},
            "personal_generated_at": self.snapshot.get("generated_at_hkt"),
            "usage": {
                "note": "沒有使用付費 API。這個數字只計本進程已登入的 API 請求。",
                "api_requests": self.requests,
            },
        }

    def _watch(self, method: str, query, body: bytes):
        path = private_dir(self.root) / "watchlist.json"
        with self.lock:
            payload = read_json(path, {"items": []})
            items = payload.get("items") or []
            if method == "GET":
                return self._json(200, {"ok": True, "items": items})
            if method == "POST":
                incoming = _body(body)
                kind = incoming.get("kind")
                ref = str(incoming.get("id") or "")
                if kind not in ("match", "market") or not ref:
                    raise ValueError("要有 kind（match 或 market）同 id")
                if not any(item.get("kind") == kind and item.get("id") == ref for item in items):
                    items.append({"kind": kind, "id": ref, "added_at": now_label()})
                write_json(path, {"items": items})
                return self._json(200, {"ok": True, "items": items})
            if method == "DELETE":
                kind = _one(query, "kind")
                ref = _one(query, "id")
                items = [item for item in items if not (item.get("kind") == kind and item.get("id") == ref)]
                write_json(path, {"items": items})
                return self._json(200, {"ok": True, "items": items})
        return self._json(405, {"ok": False, "error": "不支援這個方法"})

    def _stakes(self, method: str, query, body: bytes):
        path = private_dir(self.root) / "stakes.json"
        with self.lock:
            payload = read_json(path, {"entries": []})
            entries = payload.get("entries") or []
            if method == "GET":
                return self._json(200, {"ok": True, "entries": entries})
            if method == "POST":
                incoming = _body(body)
                if incoming.get("id"):
                    found = next((row for row in entries if row["id"] == incoming["id"]), None)
                    if not found:
                        return self._json(404, {"ok": False, "error": "找不到紀錄"})
                    if "result" in incoming:
                        if incoming["result"] not in RESULTS:
                            raise ValueError("結算狀態不在允許清單")
                        found["result"] = incoming["result"]
                    if "note" in incoming:
                        found["note"] = str(incoming["note"])[:500]
                    write_json(path, {"entries": entries})
                    return self._json(200, {"ok": True, "entries": entries})
                units = incoming.get("units")
                try:
                    units = float(units)
                except (TypeError, ValueError):
                    raise ValueError("注碼要係數字")
                if units <= 0 or units > 100000:
                    raise ValueError("注碼要大於 0，而且不超過 100000")
                odds = incoming.get("odds")
                if odds not in (None, ""):
                    try:
                        odds = float(odds)
                    except (TypeError, ValueError):
                        raise ValueError("賠率要係數字")
                else:
                    odds = None
                kind = incoming.get("kind")
                ref = str(incoming.get("ref_id") or "")
                if kind not in ("match", "market") or not ref:
                    raise ValueError("要有 kind 同 ref_id")
                entries.append({
                    "id": new_token()[:12],
                    "created_at": now_label(),
                    "kind": kind,
                    "ref_id": ref,
                    "selection": str(incoming.get("selection") or "")[:120],
                    "odds": odds,
                    "units": units,
                    "note": str(incoming.get("note") or "")[:500],
                    "result": "未結算",
                })
                write_json(path, {"entries": entries})
                return self._json(200, {"ok": True, "entries": entries})
            if method == "DELETE":
                ref = _one(query, "id")
                entries = [row for row in entries if row.get("id") != ref]
                write_json(path, {"entries": entries})
                return self._json(200, {"ok": True, "entries": entries})
        return self._json(405, {"ok": False, "error": "不支援這個方法"})

    def _static(self, path: str):
        name = STATIC_FILES[path]
        file_path = (self.static / name).resolve()
        if not str(file_path).startswith(str(self.static.resolve())) or not file_path.is_file():
            return self._json(404, {"ok": False, "error": "找不到靜態檔"})
        kind = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
        }[file_path.suffix]
        return 200, {"Content-Type": kind, "Cache-Control": "no-store", "X-Robots-Tag": "noindex"}, file_path.read_bytes()

    def _json(self, status: int, payload: dict, extra: dict | None = None):
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex",
        }
        if extra:
            headers.update(extra)
        return status, headers, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _one(query, key: str) -> str | None:
    values = query.get(key) or []
    if not values:
        return None
    return values[0]


def _body(body: bytes) -> dict:
    if len(body) > 65536:
        raise ValueError("內容過大")
    if not body:
        return {}
    try:
        payload = json.loads(body.decode())
    except json.JSONDecodeError:
        raise ValueError("內容不是 JSON")
    if not isinstance(payload, dict):
        raise ValueError("內容要係物件")
    return payload


def _filter_matches(matches: list[dict], query) -> list[dict]:
    date = _one(query, "date")
    league = _one(query, "league")
    water = _one(query, "water")
    status = _one(query, "status")
    q = (_one(query, "q") or "").strip().lower()
    odds = _one(query, "odds")
    picked = []
    for match in matches:
        if date and match.get("date") != date:
            continue
        if league and match.get("league") != league:
            continue
        if status and match.get("status_group") != status:
            continue
        if odds == "1" and not match.get("has_odds"):
            continue
        labels = [
            (match["hdc"].get("home") or {}).get("label"),
            (match["hdc"].get("away") or {}).get("label"),
        ]
        if water == "無比較" and match["hdc"].get("comparison") == "有比較":
            continue
        if water and water != "無比較" and water not in labels:
            continue
        if q:
            blob = " ".join([
                match.get("home") or "",
                match.get("away") or "",
                match.get("league") or "",
                match.get("id") or "",
            ]).lower()
            if q not in blob:
                continue
        picked.append(match)
    return picked


def _slim_match(match: dict) -> dict:
    hdc = dict(match.get("hdc") or {})
    hdc.pop("books", None)
    out = {key: value for key, value in match.items() if key not in {"report_paragraphs", "report_text", "notes"}}
    out["hdc"] = hdc
    return out


def _slim_market(market: dict) -> dict:
    return {key: value for key, value in market.items() if key not in {"report_paragraphs", "report_text"}}


def _with_market_report(market: dict) -> dict:
    report = market_report(market)
    out = dict(market)
    out["report_paragraphs"] = report["paragraphs"]
    out["report_text"] = report["text"]
    return out


def handler_factory(app: App):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

        def do_GET(self):
            self._go()

        def do_POST(self):
            self._go()

        def do_DELETE(self):
            self._go()

        def _go(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > 65536:
                status, headers, data = app._json(413, {"ok": False, "error": "內容過大"})
            else:
                body = self.rfile.read(length) if length else b""
                status, headers, data = app.handle(
                    self.command,
                    self.path,
                    {k: self.headers.get(k) for k in ("Cookie", "X-Forwarded-Proto")},
                    body,
                    self.client_address[0],
                )
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


def main() -> None:
    password = password_from_env()
    if not password:
        print("請先設定 PERSONAL_SITE_PASSWORD。不會使用預設密碼，亦不會公開啟動。", file=sys.stderr)
        raise SystemExit(2)
    root = repo_root()
    snapshot = build_snapshot(root)
    host = os.environ.get("PERSONAL_BIND", "127.0.0.1")
    port = int(os.environ.get("PERSONAL_PORT", "8765"))
    app = App(root, snapshot, password)
    server = ThreadingHTTPServer((host, port), handler_factory(app))
    print(f"個人分析站 http://{host}:{port}  （預設只聽本機，未部署）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("已停止")


if __name__ == "__main__":
    main()
