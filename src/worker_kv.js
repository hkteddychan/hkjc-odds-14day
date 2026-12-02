/**
 * hkjc-odds-14day — Racing Intelligence Platform Worker (KV-backed).
 *
 * Why KV instead of D1: the deployment token on this account has Workers /
 * Pages / KV / DNS privileges but no D1 scope, so `wrangler d1 create` is
 * rejected with a 10000 auth error. KV is fully writable, so the same read
 * APIs are implemented over KV with a denormalised key layout that keeps
 * `history` / `backtest` answerable without SQL joins.
 *
 * Key layout
 *   m/<meeting_id>              -> meeting row (+ races/completed counters)
 *   r/<race_id>                 -> race row (+ meeting_id)
 *   x/<race_id>                 -> match_extra row
 *   u/<race_id>/<horse_no>      -> runner row
 *   o/<race_id>/<horse_no>      -> [snapshot, ...]  odds time-series, asc
 *   res/<race_id>/<horse_no>    -> result row
 *   rep/<meeting_id>            -> post-race report
 *   idx/meetings                -> [meeting_id, ...]
 *   idx/races/<meeting_id>      -> [race_id, ...]
 *   idx/runners/<race_id>       -> [horse_no, ...]
 *   idx/latest_report           -> meeting_id
 *   idx/flat/<race_id>/<horse_no> -> history/backtest denormalised document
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

// KV helpers -----------------------------------------------------------------
// KV is eventually consistent and has a 25 MiB value cap; every document here
// is a single race/meeting so we stay far below it.
const kvGet = async (env, key) => env.ODDS_KV.get(key, "json");
const kvPut = (env, key, val) => env.ODDS_KV.put(key, JSON.stringify(val));

async function kvGetMany(env, keys) {
  if (!keys.length) return [];
  // KV has no native multi-get; bounded concurrency keeps ingest fast without
  // exhausting the per-invocation subrequest budget.
  const out = new Array(keys.length);
  const BATCH = 20;
  for (let i = 0; i < keys.length; i += BATCH) {
    const slice = keys.slice(i, i + BATCH);
    const vals = await Promise.all(slice.map((k) => kvGet(env, k)));
    vals.forEach((v, j) => { out[i + j] = v; });
  }
  return out;
}

// ---------------------------------------------------------------------------
// ingest
// ---------------------------------------------------------------------------

const nz = (v) => (v === undefined || v === null || v === "" ? null : v);
const num = (v) => (v === undefined || v === null || v === "" ? null : Number(v));

function flatDoc(runner, race, meeting, extra, series, result) {
  const open = series.length ? num(series[0].win_odds) : null;
  const close = series.length ? num(series[series.length - 1].win_odds) : null;
  return {
    race_id: runner.race_id,
    horse_no: runner.horse_no,
    horse_name: runner.horse_name,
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
    open_odds: open,
    close_odds: close,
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

  const raceById = new Map(races.map((r) => [r.race_id, r]));
  const meetingById = new Map(meetings.map((m) => [m.meeting_id, m]));
  const extraById = new Map(extras.map((x) => [x.race_id, x]));

  // group snapshots / results per runner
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

  // group runners per race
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

  // 1. meetings with counters
  const meetingIds = [];
  for (const m of meetings) {
    const rids = racesByMeeting.get(m.meeting_id) || [];
    const completed = rids.filter((rid) => {
      const race = raceById.get(rid);
      return race && String(race.status || "").toUpperCase() === "COMPLETED";
    }).length;
    const prev = await kvGet(env, "m/" + m.meeting_id);
    const merged = {
      meeting_id: m.meeting_id,
      race_date: nz(m.race_date),
      venue: nz(m.venue),
      going: nz(m.going) ?? (prev && prev.going) ?? null,
      weather: nz(m.weather) ?? (prev && prev.weather) ?? null,
      created_at: (prev && prev.created_at) || new Date().toISOString(),
      updated_at: new Date().toISOString(),
      races: rids.length || (prev && prev.races) || 0,
      completed_races: rids.length ? completed : (prev && prev.completed_races) || 0,
    };
    await put("m/" + m.meeting_id, merged);
    meetingIds.push(m.meeting_id);
  }
  if (meetingIds.length) {
    const prevIdx = (await kvGet(env, "idx/meetings")) || [];
    const set = new Set([...prevIdx, ...meetingIds]);
    await put("idx/meetings", [...set]);
  }

  // 2. races + per-meeting race index
  for (const r of races) {
    await put("r/" + r.race_id, {
      race_id: r.race_id,
      meeting_id: r.meeting_id,
      race_no: num(r.race_no),
      race_name: nz(r.race_name),
      race_class: nz(r.race_class),
      distance: num(r.distance),
      course: nz(r.course),
      post_time: nz(r.post_time),
      status: nz(r.status),
      updated_at: new Date().toISOString(),
    });
  }
  for (const [mid, rids] of racesByMeeting) {
    const prev = (await kvGet(env, "idx/races/" + mid)) || [];
    await put("idx/races/" + mid, [...new Set([...prev, ...rids])]);
  }

  // 3. match_extra
  for (const x of extras) {
    await put("x/" + x.race_id, x);
  }

  // 4. runners + odds series + flat denormalised docs
  for (const r of runners) {
    const key = r.race_id + "/" + r.horse_no;
    const series = seriesBy.get(key) || (await kvGet(env, "o/" + key)) || [];
    const result = resultBy.get(key) || (await kvGet(env, "res/" + key)) || null;
    const race = raceById.get(r.race_id) || (await kvGet(env, "r/" + r.race_id));
    const meeting = race ? (meetingById.get(race.meeting_id) || (await kvGet(env, "m/" + race.meeting_id))) : null;
    const extra = extraById.get(r.race_id) || (await kvGet(env, "x/" + r.race_id));

    await put("u/" + key, {
      runner_id: r.runner_id ?? key,
      race_id: r.race_id,
      horse_no: r.horse_no,
      horse_code: nz(r.horse_code),
      horse_name: nz(r.horse_name),
      jockey: nz(r.jockey),
      trainer: nz(r.trainer),
      draw: num(r.draw),
      actual_weight: num(r.actual_weight),
      rating: num(r.rating),
      scratched: r.scratched ? 1 : 0,
      updated_at: new Date().toISOString(),
    });
    if (series.length) await put("o/" + key, series);
    await put("idx/flat/" + key, flatDoc(r, race, meeting, extra, series, result));
  }

  // 5. per-race runner index
  for (const [rid, arr] of runnersByRace) {
    const prev = (await kvGet(env, "idx/runners/" + rid)) || [];
    const nos = arr.map((x) => x.horse_no);
    await put("idx/runners/" + rid, [...new Set([...prev, ...nos])]);
  }

  // 6. results -> also refresh the flat doc with placings
  for (const res of results) {
    const key = res.race_id + "/" + res.horse_no;
    await put("res/" + key, res);
    const runner = await kvGet(env, "u/" + key);
    if (runner) {
      const race = raceById.get(res.race_id) || (await kvGet(env, "r/" + res.race_id));
      const meeting = race ? (meetingById.get(race.meeting_id) || (await kvGet(env, "m/" + race.meeting_id))) : null;
      const extra = extraById.get(res.race_id) || (await kvGet(env, "x/" + res.race_id));
      const series = (await kvGet(env, "o/" + key)) || [];
      await put("idx/flat/" + key, flatDoc(runner, race, meeting, extra, series, res));
    }
  }

  // 7. post-race reports
  let latestReport = null;
  for (const rep of reports) {
    await put("rep/" + rep.meeting_id, rep);
    latestReport = rep;
  }
  if (latestReport) await put("idx/latest_report", latestReport.meeting_id);

  return json({ ok: true, inserted: written, backend: "kv" });
}

// ---------------------------------------------------------------------------
// read APIs
// ---------------------------------------------------------------------------

async function handleMeetings(env) {
  const ids = (await kvGet(env, "idx/meetings")) || [];
  const rows = (await kvGetMany(env, ids.map((id) => "m/" + id))).filter(Boolean);
  rows.sort((a, b) =>
    String(b.race_date || "").localeCompare(String(a.race_date || "")) ||
    String(b.meeting_id).localeCompare(String(a.meeting_id))
  );
  return json({ ok: true, count: rows.length, meetings: rows });
}

async function handleRace(url, env) {
  const raceId = url.searchParams.get("race_id");
  if (!raceId) return fail("race_id is required");
  const race = await kvGet(env, "r/" + raceId);
  if (!race) return fail("race not found", 404);

  const nos = (await kvGet(env, "idx/runners/" + raceId)) || [];
  const runnerRows = (await kvGetMany(env, nos.map((n) => "u/" + raceId + "/" + n))).filter(Boolean);
  runnerRows.sort((a, b) => (a.horse_no ?? 0) - (b.horse_no ?? 0));

  const seriesRows = (await kvGetMany(env, nos.map((n) => "o/" + raceId + "/" + n)))
    .filter(Boolean).flat();
  seriesRows.sort((a, b) =>
    (a.horse_no ?? 0) - (b.horse_no ?? 0) ||
    String(a.captured_at).localeCompare(String(b.captured_at))
  );

  const resultRows = (await kvGetMany(env, nos.map((n) => "res/" + raceId + "/" + n)))
    .filter(Boolean);
  resultRows.sort((a, b) => (a.horse_no ?? 0) - (b.horse_no ?? 0));

  const extra = await kvGet(env, "x/" + raceId);
  const meeting = await kvGet(env, "m/" + race.meeting_id);

  return json({
    ok: true,
    race,
    meeting: meeting || null,
    runners: runnerRows,
    snapshots: seriesRows,
    results: resultRows,
    match_extra: extra || null,
  });
}

async function handleReport(url, env) {
  let meetingId = url.searchParams.get("meeting_id");
  if (!meetingId) meetingId = await kvGet(env, "idx/latest_report");
  if (!meetingId) return fail("no post-race report available", 404);
  const row = await kvGet(env, "rep/" + meetingId);
  if (!row) return fail("report not found for meeting_id", 404);
  let summary = null;
  try { summary = JSON.parse(row.summary_json); } catch (e) { summary = row.summary_json ?? null; }
  return json({
    ok: true,
    meeting_id: meetingId,
    generated_at: row.generated_at ?? null,
    summary,
    narrative_zh: row.narrative_zh ?? null,
  });
}

// Full scan over flat docs. The dataset is one snapshot cycle (~hundreds of
// runners), so a bounded scan is cheaper than maintaining secondary indexes.
async function scanFlat(env) {
  const out = [];
  let cursor;
  for (;;) {
    const page = await env.ODDS_KV.list({ prefix: "idx/flat/", cursor, limit: 1000 });
    if (!page.keys.length) break;
    const vals = await kvGetMany(env, page.keys.map((k) => k.name));
    vals.forEach((v) => { if (v) out.push(v); });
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
