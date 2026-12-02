/**
 * hkjc-odds-14day — Racing Intelligence Platform Worker (KV-backed).
 *
 * Why KV instead of D1: the deployment token on this account has Workers /
 * Pages / KV / DNS privileges but no D1 scope, so `wrangler d1 create` is
 * rejected with error 10000. KV is fully writable, so the same read APIs are
 * implemented over KV.
 *
 * DESIGN NOTE — document granularity is the whole ballgame here.
 * An earlier revision stored one KV entry per runner, per odds snapshot and
 * per flat row. A full ingest is 31 meetings + 64 races + 128 runners + 128
 * snapshots, so that layout needed ~1300 KV operations in a single request,
 * blew the subrequest budget, and timed out having written only the meeting
 * rows (symptom: /api/meetings returned 31, /api/history returned 0).
 * Documents are therefore stored at RACE granularity: one read and two writes
 * per race, with runners, odds series and results nested inside. Same payload
 * is now ~190 operations and fits in one invocation.
 * Do not split these back into per-runner keys.
 *
 * Key layout
 *   idx/meetings            -> [meeting_id, ...]
 *   idx/races/<meeting_id>  -> [race_id, ...]
 *   idx/latest_report       -> meeting_id
 *   m/<meeting_id>          -> meeting row (+ race/completed counters)
 *   r/<race_id>             -> { race, match_extra,
 *                                runners:[{...fields, series:[...], result}] }
 *   f/<race_id>             -> [flat row per runner]   (history/backtest scan)
 *   rep/<meeting_id>        -> post-race report
 *
 * Routes
 *   GET  /                              -> embedded daily snapshot HTML
 *   GET  /health                        -> liveness + storage status
 *   POST /api/ingest                    -> protected batch upsert
 *   GET  /api/meetings                  -> all meetings, race_date DESC
 *   GET  /api/race?race_id=             -> race + runners + odds series + results
 *   GET  /api/report?meeting_id=        -> post-race report (latest if omitted)
 *   GET  /api/history?horse=&jockey=&trainer=&min_drop=
 *   GET  /api/backtest?min_drop=&max_odds=&race_class=
 *
 * Auth: POST /api/ingest requires `Authorization: Bearer <WORKER_INGEST_SECRET>`.
 * Read routes are public.
 *
 * CALLER REQUIREMENT: send a real User-Agent. Cloudflare's managed WAF answers
 * 403 "error code: 1010" to the string `Python-urllib/*` before the Worker
 * runs at all, which looks like an auth bug but is not. `db_sync.py` already
 * sends `hkjc-odds-14day/db_sync`; keep it.
 */

import { HTML } from "./snapshot.js";

const JSON_HEADERS = { "content-type": "application/json; charset=utf-8" };

function json(data, status = 200, extra = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { ...JSON_HEADERS, "cache-control": "no-store", ...extra },
  });
}

function fail(message, status = 400) {
  return json({ ok: false, error: String(message) }, status);
}

// ---------------------------------------------------------------------------
// KV helpers
// ---------------------------------------------------------------------------

const kvGet = (env, key) => env.ODDS_KV.get(key, "json");
const kvPut = (env, key, val) => env.ODDS_KV.put(key, JSON.stringify(val));

// Bounded-concurrency map. Unbounded Promise.all over hundreds of KV ops is the
// other way to blow the subrequest budget; this keeps the pool sane.
async function pool(items, fn, limit = 20) {
  const out = new Array(items.length);
  let cursor = 0;
  const lanes = Array.from({ length: Math.min(limit, items.length) }, async () => {
    for (;;) {
      const i = cursor++;
      if (i >= items.length) return;
      out[i] = await fn(items[i], i);
    }
  });
  await Promise.all(lanes);
  return out;
}

// ---------------------------------------------------------------------------
// ingest
// ---------------------------------------------------------------------------

const nz = (v) => (v === undefined || v === null || v === "" ? null : v);
const num = (v) => (v === undefined || v === null || v === "" ? null : Number(v));

function flatRow(runner, race, meeting, extra, series, result) {
  const first = series.length ? series[0] : null;
  const last = series.length ? series[series.length - 1] : null;
  return {
    race_id: runner.race_id,
    horse_no: runner.horse_no,
    horse_name: nz(runner.horse_name),
    horse_code: nz(runner.horse_code),
    jockey: nz(runner.jockey),
    trainer: nz(runner.trainer),
    draw: num(runner.draw),
    race_name: nz(race && race.race_name),
    race_class: nz(race && race.race_class),
    post_time: nz(race && race.post_time),
    status: nz(race && race.status),
    meeting_id: nz(race && race.meeting_id),
    race_date: nz(meeting && meeting.race_date),
    venue: nz(meeting && meeting.venue),
    open_odds: first ? num(first.win_odds) : null,
    close_odds: last ? num(last.win_odds) : null,
    placing: result ? num(result.placing) : null,
    finish_time: result ? nz(result.finish_time) : null,
    win_dividend: result ? num(result.win_dividend) : null,
    league: nz(extra && extra.league),
  };
}

async function handleIngest(request, env) {
  const secret = env.WORKER_INGEST_SECRET;
  if (!secret) return fail("WORKER_INGEST_SECRET not configured", 503);
  const auth = request.headers.get("Authorization") || "";
  const token = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
  if (!token || token !== secret) return fail("unauthorized", 401);
  if (!env.ODDS_KV) return fail("KV binding ODDS_KV not configured", 503);

  let payload;
  try {
    payload = await request.json();
  } catch (e) {
    return fail("invalid JSON body: " + e.message, 400);
  }
  if (!payload || typeof payload !== "object") return fail("payload must be an object", 400);

  const meetings = payload.meetings || [];
  const races = payload.races || [];
  const runners = payload.runners || [];
  const snapshots = payload.snapshots || [];
  const results = payload.results || [];
  const reports = payload.reports || [];
  const extras = payload.match_extra || [];

  const meetingById = new Map(meetings.map((m) => [m.meeting_id, m]));
  const extraById = new Map(extras.map((x) => [x.race_id, x]));

  // group snapshots per runner, ordered oldest -> newest
  const seriesBy = new Map();
  for (const s of snapshots) {
    const k = s.race_id + "/" + s.horse_no;
    if (!seriesBy.has(k)) seriesBy.set(k, []);
    seriesBy.get(k).push(s);
  }
  for (const arr of seriesBy.values()) {
    arr.sort((a, b) => String(a.captured_at).localeCompare(String(b.captured_at)));
  }
  const resultBy = new Map(results.map((r) => [r.race_id + "/" + r.horse_no, r]));

  const runnersByRace = new Map();
  for (const r of runners) {
    if (!runnersByRace.has(r.race_id)) runnersByRace.set(r.race_id, []);
    runnersByRace.get(r.race_id).push(r);
  }

  const racesByMeeting = new Map();
  for (const r of races) {
    if (!racesByMeeting.has(r.meeting_id)) racesByMeeting.set(r.meeting_id, []);
    racesByMeeting.get(r.meeting_id).push(r.race_id);
  }

  let written = 0;
  const put = async (k, v) => { await kvPut(env, k, v); written += 1; };

  // Previous race docs, fetched in bulk so odds series accumulate across daily
  // runs (each run posts one snapshot; the series must grow, not reset).
  const prevDocs = await pool(races, (r) => kvGet(env, "r/" + r.race_id), 20);
  const prevByRace = new Map(races.map((r, i) => [r.race_id, prevDocs[i]]));

  // 1. meeting docs with counters
  const prevMeetings = await pool(meetings, (m) => kvGet(env, "m/" + m.meeting_id), 20);
  await pool(meetings, async (m, i) => {
    const rids = racesByMeeting.get(m.meeting_id) || [];
    const completed = rids.filter((rid) => {
      const race = races.find((x) => x.race_id === rid);
      return race && String(race.status || "").toUpperCase() === "COMPLETED";
    }).length;
    const prev = prevMeetings[i];
    await put("m/" + m.meeting_id, {
      meeting_id: m.meeting_id,
      race_date: nz(m.race_date),
      venue: nz(m.venue),
      going: nz(m.going) ?? (prev && prev.going) ?? null,
      weather: nz(m.weather) ?? (prev && prev.weather) ?? null,
      created_at: (prev && prev.created_at) || new Date().toISOString(),
      updated_at: new Date().toISOString(),
      races: rids.length || (prev && prev.races) || 0,
      completed_races: rids.length ? completed : (prev && prev.completed_races) || 0,
    });
  }, 16);

  if (meetings.length) {
    const prevIdx = (await kvGet(env, "idx/meetings")) || [];
    await put("idx/meetings", [...new Set([...prevIdx, ...meetings.map((m) => m.meeting_id)])]);
  }

  // 2. per-meeting race index
  const meetingKeys = [...racesByMeeting.keys()];
  const prevRaceIdx = await pool(meetingKeys, (mid) => kvGet(env, "idx/races/" + mid), 20);
  await pool(meetingKeys, async (mid, i) => {
    const prev = prevRaceIdx[i] || [];
    await put("idx/races/" + mid, [...new Set([...prev, ...racesByMeeting.get(mid)])]);
  }, 16);

  // 3. one document per race: race + extra + runners (each with series/result)
  await pool(races, async (race) => {
    const rid = race.race_id;
    const prev = prevByRace.get(rid) || null;
    const prevRunners = new Map();
    if (prev && Array.isArray(prev.runners)) {
      for (const pr of prev.runners) prevRunners.set(String(pr.horse_no), pr);
    }
    const meeting = meetingById.get(race.meeting_id) || null;

    const incoming = (runnersByRace.get(rid) || []).map((r) => {
      const key = rid + "/" + r.horse_no;
      const priorRunner = prevRunners.get(String(r.horse_no)) || null;
      const merged = new Map();
      for (const s of (priorRunner && priorRunner.series) || []) merged.set(String(s.captured_at), s);
      for (const s of seriesBy.get(key) || []) merged.set(String(s.captured_at), s);
      const series = [...merged.values()]
        .sort((a, b) => String(a.captured_at).localeCompare(String(b.captured_at)));
      const result = resultBy.get(key) || (priorRunner && priorRunner.result) || null;
      return {
        race_id: rid,
        horse_no: r.horse_no,
        horse_code: nz(r.horse_code),
        horse_name: nz(r.horse_name),
        jockey: nz(r.jockey),
        trainer: nz(r.trainer),
        draw: num(r.draw),
        actual_weight: num(r.actual_weight),
        rating: num(r.rating),
        scratched: r.scratched ? 1 : 0,
        series,
        result,
      };
    }).sort((a, b) => (a.horse_no ?? 0) - (b.horse_no ?? 0));

    // If this run carried no runners for the race (results-only payload), keep
    // the previous bucket rather than wiping the race.
    const bucket = incoming.length ? incoming : ((prev && prev.runners) || []);

    const doc = {
      race: {
        race_id: rid,
        meeting_id: race.meeting_id,
        race_no: num(race.race_no),
        race_name: nz(race.race_name),
        race_class: nz(race.race_class),
        distance: num(race.distance),
        course: nz(race.course),
        post_time: nz(race.post_time),
        status: nz(race.status),
        updated_at: new Date().toISOString(),
      },
      match_extra: extraById.get(rid) || (prev && prev.match_extra) || null,
      runners: bucket,
    };
    await put("r/" + rid, doc);
    await put("f/" + rid, bucket.map((rr) =>
      flatRow(rr, doc.race, meeting, doc.match_extra, rr.series || [], rr.result)
    ));
  }, 16);

  // 4. snapshots arriving without race/runner rows still have to be merged into
  // the existing race doc, otherwise odds series never accumulate when a run
  // only refreshes prices. Symptom of missing this: `inserted: 0` and a series
  // stuck at one timestamp forever, so drop_pct is always 0.
  const orphanSnapRids = [...new Set(snapshots.map((s) => s.race_id))]
    .filter((rid) => !runnersByRace.has(rid));
  for (const rid of orphanSnapRids) {
    const doc = await kvGet(env, "r/" + rid);
    if (!doc) continue;
    const meeting = meetingById.get(doc.race.meeting_id) ||
      (await kvGet(env, "m/" + doc.race.meeting_id));
    let changed = false;
    for (const rr of doc.runners || []) {
      const key = rid + "/" + rr.horse_no;
      const incoming = seriesBy.get(key) || [];
      if (!incoming.length) continue;
      const merged = new Map();
      for (const s of rr.series || []) merged.set(String(s.captured_at), s);
      for (const s of incoming) merged.set(String(s.captured_at), s);
      rr.series = [...merged.values()]
        .sort((a, b) => String(a.captured_at).localeCompare(String(b.captured_at)));
      const res = resultBy.get(key);
      if (res) rr.result = res;
      changed = true;
    }
    if (!changed) continue;
    await put("r/" + rid, doc);
    await put("f/" + rid, doc.runners.map((rr) =>
      flatRow(rr, doc.race, meeting, doc.match_extra, rr.series || [], rr.result)
    ));
  }

  // 5. results arriving without runner rows still need a flat refresh
  const orphanRids = [...new Set(results.map((r) => r.race_id))]
    .filter((rid) => !runnersByRace.has(rid));
  for (const rid of orphanRids) {
    const doc = await kvGet(env, "r/" + rid);
    if (!doc) continue;
    const meeting = meetingById.get(doc.race.meeting_id) ||
      (await kvGet(env, "m/" + doc.race.meeting_id));
    let changed = false;
    for (const rr of doc.runners || []) {
      const res = resultBy.get(rid + "/" + rr.horse_no);
      if (res) { rr.result = res; changed = true; }
    }
    if (!changed) continue;
    await put("r/" + rid, doc);
    await put("f/" + rid, doc.runners.map((rr) =>
      flatRow(rr, doc.race, meeting, doc.match_extra, rr.series || [], rr.result)
    ));
  }

  // 5. post-race reports
  let latest = null;
  for (const rep of reports) {
    if (!rep || !rep.meeting_id) continue;
    await put("rep/" + rep.meeting_id, rep);
    latest = rep.meeting_id;
  }
  if (latest) await put("idx/latest_report", latest);

  return json({
    ok: true,
    inserted: written,
    backend: "kv",
    counts: {
      meetings: meetings.length,
      races: races.length,
      runners: runners.length,
      snapshots: snapshots.length,
      results: results.length,
      reports: reports.length,
    },
  });
}

// ---------------------------------------------------------------------------
// read APIs
// ---------------------------------------------------------------------------

async function handleMeetings(env) {
  const ids = (await kvGet(env, "idx/meetings")) || [];
  const rows = (await pool(ids, (id) => kvGet(env, "m/" + id), 20)).filter(Boolean);
  rows.sort((a, b) =>
    String(b.race_date || "").localeCompare(String(a.race_date || "")) ||
    String(b.meeting_id).localeCompare(String(a.meeting_id))
  );
  return json({ ok: true, count: rows.length, meetings: rows });
}

async function handleRace(url, env) {
  const raceId = url.searchParams.get("race_id");
  if (!raceId) return fail("race_id is required");
  const doc = await kvGet(env, "r/" + raceId);
  if (!doc) return fail("race not found", 404);
  const meeting = await kvGet(env, "m/" + doc.race.meeting_id);
  const runners = doc.runners || [];

  // Flatten the nested buckets back into the response shape the UI consumes:
  // runners without series/result, plus separate snapshots and results arrays.
  const snapshots = [];
  for (const r of runners) {
    for (const s of r.series || []) snapshots.push({ ...s, horse_no: r.horse_no });
  }
  snapshots.sort((a, b) =>
    (a.horse_no ?? 0) - (b.horse_no ?? 0) ||
    String(a.captured_at).localeCompare(String(b.captured_at))
  );
  const resultRows = runners
    .filter((r) => r.result)
    .map((r) => ({ ...r.result, horse_no: r.horse_no }))
    .sort((a, b) => (a.horse_no ?? 0) - (b.horse_no ?? 0));

  return json({
    ok: true,
    race: doc.race,
    meeting: meeting || null,
    runners: runners.map(({ series, result, ...rest }) => rest),
    snapshots,
    results: resultRows,
    match_extra: doc.match_extra || null,
  });
}

async function handleReport(url, env) {
  let meetingId = url.searchParams.get("meeting_id");
  if (!meetingId) meetingId = await kvGet(env, "idx/latest_report");
  if (!meetingId) return fail("no post-race report available", 404);
  const row = await kvGet(env, "rep/" + meetingId);
  if (!row) return fail("report not found for meeting_id", 404);
  let summary = row.summary;
  if (summary === undefined && typeof row.summary_json === "string") {
    try { summary = JSON.parse(row.summary_json); } catch (e) { summary = null; }
  }
  return json({
    ok: true,
    meeting_id: meetingId,
    generated_at: row.generated_at ?? null,
    summary: summary ?? null,
    narrative_zh: row.narrative_zh ?? null,
  });
}

// Scan every flat race document. One doc per race keeps this to a few hundred
// reads even across a full season of ingested meetings.
async function scanFlat(env) {
  const out = [];
  let cursor;
  for (;;) {
    const page = await env.ODDS_KV.list({ prefix: "f/", cursor, limit: 400 });
    if (!page.keys.length) break;
    const docs = await pool(page.keys, (k) => kvGet(env, k.name), 20);
    for (const d of docs) if (Array.isArray(d)) out.push(...d);
    if (page.list_complete) break;
    cursor = page.cursor;
  }
  return out;
}

async function handleHistory(url, env) {
  const horse = url.searchParams.get("horse");
  const jockey = url.searchParams.get("jockey");
  const trainer = url.searchParams.get("trainer");
  const minDrop = parseFloat(url.searchParams.get("min_drop") || "0");
  if (!horse && !jockey && !trainer) {
    return fail("one of horse, jockey, trainer is required");
  }

  const all = await scanFlat(env);
  const h = horse ? horse.toLowerCase() : null;
  const t = trainer ? trainer.toLowerCase() : null;

  const matched = all.filter((r) => {
    if (h && !String(r.horse_name || "").toLowerCase().includes(h)) return false;
    if (jockey && r.jockey !== jockey) return false;
    if (t && !String(r.trainer || "").toLowerCase().includes(t)) return false;
    return true;
  });

  const items = [];
  let bets = 0, wins = 0, stake = 0, returned = 0;
  for (const row of matched) {
    const open = row.open_odds;
    const close = row.close_odds;
    let dropPct = null;
    if (open && close && open > 0) dropPct = ((open - close) / open) * 100;
    const qualified = dropPct !== null && dropPct >= minDrop;
    const won = row.placing === 1;
    let flatPnl = null;
    if (qualified && close) {
      stake += 100;
      bets += 1;
      if (won) { wins += 1; returned += close * 100; flatPnl = close * 100 - 100; }
      else flatPnl = -100;
    }
    items.push({ ...row, drop_pct: dropPct, qualified, won, flat_pnl: flatPnl });
  }
  items.sort((a, b) =>
    String(b.race_date || "").localeCompare(String(a.race_date || "")) ||
    String(b.post_time || "").localeCompare(String(a.post_time || ""))
  );

  return json({
    ok: true,
    filters: { horse, jockey, trainer, min_drop: minDrop },
    count: items.length,
    bets,
    roi_pct: stake ? ((returned - stake) / stake) * 100 : null,
    items: items.slice(0, 500),
  });
}

async function handleBacktest(url, env) {
  const minDrop = parseFloat(url.searchParams.get("min_drop") || "25");
  const maxOdds = parseFloat(url.searchParams.get("max_odds") || "10");
  const raceClass = url.searchParams.get("race_class");
  const stake = 100;

  const all = await scanFlat(env);
  let totalBets = 0, wins = 0, places = 0, staked = 0, returned = 0;
  const picks = [];

  for (const row of all) {
    if (String(row.status || "").toUpperCase() !== "COMPLETED") continue;
    if (raceClass && row.race_class !== raceClass) continue;
    const open = row.open_odds;
    const close = row.close_odds;
    if (!open || !close || open <= 0) continue;
    const dropPct = ((open - close) / open) * 100;
    if (dropPct < minDrop) continue;
    if (close > maxOdds) continue;

    totalBets += 1;
    staked += stake;
    const won = row.placing === 1;
    const placed = row.placing === 1 || row.placing === 2;
    if (won) { wins += 1; returned += close * stake; }
    else if (placed) { places += 1; returned += close * stake * 0.5; }
    if (picks.length < 100) {
      picks.push({
        race_id: row.race_id, horse_name: row.horse_name, race_class: row.race_class,
        open_odds: open, close_odds: close, drop_pct: dropPct,
        placing: row.placing, won,
      });
    }
  }

  return json({
    ok: true,
    params: { min_drop: minDrop, max_odds: maxOdds, race_class: raceClass, flat_stake: stake },
    total_bets: totalBets,
    wins,
    places,
    win_strike_rate_pct: totalBets ? (wins / totalBets) * 100 : null,
    place_strike_rate_pct: totalBets ? ((wins + places) / totalBets) * 100 : null,
    staked,
    returned: Math.round(returned * 100) / 100,
    pnl: Math.round((returned - staked) * 100) / 100,
    roi_pct: staked ? ((returned - staked) / staked) * 100 : null,
    picks,
  });
}

// ---------------------------------------------------------------------------
// router
// ---------------------------------------------------------------------------

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "") || "/";

    if (path === "/health") {
      let store = "absent";
      if (env && env.ODDS_KV) {
        try {
          await env.ODDS_KV.get("idx/meetings");
          store = "ok";
        } catch (e) {
          store = "error: " + e.message;
        }
      }
      return new Response("ok\n", {
        headers: { "content-type": "text/plain; charset=utf-8", "x-storage": store },
      });
    }

    if (path === "/api/ingest") {
      if (request.method !== "POST") return fail("POST required", 405);
      try {
        return await handleIngest(request, env);
      } catch (e) {
        return fail("ingest failed: " + e.message, 500);
      }
    }

    if (path.startsWith("/api/")) {
      if (!env || !env.ODDS_KV) return fail("KV binding ODDS_KV not configured", 503);
      try {
        switch (path) {
          case "/api/meetings": return await handleMeetings(env);
          case "/api/race": return await handleRace(url, env);
          case "/api/report": return await handleReport(url, env);
          case "/api/history": return await handleHistory(url, env);
          case "/api/backtest": return await handleBacktest(url, env);
          default: return fail("unknown endpoint: " + path, 404);
        }
      } catch (e) {
        return fail("query failed: " + e.message, 500);
      }
    }

    return new Response(HTML, {
      headers: {
        "content-type": "text/html; charset=utf-8",
        "cache-control": "public, max-age=300",
        "x-content-source": "daily-snapshot",
      },
    });
  },
};
