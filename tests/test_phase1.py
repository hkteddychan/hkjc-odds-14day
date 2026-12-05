"""Phase-1 personal desk: water rules, backtest, auth, and the no-send gate."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT))

from personal.auth import check_password  # noqa: E402
from personal.backtest import profit_for, run_backtest, settle_units  # noqa: E402
from personal.catalogue import build_snapshot  # noqa: E402
from personal.changes import detect_changes  # noqa: E402
from personal.news import parse_rss  # noqa: E402
from personal.polymarket import normalise_event  # noqa: E402
from personal.serve import App, handler_factory  # noqa: E402
from personal.telegram_report import TelegramDisabled, render, send  # noqa: E402
from personal.water import (  # noqa: E402
    decimal_to_water,
    hil_comparison,
    labels_for_line,
    market_basis,
    normalise_cap,
    same_line_books,
    water_tag,
)


def _book(name, cap, home, away):
    return {
        "companyName": name,
        "hdpEndCap": cap,
        "hdpEndHomeOdds": home,
        "hdpEndAwayOdds": away,
    }


class WaterTests(unittest.TestCase):
    def test_thresholds_and_stake(self):
        self.assertEqual(water_tag(0.05), "高水")
        self.assertEqual(water_tag(0.049), "近水")
        self.assertEqual(water_tag(-0.05), "低水")
        self.assertEqual(water_tag(-0.049), "近水")
        self.assertEqual(water_tag(None), "無外圍")
        self.assertEqual(decimal_to_water(1.90), 0.90)

    def test_pin_beats_median_and_skips_excluded_books(self):
        books = same_line_books([
            _book("威*", "半球", 0.70, 1.10),
            _book("平*", "半球", 0.82, 1.00),
            _book("馬*", "半球", 0.10, 0.10),
            _book("最小值", "半球", 0.01, 0.01),
            _book("易*", "半/一", 0.99, 0.80),
        ], "-0.5")
        names = {b["book"] for b in books}
        self.assertIn("平*", names)
        self.assertNotIn("馬*", names)
        self.assertNotIn("最小值", names)
        self.assertNotIn("易*", names)
        basis, note = market_basis(books)
        self.assertEqual(basis["book"], "平*")
        self.assertIn("平*", note)
        labeled = labels_for_line(0.90, 0.86, books)
        self.assertEqual(labeled["home"]["label"], "高水")
        self.assertEqual(labeled["home"]["diff"], 0.08)

    def test_median_when_no_pin(self):
        books = same_line_books([
            _book("威*", "半球", 0.70, 1.10),
            _book("利*", "半球", 0.80, 1.00),
            _book("易*", "半球", 0.90, 0.90),
        ], "-0.5")
        basis, note = market_basis(books)
        self.assertEqual(basis["book"], "外圍中位")
        self.assertEqual(basis["home"], 0.8)
        self.assertIn("中位", note)

    def test_simplified_liang_and_no_total_guess(self):
        self.assertEqual(normalise_cap("两球"), -2.0)
        self.assertEqual(normalise_cap("兩球"), -2.0)
        self.assertEqual(normalise_cap("受两球"), 2.0)
        hil = hil_comparison()
        self.assertEqual(hil["comparison"], "無比較")
        self.assertIsNone(hil["diff_high"])
        self.assertIsNone(hil["market_water_high"])

    def test_live_labels_match_stored_page(self):
        snap = build_snapshot(ROOT)
        stored = {row["frontEndId"]: row for row in json.loads((ROOT / "comparisons.json").read_text())}
        checked = 0
        for match in snap["football"]["matches"]:
            raw = stored[match["id"]]
            self.assertEqual(match["hil"]["comparison"], "無比較")
            self.assertNotIn("market_water", match["hil"])
            for side, key in (("label_home", "home"), ("label_away", "away")):
                got = (match["hdc"].get(key) or {}).get("label")
                old = (raw.get(side) or {}).get("label")
                if got or old:
                    checked += 1
                    self.assertEqual(got, old, match["id"])
        self.assertGreater(checked, 50)
        self.assertGreater(snap["football"]["meta"]["n_with_odds"], 100)
        self.assertIn("2026-12-06", snap["football"]["meta"]["dates"])


class BacktestTests(unittest.TestCase):
    def test_split_line_settlement_and_profit(self):
        self.assertEqual(settle_units([-0.5], 1, 0, "主"), 1)
        self.assertEqual(settle_units([-0.5], 0, 0, "主"), -1)
        self.assertEqual(settle_units([-0.5], 0, 0, "客"), 1)
        self.assertEqual(settle_units([0.0, -0.5], 0, 0, "主"), -0.5)
        self.assertEqual(profit_for(1, 0.90), 90)
        self.assertEqual(profit_for(-0.5, 0.90), -50)
        self.assertEqual(profit_for(0, 0.90), 0)

    def test_engine_runs_on_a_season_shaped_sample_and_on_live_archive(self):
        sample = {
            "id": "T1",
            "home": "甲",
            "away": "乙",
            "date": "2025-12-01",
            "settled": True,
            "score": {"home": 1, "away": 0},
            "hdc": {
                "condition": "-0.5",
                "line": "半球",
                "home": {"label": "高水", "hk_water": 0.90, "diff": 0.08},
                "away": {"label": "低水", "hk_water": 0.80, "diff": -0.10},
            },
        }
        out = run_backtest([sample])
        self.assertTrue(out["ran"])
        self.assertEqual(out["n_picks"], 1)
        self.assertEqual(out["pnl"], 90)
        self.assertEqual(out["season"]["id"], "2025-26")
        live = run_backtest(build_snapshot(ROOT)["football"]["matches"])
        self.assertTrue(live["ran"])
        self.assertIn("n_picks", live)
        self.assertTrue(live["blocked"])


class ChangeAndNewsTests(unittest.TestCase):
    def test_polled_price_change_is_not_called_a_tick(self):
        rows = [
            {"race_id": "FB1", "horse_no": 1, "captured_at": "2026-12-05 11:00:00（香港時間）",
             "win_odds": 2.0, "place_odds": 1.9, "minutes_to_post": 200},
            {"race_id": "FB1", "horse_no": 1, "captured_at": "2026-12-05 12:00:00（香港時間）",
             "win_odds": 1.8, "place_odds": 1.9, "minutes_to_post": 40},
        ]
        events = detect_changes(rows)
        kinds = [(e["field"], e["kind"]) for e in events]
        self.assertIn(("主客和", "開盤"), kinds)
        move = next(e for e in events if e["kind"] == "改水")
        self.assertTrue(move["significant"])
        self.assertTrue(move["near_kickoff"])
        self.assertEqual(move["from"], 2.0)
        self.assertEqual(move["to"], 1.8)

    def test_rss_and_polymarket_normalisers(self):
        xml = """<?xml version="1.0"?><rss><channel><item>
            <title>港隊熱身</title><link>https://example.com/a</link>
            <pubDate>Sat, 05 Dec 2026 03:00:00 GMT</pubDate>
            </item></channel></rss>""".encode()
        items = parse_rss(xml, {"id": "rthk", "name": "香港電台體育", "via": "直接 RSS"})
        self.assertEqual(items[0]["title"], "港隊熱身")
        self.assertIn("香港時間", items[0]["published"])
        event = {
            "id": "1",
            "title": "Highest temperature in Hong Kong",
            "slug": "hk-temp",
            "tags": [{"slug": "hong-kong", "label": "Hong Kong"}, {"slug": "weather", "label": "Weather"}],
            "markets": [{
                "id": "9",
                "question": "Will the high in Hong Kong be 21C?",
                "outcomes": "[\"Yes\", \"No\"]",
                "outcomePrices": "[\"0.2\", \"0.8\"]",
                "volumeNum": 12,
                "closed": False,
                "active": True,
            }, {
                "id": "9",
                "question": "duplicate",
                "outcomes": "[\"Yes\", \"No\"]",
                "outcomePrices": "[\"0.2\", \"0.8\"]",
            }],
        }
        rows = normalise_event(event, "search")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["bucket"], "hk_non_sport")
        self.assertEqual(rows[0]["relevance"], "tag")
        self.assertEqual(rows[0]["outcomes"][0]["price"], 0.2)
        sport = normalise_event({
            "id": "2",
            "title": "Hong Kong FC vs Kitchee",
            "slug": "hkfc",
            "tags": [{"slug": "soccer", "label": "Soccer"}],
            "markets": [{
                "id": "8",
                "question": "Hong Kong FC vs Kitchee",
                "outcomes": "[\"Home\", \"Away\"]",
                "outcomePrices": "[\"0.4\", \"0.6\"]",
            }],
        }, "search")
        self.assertEqual(sport[0]["bucket"], "hk_sport")


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.private = tempfile.mkdtemp(prefix="personal-private-")
        os.environ["PERSONAL_PRIVATE_DIR"] = cls.private
        cls.snapshot = build_snapshot(ROOT)
        cls.app = App(ROOT, cls.snapshot, "correct-horse")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_factory(cls.app))
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        shutil.rmtree(cls.private, ignore_errors=True)

    def _req(self, method, path, body=None, cookie=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        if cookie:
            req.add_header("Cookie", cookie)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            payload = exc.read().decode()
            try:
                parsed = json.loads(payload)
            except json.JSONDecodeError:
                parsed = {"raw": payload}
            return exc.code, dict(exc.headers), parsed

    def test_auth_gate_filters_notebook_and_telegram(self):
        status, _, payload = self._req("GET", "/api/matches")
        self.assertEqual(status, 401)
        status, _, payload = self._req("POST", "/api/session", {"password": "nope"})
        self.assertEqual(status, 401)
        status, headers, payload = self._req("POST", "/api/session", {"password": "correct-horse"})
        self.assertEqual(status, 200)
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        self.assertTrue(cookie.startswith("psession="))
        status, _, payload = self._req(
            "GET", "/api/matches?water=" + urllib.parse.quote("高水") + "&odds=1", cookie=cookie
        )
        self.assertEqual(status, 200)
        self.assertGreater(len(payload["matches"]), 0)
        for match in payload["matches"]:
            labels = [
                (match["hdc"].get("home") or {}).get("label"),
                (match["hdc"].get("away") or {}).get("label"),
            ]
            self.assertIn("高水", labels)
        match_id = payload["matches"][0]["id"]
        status, _, detail = self._req("GET", f"/api/report?match_id={match_id}", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertIn("不是投注建議", detail["text"])
        self.assertIn("無比較", detail["text"])
        status, _, denied = self._req("POST", "/api/telegram/send", {}, cookie=cookie)
        self.assertEqual(status, 403)
        self.assertFalse(denied["sent"])
        status, _, staged = self._req("POST", "/api/telegram/stage", {}, cookie=cookie)
        self.assertEqual(status, 200)
        self.assertFalse(staged["sent"])
        outbox = Path(self.private) / "outbox" / staged["file"]
        self.assertIn("未發送", outbox.read_text(encoding="utf-8"))
        status, _, watch = self._req("POST", "/api/watchlist", {"kind": "match", "id": match_id}, cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(watch["items"][0]["id"], match_id)
        status, _, stakes = self._req("POST", "/api/stakes", {
            "kind": "match", "ref_id": match_id, "selection": "主隊讓球", "units": 50, "odds": 1.9,
        }, cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(stakes["entries"][0]["result"], "未結算")
        status, _, markets = self._req("GET", "/api/markets", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertLessEqual(len(markets["markets"]), 200)
        if markets.get("matched", 0) > 200:
            self.assertTrue(markets["limited"])
        if markets["markets"]:
            status, _, one = self._req(
                "GET", "/api/markets?id=" + markets["markets"][0]["id"], cookie=cookie
            )
            self.assertEqual(status, 200)
            self.assertIn("不是投注建議", one["market"]["report_text"])
            self.assertNotIn("落注", one["market"]["report_text"].split("沒有")[0])
        from personal.assistant import answer
        replied = answer("高水", self.snapshot)
        self.assertIn("高水", replied["text"])
        self.assertIn("不是投注建議", replied["text"])

    def test_public_page_and_live_worker_config_stay(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8", errors="ignore")
        self.assertIn("<title>馬會足智彩高低水對比（14 日測試）</title>", html)
        wrangler = (ROOT / "wrangler.toml").read_text(encoding="utf-8")
        self.assertIn('main = "src/worker_kv.js"', wrangler)
        self.assertNotIn("personal_worker", wrangler)
        source = (ROOT / "personal" / "telegram_report.py").read_text(encoding="utf-8")
        self.assertNotIn("api.telegram.org", source)
        with self.assertRaises(TelegramDisabled):
            send("preview")
        preview = render(self.snapshot)
        self.assertIn("不會發送", preview)


if __name__ == "__main__":
    unittest.main()
