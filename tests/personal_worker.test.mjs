import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import test from "node:test";

import {
  answerQuestion,
  clearCookie,
  filterMatches,
  handleRequest,
  marketReport,
  sessionCookie,
  signSession,
  verifySession,
} from "../src/personal_worker.js";

const password = randomBytes(18).toString("hex");

class MemoryKV {
  constructor() {
    this.map = new Map();
    this.gets = [];
  }
  async get(key, type) {
    this.gets.push(key);
    if (!this.map.has(key)) return null;
    const value = this.map.get(key);
    if (type === "json") return JSON.parse(value);
    return value;
  }
  async put(key, value) {
    this.map.set(key, value);
  }
  async delete(key) {
    this.map.delete(key);
  }
}

function seed() {
  const kv = new MemoryKV();
  const football = {
    matches: [
      {
        id: "FB001",
        home: "測試主隊",
        away: "測試客隊",
        league: "英格蘭超級聯賽",
        date: "2026-12-05",
        kickoff_label: "12月5日（週六）20:00",
        status_group: "未開賽",
        has_odds: true,
        grade: "甲",
        report_text: "甲等報告\n大細無比較\n不是投注建議",
        report_paragraphs: ["甲等報告", "不是投注建議"],
        had: { home: 9.91, draw: 3.2, away: 1.4 },
        hdc: {
          line: "平手",
          comparison: "有比較",
          home: { label: "高水", diff: 0.08 },
          away: { label: "低水", diff: -0.08 },
          books: [{ book: "平*", home: 1.8, away: 2 }],
        },
        hil: { comparison: "無比較" },
      },
      {
        id: "FB002",
        home: "另一主",
        away: "另一客",
        date: "2026-12-05",
        has_odds: true,
        hdc: {
          comparison: "有比較",
          home: { label: "近水", diff: 0.01 },
          away: { label: "近水", diff: -0.01 },
        },
      },
    ],
    changes: [{ match_id: "FB001", kind: "改水", side: "主", field: "讓球", from: 1.9, to: 1.8 }],
    alerts: [{ match_id: "FB001" }],
    day_reports: {
      "2026-12-05": { date: "2026-12-05", text: "賽日\n不是投注建議", paragraphs: ["賽日"] },
    },
    meta: {
      as_of: "2026-12-05 12:00:00（香港時間）",
      as_of_date: "2026-12-05",
      n_matches: 2,
      pool_coverage: [],
    },
  };
  const meta = {
    generated_at_hkt: "2026-12-05 18:00:00（香港時間）",
    football_meta: football.meta,
    polymarket_stats: { hk_non_sport: 1, search_total_reported: 3 },
    market_parts: ["desk:markets"],
    telegram_text: "這是待發稿。程式不會發送。",
    assistant_markets: [{
      id: "m1",
      question: "秘密市場題目",
      volume: 1200,
      outcomes: [{ name: "Yes", price: 0.42 }],
    }],
    limits: [],
    schedule: { cadence: "約每 30 分鐘，不是逐口" },
    news_sources: [],
  };
  kv.map.set("desk:football", JSON.stringify(football));
  kv.map.set("desk:meta", JSON.stringify(meta));
  kv.map.set("desk:markets", JSON.stringify({
    markets: [{
      id: "m1",
      question: "秘密市場題目",
      event_title: "香港氣溫",
      bucket: "hk_non_sport",
      relevance: "title",
      closed: false,
      volume: 1200,
      outcomes: [{ name: "Yes", price: 0.42 }],
    }],
  }));
  kv.map.set("desk:news", JSON.stringify({ items: [{ source: "香港電台", title: "體育頭條" }], sources: [] }));
  kv.map.set("desk:backtest", JSON.stringify({
    engine: "flat",
    n_settled_inputs: 1,
    n_picks: 0,
    pnl: 0,
    season: { label: "2025/26", coverage: "覆蓋不足" },
  }));
  return kv;
}

function envFor(kv, sitePassword = password) {
  return {
    PERSONAL_SITE_PASSWORD: sitePassword,
    DESK_KV: kv,
    ASSETS: {
      async fetch() {
        return new Response("<html>盤口研習殼</html>", {
          headers: { "content-type": "text/html; charset=utf-8" },
        });
      },
    },
  };
}

async function call(env, path, options = {}) {
  const response = await handleRequest(new Request(`https://personal.example${path}`, options), env);
  const text = await response.text();
  let body = null;
  try { body = JSON.parse(text); } catch (_err) { body = text; }
  return { response, body, text };
}

async function login(env) {
  const { response, body } = await call(env, "/api/session", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ password }),
  });
  assert.equal(response.status, 200);
  assert.equal(body.authenticated, true);
  const cookie = response.headers.get("set-cookie");
  assert.match(cookie, /HttpOnly/);
  assert.match(cookie, /Secure/);
  assert.match(cookie, /SameSite=Lax/);
  return cookie.split(";", 1)[0];
}

test("signed session is not stored in an in-memory map", async () => {
  const token = await signSession(password, 1_700_000_000_000);
  assert.match(sessionCookie(token), /Secure/);
  assert.match(clearCookie(), /Max-Age=0/);
  assert.equal(await verifySession(password, token, 1_700_000_000_000), true);
  assert.equal(await verifySession("other-secret", token, 1_700_000_000_000), false);
  assert.equal(await verifySession(password, token, 1_700_000_000_000 + 13 * 60 * 60 * 1000), false);
});

test("static shell and logged-out API do not return analysis", async () => {
  const kv = seed();
  const env = envFor(kv);
  const page = await call(env, "/");
  assert.equal(page.response.status, 200);
  assert.match(page.text, /盤口研習殼/);
  assert.equal(page.text.includes("9.91"), false);
  assert.equal(page.text.includes("秘密市場題目"), false);
  assert.deepEqual(kv.gets, []);

  kv.gets = [];
  const matches = await call(env, "/api/matches");
  assert.equal(matches.response.status, 401);
  assert.equal(matches.text.includes("9.91"), false);
  assert.equal(matches.text.includes("測試主隊"), false);
  assert.equal(kv.gets.some((key) => key.startsWith("desk:")), false);

  kv.gets = [];
  const report = await call(env, "/api/report?match_id=FB001");
  assert.equal(report.response.status, 401);
  assert.equal(report.text.includes("不是投注建議"), false);
  const markets = await call(env, "/api/markets");
  assert.equal(markets.response.status, 401);
  assert.equal(markets.text.includes("秘密市場題目"), false);
});

test("password opens a session and data stays behind it", async () => {
  const kv = seed();
  const env = envFor(kv);
  const missing = await call({ ...env, PERSONAL_SITE_PASSWORD: "" }, "/api/session", {
    method: "POST",
    body: JSON.stringify({ password: "x" }),
  });
  assert.equal(missing.response.status, 503);
  assert.equal(missing.response.headers.get("set-cookie"), null);

  const wrong = await call(env, "/api/session", {
    method: "POST",
    body: JSON.stringify({ password: "x" }),
  });
  assert.equal(wrong.response.status, 401);
  assert.equal(wrong.response.headers.get("set-cookie"), null);

  const cookie = await login(env);
  const listed = await call(env, "/api/matches?water=" + encodeURIComponent("高水") + "&odds=1", {
    headers: { cookie },
  });
  assert.equal(listed.response.status, 200);
  assert.deepEqual(listed.body.matches.map((match) => match.id), ["FB001"]);
  assert.equal(listed.text.includes("平*"), false);

  const detail = await call(env, "/api/matches?id=FB001", { headers: { cookie } });
  assert.equal(detail.body.match.hdc.books[0].book, "平*");
  assert.equal(detail.body.match.had.home, 9.91);

  const report = await call(env, "/api/report?match_id=FB001", { headers: { cookie } });
  assert.match(report.body.text, /不是投注建議/);
  assert.match(report.body.text, /無比較/);

  const market = await call(env, "/api/markets?id=m1", { headers: { cookie } });
  assert.match(market.body.market.report_text, /不是投注建議/);

  const sources = await call(env, "/api/sources", { headers: { cookie } });
  assert.equal(sources.body.sources.personal_generated_at.includes("2026-12-05"), true);
  assert.equal(sources.text.includes("9.91"), false);
  assert.match(sources.body.sources.schedule.cadence, /30 分鐘/);

  const asked = await call(env, "/api/assistant", {
    method: "POST",
    headers: { cookie, "content-type": "application/json" },
    body: JSON.stringify({ question: "高水" }),
  });
  assert.match(asked.body.text, /FB001/);
  assert.match(asked.body.text, /不是投注建議/);

  const preview = await call(env, "/api/telegram/preview", { headers: { cookie } });
  assert.equal(preview.body.sent, false);
  assert.match(preview.body.text, /不會發送/);
  const denied = await call(env, "/api/telegram/send", { method: "POST", headers: { cookie } });
  assert.equal(denied.response.status, 403);
  assert.equal(denied.body.sent, false);

  const watched = await call(env, "/api/watchlist", {
    method: "POST",
    headers: { cookie, "content-type": "application/json" },
    body: JSON.stringify({ kind: "match", id: "FB001" }),
  });
  assert.equal(watched.body.items[0].id, "FB001");

  const loggedOut = await call(env, "/api/session", { method: "DELETE", headers: { cookie } });
  assert.match(loggedOut.response.headers.get("set-cookie"), /Max-Age=0/);
  const again = await call(env, "/api/matches", { headers: { cookie } });
  assert.equal(again.response.status, 401);
  assert.equal(again.text.includes("9.91"), false);
});

test("login lockout uses KV and does not reveal the snapshot", async () => {
  const kv = seed();
  const env = envFor(kv);
  for (let i = 0; i < 8; i += 1) {
    const attempt = await call(env, "/api/session", {
      method: "POST",
      body: JSON.stringify({ password: "x" }),
    });
    assert.equal(attempt.response.status, 401);
  }
  const blocked = await call(env, "/api/session", {
    method: "POST",
    body: JSON.stringify({ password }),
  });
  assert.equal(blocked.response.status, 429);
  assert.equal(blocked.text.includes("9.91"), false);
});

test("answer and filters agree with the desk rules", () => {
  const rows = filterMatches([
    { id: "A", has_odds: true, hdc: { comparison: "無比較", home: {}, away: {} } },
    { id: "B", has_odds: false, hdc: { comparison: "有比較", home: { label: "高水" }, away: {} } },
  ], new URLSearchParams("odds=1"));
  assert.deepEqual(rows.map((row) => row.id), ["A"]);
  const text = answerQuestion("新聞", {
    news: { items: [{ source: "明報", title: "波經" }] },
    football: { matches: [], meta: {} },
  });
  assert.match(text.text, /明報/);
  assert.match(text.text, /不是投注建議/);
});

test("market report is rendered from stored fields", () => {
  const report = marketReport({
    id: "m9",
    question: "香港氣溫",
    bucket: "hk_non_sport",
    relevance: "title",
    closed: false,
    volume: 10,
    outcomes: [{ name: "Yes", price: 0.2 }],
  });
  assert.match(report.text, /不是投注建議/);
  assert.match(report.text, /沒有落注/);
});
