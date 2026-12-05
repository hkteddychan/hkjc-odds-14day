/**
 * Password-gated personal desk. This is not the live worker.
 * wrangler.toml still points at src/worker_kv.js (hkjc-odds-14day).
 *
 * Static files may be served without a session. Odds, reports and other
 * analysis payloads are read from DESK_KV only after a signed session cookie.
 * Sessions are HMAC tokens, not an in-memory Map, so they work across
 * Cloudflare isolates. Logout also writes a KV revocation key.
 */

const JSON_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
  "x-robots-tag": "noindex",
};

const DISCLAIMER = "只作盤口分析，不是投注建議，亦非香港賽馬會或 Polymarket 的官方網站。";
const RESULTS = new Set(["未結算", "贏", "輸", "走水", "半贏", "半輸"]);
const HELP = "我可以答：高水、低水、今日或聽日場次、某個聯賽、未解析盤種、回測覆蓋、香港預測市場、新聞標題。問法直接用中文就得。這是規則整理，不是模型推斷，也不是投注建議。";

let apiRequests = 0;

function json(data, status = 200, extra = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { ...JSON_HEADERS, ...extra },
  });
}

function nowLabel(now = new Date()) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Hong_Kong",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).formatToParts(now);
  const pick = (type) => parts.find((part) => part.type === type).value;
  return `${pick("year")}-${pick("month")}-${pick("day")} ${pick("hour")}:${pick("minute")}:${pick("second")}（香港時間）`;
}

function bytesToB64url(bytes) {
  let bin = "";
  for (const byte of bytes) bin += String.fromCharCode(byte);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function b64urlToBytes(text) {
  const pad = text.length % 4 === 0 ? "" : "=".repeat(4 - (text.length % 4));
  const b64 = text.replace(/-/g, "+").replace(/_/g, "/") + pad;
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i);
  return out;
}

async function sha256(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return new Uint8Array(digest);
}

async function sha256Hex(text) {
  const bytes = await sha256(text);
  return [...bytes].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

function sameBytes(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) diff |= a[i] ^ b[i];
  return diff === 0;
}

async function hmacKey(secret) {
  return crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign", "verify"],
  );
}

export function readCookie(header) {
  if (!header) return "";
  for (const part of header.split(";")) {
    const trimmed = part.trim();
    const eq = trimmed.indexOf("=");
    if (eq <= 0) continue;
    if (trimmed.slice(0, eq) === "psession") return trimmed.slice(eq + 1);
  }
  return "";
}

export function sessionCookie(token) {
  return `psession=${token}; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=43200`;
}

export function clearCookie() {
  return "psession=; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=0";
}

export async function signSession(secret, nowMs = Date.now()) {
  const payload = bytesToB64url(new TextEncoder().encode(JSON.stringify({
    v: 1,
    exp: nowMs + 12 * 60 * 60 * 1000,
  })));
  const key = await hmacKey(secret);
  const sig = new Uint8Array(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(payload)));
  return `v1.${payload}.${bytesToB64url(sig)}`;
}

export async function verifySession(secret, token, nowMs = Date.now()) {
  if (!secret || !token) return false;
  const parts = String(token).split(".");
  if (parts.length !== 3 || parts[0] !== "v1") return false;
  const payload = parts[1];
  const sig = parts[2];
  let sigBytes;
  try {
    sigBytes = b64urlToBytes(sig);
  } catch (_err) {
    return false;
  }
  const key = await hmacKey(secret);
  const ok = await crypto.subtle.verify("HMAC", key, sigBytes, new TextEncoder().encode(payload));
  if (!ok) return false;
  try {
    const body = JSON.parse(new TextDecoder().decode(b64urlToBytes(payload)));
    return Boolean(body) && body.v === 1 && typeof body.exp === "number" && body.exp > nowMs;
  } catch (_err) {
    return false;
  }
}

async function passwordOk(given, expected) {
  if (!expected) return false;
  return sameBytes(await sha256(String(given || "")), await sha256(expected));
}

async function authenticated(request, env) {
  const token = readCookie(request.headers.get("Cookie"));
  if (!(await verifySession(env.PERSONAL_SITE_PASSWORD || "", token))) return false;
  if (env.DESK_KV) {
    const revoked = await env.DESK_KV.get(`auth:revoked:${await sha256Hex(token)}`);
    if (revoked) return false;
  }
  return true;
}

function clientIp(request) {
  return (request.headers.get("CF-Connecting-IP") || "unknown").slice(0, 80);
}

async function login(request, env) {
  const password = env.PERSONAL_SITE_PASSWORD || "";
  if (!password) return json({ ok: false, error: "未設定個人密碼，拒絕開啟" }, 503);
  const ip = clientIp(request);
  const failKey = `auth:fail:${ip}`;
  let recent = [];
  if (env.DESK_KV) {
    try {
      const raw = await env.DESK_KV.get(failKey, "json");
      const now = Date.now();
      recent = Array.isArray(raw) ? raw.filter((stamp) => now - stamp < 600000) : [];
      if (recent.length >= 8) return json({ ok: false, error: "嘗試太密，請稍後再登入" }, 429);
    } catch (_err) {
      recent = [];
    }
  }
  let body = {};
  try {
    body = await readBody(request);
  } catch (err) {
    return json({ ok: false, error: err.message || "登入內容不是 JSON" }, err.status || 400);
  }
  if (!(await passwordOk(body.password, password))) {
    if (env.DESK_KV) {
      recent.push(Date.now());
      await env.DESK_KV.put(failKey, JSON.stringify(recent), { expirationTtl: 600 });
    }
    return json({ ok: false, error: "密碼不正確" }, 401);
  }
  if (env.DESK_KV) await env.DESK_KV.delete(failKey);
  const token = await signSession(password);
  return json({ ok: true, authenticated: true, server_now_hkt: nowLabel() }, 200, {
    "set-cookie": sessionCookie(token),
  });
}

async function logout(request, env) {
  const token = readCookie(request.headers.get("Cookie"));
  if (env.DESK_KV && token) {
    await env.DESK_KV.put(`auth:revoked:${await sha256Hex(token)}`, "1", { expirationTtl: 43200 });
  }
  return json({ ok: true }, 200, { "set-cookie": clearCookie() });
}

async function readBody(request) {
  const declared = Number(request.headers.get("content-length") || 0);
  if (declared > 65536) {
    const error = new Error("內容過大");
    error.status = 413;
    throw error;
  }
  const text = await request.text();
  if (text.length > 65536) {
    const error = new Error("內容過大");
    error.status = 413;
    throw error;
  }
  if (!text) return {};
  let payload;
  try {
    payload = JSON.parse(text);
  } catch (_err) {
    const error = new Error("內容不是 JSON");
    error.status = 400;
    throw error;
  }
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    const error = new Error("內容要係物件");
    error.status = 400;
    throw error;
  }
  return payload;
}

async function loadKey(env, key) {
  if (!env.DESK_KV) return null;
  return env.DESK_KV.get(key, "json");
}

export function filterMatches(matches, query) {
  const date = query.get("date") || "";
  const league = query.get("league") || "";
  const water = query.get("water") || "";
  const status = query.get("status") || "";
  const q = (query.get("q") || "").trim().toLowerCase();
  const odds = query.get("odds") || "";
  return matches.filter((match) => {
    if (date && match.date !== date) return false;
    if (league && match.league !== league) return false;
    if (status && match.status_group !== status) return false;
    if (odds === "1" && !match.has_odds) return false;
    const labels = [match.hdc?.home?.label, match.hdc?.away?.label];
    if (water === "無比較" && match.hdc?.comparison === "有比較") return false;
    if (water && water !== "無比較" && !labels.includes(water)) return false;
    if (q) {
      const blob = [match.home, match.away, match.league, match.id].join(" ").toLowerCase();
      if (!blob.includes(q)) return false;
    }
    return true;
  });
}

export function slimMatch(match) {
  const hdc = { ...(match.hdc || {}) };
  delete hdc.books;
  const out = { ...match, hdc };
  delete out.report_paragraphs;
  delete out.report_text;
  delete out.notes;
  return out;
}

export function filterMarkets(markets, query) {
  const bucket = query.get("bucket") || "";
  const relevance = query.get("relevance") || "";
  const closed = query.get("closed") || "";
  const q = (query.get("q") || "").trim().toLowerCase();
  return markets.filter((market) => {
    if (bucket && market.bucket !== bucket) return false;
    if (relevance === "primary" && market.relevance === "description") return false;
    if (closed === "open" && market.closed) return false;
    if (closed === "closed" && !market.closed) return false;
    if (q && !`${market.question || ""} ${market.event_title || ""}`.toLowerCase().includes(q)) return false;
    return true;
  });
}

function slimMarket(market) {
  const out = { ...market };
  delete out.report_paragraphs;
  delete out.report_text;
  return out;
}

function pctText(value) {
  if (value === null || value === undefined || value === "") return "—";
  const number = Number(value);
  return Number.isFinite(number) ? `${Math.round(number * 100)}%` : "—";
}

function numText(value, digits = 2) {
  if (value === null || value === undefined || value === "") return "—";
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(digits) : "—";
}

export function marketReport(market) {
  const outcomes = market.outcomes || [];
  const bits = outcomes.map((outcome) => `${outcome.name} ${pctText(outcome.price)}`).join("、") || "未有價格";
  const move = market.price_move;
  let moveTxt = "這次收集只有一個價，未能計算自上次收集以來的變動。";
  if (move) moveTxt = `相對上一次收集，首個選項價格由 ${pctText(move.from)} 到 ${pctText(move.to)}。`;
  let dayTxt = "";
  if (market.change_1d !== null && market.change_1d !== undefined && market.change_1d !== "") {
    const day = Number(market.change_1d);
    if (Number.isFinite(day)) dayTxt = ` Gamma 所報一日價格變動 ${day >= 0 ? "+" : ""}${day.toFixed(3)}（沿用來源欄位，未再驗證）。`;
  }
  const bucket = market.bucket === "hk_non_sport" ? "香港非體育" : "香港體育相關";
  const paragraphs = [
    `【預測市場 ${market.id}】${market.question || market.event_title}`,
    `分類 ${bucket}。關聯程度：${market.relevance || "—"}。`,
    `價格：${bits}。成交量 ${numText(market.volume, 0)}，流動性 ${numText(market.liquidity, 0)}。`,
    `截止 ${market.end_label || "—"}。狀態 ${market.closed ? "已結束" : "未結束"}。`,
    moveTxt + dayTxt,
    "沒有落注、錢包或訂單功能。價格是公開讀數，不是概率預測的保證。",
    DISCLAIMER,
  ];
  return { paragraphs, text: paragraphs.join("\n"), grade: "參考" };
}

function withMarketReport(market) {
  if (market.report_text) return market;
  const report = marketReport(market);
  return { ...market, report_paragraphs: report.paragraphs, report_text: report.text };
}

async function loadMarket(env, meta, marketId) {
  const home = await loadKey(env, "desk:market-home");
  const fromHome = ((home && home.markets) || []).find((item) => item.id === marketId);
  if (fromHome) return fromHome;
  const indexed = meta && meta.market_index ? meta.market_index[marketId] : undefined;
  if (indexed !== undefined && indexed !== null) {
    const doc = await loadKey(env, `desk:markets:${indexed}`);
    return ((doc && doc.markets) || []).find((item) => item.id === marketId) || null;
  }
  const markets = await marketsFrom(env, meta);
  return markets.find((item) => item.id === marketId) || null;
}

async function marketsFrom(env, meta) {
  const parts = (meta && meta.market_parts) || ["desk:markets"];
  const rows = [];
  for (const key of parts) {
    const doc = await loadKey(env, key);
    if (Array.isArray(doc)) rows.push(...doc);
    else rows.push(...((doc && doc.markets) || []));
  }
  return rows;
}

async function footballList(env) {
  const listed = await loadKey(env, "desk:football-list");
  if (listed) return listed;
  const full = await loadKey(env, "desk:football");
  if (!full) return null;
  return {
    matches: (full.matches || []).map(slimMatch),
    meta: full.meta || {},
    alerts: (full.alerts || []).slice(0, 200),
    alert_count: (full.alerts || []).length,
    day_reports: full.day_reports || {},
  };
}

async function loadMatch(env, meta, matchId) {
  const shard = meta && meta.football_shards && meta.football_shards[matchId];
  if (shard !== undefined && shard !== null) {
    const doc = await loadKey(env, `desk:football:${shard}`);
    const match = ((doc && doc.matches) || []).find((item) => item.id === matchId);
    const changes = (doc && doc.changes && doc.changes[matchId]) || [];
    return { match, changes };
  }
  const football = await loadKey(env, "desk:football");
  const match = ((football && football.matches) || []).find((item) => item.id === matchId);
  const changes = ((football && football.changes) || []).filter((row) => row.match_id === matchId);
  return { match, changes };
}

function homeQuery(query) {
  return (query.get("bucket") || "") === "hk_non_sport"
    && (query.get("relevance") || "") === "primary"
    && (query.get("closed") || "") === "open"
    && !(query.get("q") || "").trim()
    && !query.get("id");
}

function done(text, citations) {
  let body = text;
  if (!body.includes(DISCLAIMER)) body = `${body.trim()}\n${DISCLAIMER}`;
  return { text: body, citations };
}

function parseAsOf(value) {
  if (!value) return null;
  const core = String(value).split("（")[0].trim();
  const match = core.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!match) return null;
  return `${match[1]}-${match[2]}-${match[3]}`;
}

function addDays(iso, days) {
  const date = new Date(`${iso}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

export function answerQuestion(question, bundle) {
  const q = String(question || "").trim();
  if (!q) return done(HELP, []);
  const football = bundle.football || {};
  const matches = football.matches || [];
  const meta = football.meta || {};
  const lowered = q.toLowerCase();
  if (["盤種", "未解析", "波膽", "全部盤"].some((word) => q.includes(word))) {
    const coverage = meta.pool_coverage || [];
    const named = coverage.filter((row) => row.state === "未解析");
    const raw = coverage.filter((row) => row.state === "只見代碼");
    const parsed = coverage.filter((row) => row.state === "已解析");
    const text = `已解析價格的只有 ${parsed.map((row) => row.name || row.code).join("、")}。需求點名但未解析：${named.map((row) => `${row.name}（${row.count} 場）`).join("、") || "這次快照未見"}。另外 ${raw.length} 個代碼只見到開售標記，GraphQL 查詢尚未核實。不能把未解析盤種當成已完成。`;
    return done(text, []);
  }
  if (q.includes("回測") || q.includes("球季")) {
    const bt = bundle.backtest || {};
    const season = bt.season || {};
    return done(
      `回測引擎已跑（${bt.engine || "—"}）。球季窗口 ${season.label || "—"}，已完場輸入 ${bt.n_settled_inputs || 0}，高水注項 ${bt.n_picks || 0}，盈虧 ${bt.pnl || 0}。${season.coverage || ""}`,
      [],
    );
  }
  const fixtureish = ["高水", "低水", "場", "聯賽", "英超", "讓球"].some((word) => q.includes(word));
  if (["polymarket", "預測市場", "香港盤"].some((word) => lowered.includes(word)) || (q.includes("香港") && !q.includes("新聞") && !fixtureish)) {
    if (["預測", "Polymarket", "polymarket", "氣溫", "特首"].some((word) => q.includes(word))) {
      const rows = bundle.assistant_markets || [];
      const lines = rows.slice(0, 6).map((market) => {
        const top = (market.outcomes || []).reduce((best, item) => ((item.price || 0) > (best.price || 0) ? item : best), { price: -1 });
        const price = top.name ? `${top.name} ${Math.round((top.price || 0) * 100)}%` : "";
        return `－ ${market.question}（${price}，成交 ${Math.round(market.volume || 0)}）`;
      });
      const stats = bundle.polymarket_stats || {};
      return done(
        `已收集香港非體育市場 ${stats.hk_non_sport || 0} 個（未結束而標題相關的列在下面）。搜尋回報約 ${stats.search_total_reported || "—"} 個事件，這不是完整清單的保證。\n${lines.join("\n") || "未有未結束的標題級市場。"}`,
        rows.slice(0, 6).map((market) => String(market.id)),
      );
    }
  }
  if (q.includes("新聞")) {
    const items = (bundle.news && bundle.news.items) || [];
    const lines = items.slice(0, 6).map((item) => `－ ${item.source}：${item.title}`);
    return done(`最新標題（只讀來源，未改任何線上流程）：\n${lines.join("\n") || "這次未收到新聞。"}`, []);
  }
  let chosen = matches;
  const asOf = parseAsOf(meta.as_of);
  if (["聽日", "明日", "明天"].some((word) => q.includes(word)) && asOf) {
    const day = addDays(asOf, 1);
    chosen = chosen.filter((match) => match.date === day);
  } else if (q.includes("今日") && asOf) {
    chosen = chosen.filter((match) => match.date === asOf);
  }
  let text = q;
  const aliases = {
    英超: "英格蘭超級聯賽",
    英冠: "英格蘭冠軍聯賽",
    西甲: "西班牙甲組聯賽",
    意甲: "意大利甲組聯賽",
    德甲: "德國甲組聯賽",
    法甲: "法國甲組聯賽",
    荷甲: "荷蘭甲組聯賽",
  };
  Object.entries(aliases).forEach(([short, full]) => {
    if (text.includes(short)) text = text.replaceAll(short, full);
  });
  const leagues = [...new Set(matches.map((match) => match.league).filter(Boolean))].sort((a, b) => b.length - a.length);
  let narrowed = false;
  for (const league of leagues) {
    if (text.includes(league)) {
      chosen = chosen.filter((match) => match.league === league);
      narrowed = true;
      break;
    }
  }
  if (!narrowed) {
    for (const match of matches) {
      const name = [match.home, match.away].find((item) => item && item.length >= 2 && text.includes(item));
      if (name) {
        chosen = chosen.filter((item) => item.home === name || item.away === name);
        break;
      }
    }
  }
  let want = null;
  if (q.includes("高水")) want = "高水";
  else if (q.includes("低水")) want = "低水";
  else if (q.includes("近水")) want = "近水";
  if (want) {
    const picked = [];
    chosen.forEach((match) => {
      [["主", "home"], ["客", "away"]].forEach(([side, key]) => {
        const label = (match.hdc || {})[key] || {};
        if (label.label === want) picked.push([match, side, label]);
      });
    });
    const lines = picked.slice(0, 12).map(([match, side, label]) => {
      const diff = Number(label.diff);
      const signed = Number.isFinite(diff) ? `${diff > 0 ? "+" : ""}${diff.toFixed(2)}` : "";
      return `－ ${match.id} ${match.home} 對 ${match.away} ${(match.hdc || {}).line || ""} ${side}隊 ${signed}（${match.kickoff_label || ""}）`;
    });
    return done(`符合${want}的場次 ${picked.length}。${lines.length ? `\n${lines.join("\n")}` : " 快照裡未見。"}`, picked.slice(0, 12).map(([match]) => match.id));
  }
  if (chosen !== matches || ["今日", "聽日", "聯賽", "場"].some((word) => q.includes(word))) {
    const lines = chosen.slice(0, 12).map((match) => {
      const home = match.hdc?.home?.label;
      const away = match.hdc?.away?.label;
      const mark = home || away ? ` 主${home || "—"}／客${away || "—"}` : "";
      return `－ ${match.id} ${match.kickoff_label} ${match.home} 對 ${match.away}${mark}`;
    });
    return done(`場次 ${chosen.length}。\n${lines.join("\n") || "未見符合的場次。"}`, chosen.slice(0, 12).map((match) => match.id));
  }
  return done(HELP, []);
}

async function privateJson(env, key, fallback) {
  const value = await loadKey(env, key);
  return value && typeof value === "object" ? value : fallback;
}

async function dataApi(request, env, url) {
  if (!env.DESK_KV) return json({ ok: false, error: "個人 KV 未綁定，沒有賠率。" }, 503);
  const path = url.pathname;
  const method = request.method.toUpperCase();
  apiRequests += 1;
  try {
    if (path === "/api/telegram/send" && method === "POST") {
      return json({ ok: false, error: "Telegram 目的地未確認，禁止發送。", sent: false }, 403);
    }
    const meta = await loadKey(env, "desk:meta");
    if (!meta) return json({ ok: false, error: "尚未同步資料。未登入同未同步都不會提供賠率。" }, 503);
    if (path === "/api/matches" && method === "GET") {
      const matchId = url.searchParams.get("id");
      if (matchId) {
        const found = await loadMatch(env, meta, matchId);
        if (!found.match) return json({ ok: false, error: "找不到場次" }, 404);
        return json({ ok: true, match: found.match, changes: found.changes || [] });
      }
      const listed = await footballList(env);
      if (!listed) return json({ ok: false, error: "足球快照未同步" }, 503);
      const matches = filterMatches(listed.matches || [], url.searchParams);
      return json({
        ok: true,
        matches: matches.map(slimMatch),
        meta: listed.meta || meta.football_meta || {},
        alerts: (listed.alerts || []).slice(0, 200),
        alert_count: listed.alert_count || (listed.alerts || []).length,
      });
    }
    if (path === "/api/report" && method === "GET") {
      const matchId = url.searchParams.get("match_id");
      const marketId = url.searchParams.get("market_id");
      const date = url.searchParams.get("date");
      if (matchId) {
        const found = await loadMatch(env, meta, matchId);
        if (!found.match) return json({ ok: false, error: "找不到場次" }, 404);
        return json({
          ok: true,
          grade: found.match.grade,
          grade_reason: found.match.grade_reason,
          paragraphs: found.match.report_paragraphs || [],
          text: found.match.report_text || "",
        });
      }
      if (marketId) {
        const market = await loadMarket(env, meta, marketId);
        if (!market) return json({ ok: false, error: "找不到市場" }, 404);
        const reported = withMarketReport(market);
        return json({
          ok: true,
          paragraphs: reported.report_paragraphs || reported.paragraphs || [],
          text: reported.report_text || reported.text || "",
          grade: "參考",
        });
      }
      if (date) {
        const listed = await footballList(env);
        const report = listed && listed.day_reports && listed.day_reports[date];
        if (!report) return json({ ok: false, error: "這一日沒有場次" }, 404);
        return json({ ok: true, ...report });
      }
      return json({ ok: false, error: "要指定場次、市場或日期" }, 400);
    }
    if (path === "/api/changes" && method === "GET") {
      let rows = await loadKey(env, "desk:changes");
      if (!Array.isArray(rows)) {
        const football = await loadKey(env, "desk:football");
        rows = ((football && football.changes) || []).filter((row) => row.kind === "改水");
      }
      const matchId = url.searchParams.get("match_id");
      if (matchId) rows = rows.filter((row) => row.match_id === matchId);
      if (url.searchParams.get("significant") === "1") {
        rows = rows.filter((row) => row.significant || row.near_kickoff);
      }
      return json({ ok: true, changes: rows.slice().reverse().slice(0, 120) });
    }
    if (path === "/api/alerts" && method === "GET") {
      const listed = await footballList(env);
      return json({ ok: true, alerts: ((listed && listed.alerts) || []).slice(0, 200) });
    }
    if (path === "/api/markets" && method === "GET") {
      const marketId = url.searchParams.get("id");
      if (marketId) {
        const market = await loadMarket(env, meta, marketId);
        if (!market) return json({ ok: false, error: "找不到市場" }, 404);
        return json({ ok: true, market: withMarketReport(market) });
      }
      if (homeQuery(url.searchParams)) {
        const home = await loadKey(env, "desk:market-home");
        if (home && Array.isArray(home.markets)) {
          return json({
            ok: true,
            markets: home.markets.slice(0, 200).map(slimMarket),
            matched: home.matched ?? home.markets.length,
            limited: Boolean(home.limited),
            stats: home.stats || meta.polymarket_stats || {},
            fetched_at_hkt: home.fetched_at_hkt || meta.polymarket_fetched_at || null,
          });
        }
      }
      const markets = await marketsFrom(env, meta);
      const rows = filterMarkets(markets, url.searchParams);
      return json({
        ok: true,
        markets: rows.slice(0, 200).map(slimMarket),
        matched: rows.length,
        limited: rows.length > 200,
        stats: meta.polymarket_stats || {},
        fetched_at_hkt: meta.polymarket_fetched_at || null,
      });
    }
    if (path === "/api/news" && method === "GET") {
      const news = await loadKey(env, "desk:news");
      return json({ ok: true, ...(news || { items: [], sources: [] }) });
    }
    if (path === "/api/backtest" && method === "GET") {
      const backtest = await loadKey(env, "desk:backtest");
      return json({ ok: true, backtest: backtest || {} });
    }
    if (path === "/api/sources" && method === "GET") {
      const footballMeta = meta.football_meta || {};
      return json({
        ok: true,
        sources: {
          server_now_hkt: nowLabel(),
          as_of: footballMeta.as_of,
          personal_generated_at: meta.generated_at_hkt,
          timezone: "Asia/Hong_Kong",
          hkjc: {
            matches: footballMeta.n_matches,
            with_odds: footballMeta.n_with_odds,
            compared: footballMeta.n_compared,
            high: footballMeta.n_high,
            sweeps: footballMeta.n_sweeps,
            history_first: footballMeta.history_first,
            history_last: footballMeta.history_last,
            pool_coverage: footballMeta.pool_coverage,
          },
          polymarket: meta.polymarket_stats || {},
          polymarket_fetched_at: meta.polymarket_fetched_at,
          news: meta.news_sources || [],
          news_fetched_at: meta.news_fetched_at,
          limits: meta.limits || [],
          schedule: meta.schedule || {},
          usage: {
            note: "沒有使用付費 API。個人 Worker 唔會計跨節點請求數。",
            api_requests: null,
          },
        },
      });
    }
    if (path === "/api/schedule" && method === "GET") {
      return json({ ok: true, schedule: meta.schedule || {} });
    }
    if (path === "/api/assistant" && method === "POST") {
      const payload = await readBody(request);
      const [listed, news, backtest] = await Promise.all([
        footballList(env),
        loadKey(env, "desk:news"),
        loadKey(env, "desk:backtest"),
      ]);
      const result = answerQuestion(payload.question, {
        football: { matches: (listed && listed.matches) || [], meta: (listed && listed.meta) || {} },
        news,
        backtest,
        assistant_markets: meta.assistant_markets || [],
        polymarket_stats: meta.polymarket_stats || {},
      });
      return json({ ok: true, ...result });
    }
    if (path === "/api/watchlist") return watchApi(env, method, url, request);
    if (path === "/api/stakes") return stakesApi(env, method, url, request);
    if (path === "/api/telegram/preview" && method === "GET") {
      return json({
        ok: true,
        sent: false,
        destination: "未確認",
        text: meta.telegram_text || "",
      });
    }
    if (path === "/api/telegram/stage" && method === "POST") {
      const name = `staged-${Date.now()}.txt`;
      await env.DESK_KV.put(`private:outbox:${name}`, meta.telegram_text || "未發送");
      return json({ ok: true, sent: false, staged: true, file: name });
    }
    return json({ ok: false, error: "沒有這個接口" }, 404);
  } catch (err) {
    return json({ ok: false, error: err.message || "請求失敗" }, err.status || 400);
  }
}

async function watchApi(env, method, url, request) {
  const payload = await privateJson(env, "private:watchlist", { items: [] });
  let items = Array.isArray(payload.items) ? payload.items : [];
  if (method === "GET") return json({ ok: true, items });
  if (method === "POST") {
    const incoming = await readBody(request);
    const kind = incoming.kind;
    const ref = String(incoming.id || "");
    if (!["match", "market"].includes(kind) || !ref) {
      return json({ ok: false, error: "要有 kind（match 或 market）同 id" }, 400);
    }
    if (!items.some((item) => item.kind === kind && item.id === ref)) {
      items.push({ kind, id: ref, added_at: nowLabel() });
    }
    await env.DESK_KV.put("private:watchlist", JSON.stringify({ items }));
    return json({ ok: true, items });
  }
  if (method === "DELETE") {
    const kind = url.searchParams.get("kind");
    const ref = url.searchParams.get("id");
    items = items.filter((item) => !(item.kind === kind && item.id === ref));
    await env.DESK_KV.put("private:watchlist", JSON.stringify({ items }));
    return json({ ok: true, items });
  }
  return json({ ok: false, error: "不支援這個方法" }, 405);
}

async function stakesApi(env, method, url, request) {
  const payload = await privateJson(env, "private:stakes", { entries: [] });
  let entries = Array.isArray(payload.entries) ? payload.entries : [];
  if (method === "GET") return json({ ok: true, entries });
  if (method === "POST") {
    const incoming = await readBody(request);
    if (incoming.id) {
      const found = entries.find((row) => row.id === incoming.id);
      if (!found) return json({ ok: false, error: "找不到紀錄" }, 404);
      if ("result" in incoming) {
        if (!RESULTS.has(incoming.result)) return json({ ok: false, error: "結算狀態不在允許清單" }, 400);
        found.result = incoming.result;
      }
      if ("note" in incoming) found.note = String(incoming.note).slice(0, 500);
      await env.DESK_KV.put("private:stakes", JSON.stringify({ entries }));
      return json({ ok: true, entries });
    }
    const units = Number(incoming.units);
    if (!Number.isFinite(units) || units <= 0 || units > 100000) {
      return json({ ok: false, error: "注碼要大於 0，而且不超過 100000" }, 400);
    }
    let odds = incoming.odds;
    if (odds === undefined || odds === null || odds === "") odds = null;
    else {
      odds = Number(odds);
      if (!Number.isFinite(odds)) return json({ ok: false, error: "賠率要係數字" }, 400);
    }
    const kind = incoming.kind;
    const ref = String(incoming.ref_id || "");
    if (!["match", "market"].includes(kind) || !ref) {
      return json({ ok: false, error: "要有 kind 同 ref_id" }, 400);
    }
    entries.push({
      id: crypto.randomUUID().replace(/-/g, "").slice(0, 12),
      created_at: nowLabel(),
      kind,
      ref_id: ref,
      selection: String(incoming.selection || "").slice(0, 120),
      odds,
      units,
      note: String(incoming.note || "").slice(0, 500),
      result: "未結算",
    });
    await env.DESK_KV.put("private:stakes", JSON.stringify({ entries }));
    return json({ ok: true, entries });
  }
  if (method === "DELETE") {
    const ref = url.searchParams.get("id");
    entries = entries.filter((row) => row.id !== ref);
    await env.DESK_KV.put("private:stakes", JSON.stringify({ entries }));
    return json({ ok: true, entries });
  }
  return json({ ok: false, error: "不支援這個方法" }, 405);
}

async function serveStatic(request, env) {
  if (env.ASSETS) return env.ASSETS.fetch(request);
  return new Response("個人分析頁未綁定靜態檔。", {
    status: 404,
    headers: { "content-type": "text/plain; charset=utf-8", "x-robots-tag": "noindex" },
  });
}

export async function handleRequest(request, env) {
  try {
    const url = new URL(request.url);
    const path = url.pathname || "/";
    const method = request.method.toUpperCase();
    if (!path.startsWith("/api/")) {
      if (method !== "GET" && method !== "HEAD") return json({ ok: false, error: "找不到頁面" }, 404);
      return serveStatic(request, env);
    }
    if (path === "/api/session" && method === "GET") {
      return json({ ok: true, authenticated: await authenticated(request, env), server_now_hkt: nowLabel() });
    }
    if (path === "/api/session" && method === "POST") return login(request, env);
    if (!(await authenticated(request, env))) return json({ ok: false, error: "未登入" }, 401);
    if (path === "/api/session" && method === "DELETE") return logout(request, env);
    return dataApi(request, env, url);
  } catch (_err) {
    return json({ ok: false, error: "請求失敗" }, 500);
  }
}

export default {
  fetch: handleRequest,
};
