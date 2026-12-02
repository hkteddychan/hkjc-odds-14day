/**
 * hkjc-odds-14day — Racing Intelligence Platform Worker.
 *
 * This file is the hand-maintained API layer. `generate_site.py` writes the
 * daily HTML snapshot to `src/snapshot.js` and never touches this file or
 * `wrangler.toml`.
 *
 * Routes
 *   GET  /                    -> embedded daily snapshot HTML (static fallback)
 *   GET  /health              -> plain-text liveness probe (reports D1 status)
 *   POST /api/ingest          -> protected batch upsert into D1 (env.DB)
 *   GET  /api/meetings        -> all stored meetings, race_date DESC
 *   GET  /api/race?race_id=   -> race metadata + runners + odds time-series + results
 *   GET  /api/report?meeting_id= -> post-race report (latest meeting if omitted)
 *   GET  /api/history?horse=&jockey=&trainer=&min_drop=
 *                             -> historical runners + odds movement + placings + ROI
 *   GET  /api/backtest?min_drop=&max_odds=&race_class=
 *                             -> aggregate strategy backtest over completed races
 *
 * Auth: POST /api/ingest requires `Authorization: Bearer <WORKER_INGEST_SECRET>`.
 * Read routes are public (read-only analytics).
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
// ingest
// ---------------------------------------------------------------------------

function upsertStatements(payload) {
  const stmts = [];
  const push = (sql, params) => stmts.push({ sql, params });

  for (const m of payload.meetings || []) {
    push(
      `INSERT INTO meetings (meeting_id, race_date, venue, going, weather)
       VALUES (?, ?, ?, ?, ?)
       ON CONFLICT(meeting_id) DO UPDATE SET
         race_date=excluded.race_date, venue=excluded.venue,
         going=COALESCE(excluded.going, meetings.going),
         weather=COALESCE(excluded.weather, meetings.weather)`,
      [m.meeting_id, m.race_date, m.venue, m.going ?? null, m.weather ?? null]
    );
  }
  for (const r of payload.races || []) {
    push(
      `INSERT INTO races (race_id, meeting_id, race_no, race_name, race_class,
         distance, course, post_time, status)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(race_id) DO UPDATE SET
         meeting_id=excluded.meeting_id, race_no=excluded.race_no,
         race_name=excluded.race_name, race_class=excluded.race_class,
         distance=excluded.distance, course=excluded.course,
         post_time=excluded.post_time, status=excluded.status`,
      [r.race_id, r.meeting_id, r.race_no, r.race_name ?? null, r.race_class ?? null,
       r.distance ?? null, r.course ?? null, r.post_time ?? null, r.status || "SCHEDULED"]
    );
  }
  for (const u of payload.runners || []) {
    push(
      `INSERT INTO runners (runner_id, race_id, horse_no, horse_code, horse_name,
         jockey, trainer, draw, actual_weight, rating, scratched)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(runner_id) DO UPDATE SET
         race_id=excluded.race_id, horse_no=excluded.horse_no,
         horse_code=excluded.horse_code, horse_name=excluded.horse_name,
         jockey=excluded.jockey, trainer=excluded.trainer, draw=excluded.draw,
         actual_weight=excluded.actual_weight, rating=excluded.rating,
         scratched=excluded.scratched`,
      [u.runner_id, u.race_id, u.horse_no, u.horse_code ?? null, u.horse_name,
       u.jockey ?? null, u.trainer ?? null, u.draw ?? null,
       u.actual_weight ?? null, u.rating ?? null, u.scratched ?? 0]
    );
  }
  for (const s of payload.snapshots || []) {
    push(
      `INSERT INTO odds_snapshots
         (race_id, horse_no, captured_at, minutes_to_post, win_odds, place_odds,
          implied_prob, snapshot_tag)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
      [s.race_id, s.horse_no, s.captured_at, s.minutes_to_post ?? null,
       s.win_odds ?? null, s.place_odds ?? null, s.implied_prob ?? null,
       s.snapshot_tag ?? null]
    );
  }
  for (const x of payload.results || []) {
    push(
      `INSERT INTO race_results
         (race_id, horse_no, placing, finish_time, margin, sectional_json,
          win_dividend, place_dividend)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(race_id, horse_no) DO UPDATE SET
         placing=excluded.placing, finish_time=excluded.finish_time,
         margin=excluded.margin, sectional_json=excluded.sectional_json,
         win_dividend=excluded.win_dividend, place_dividend=excluded.place_dividend`,
      [x.race_id, x.horse_no, x.placing ?? null, x.finish_time ?? null, x.margin ?? null,
       x.sectional_json ?? null, x.win_dividend ?? null, x.place_dividend ?? null]
    );
  }
  for (const p of payload.reports || []) {
    push(
      `INSERT INTO post_race_reports
         (meeting_id, summary_json, narrative_zh, generated_at)
       VALUES (?, ?, ?, ?)
       ON CONFLICT(meeting_id) DO UPDATE SET
         summary_json=excluded.summary_json, narrative_zh=excluded.narrative_zh,
         generated_at=excluded.generated_at`,
      [p.meeting_id, p.summary_json, p.narrative_zh,
       p.generated_at || new Date().toISOString()]
    );
  }
  for (const e of payload.match_extra || []) {
    push(
      `INSERT INTO match_extra
         (race_id, hk_match_id, tipsme_id, tipsme_url, league, league_en, home_ch,
          away_ch, home_en, away_en, kickoff, status, hdc_line, overseas_home,
          overseas_away, basis_note, label_home, label_away, diff_home, diff_away,
          updated_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(race_id) DO UPDATE SET
         hk_match_id=excluded.hk_match_id, tipsme_id=excluded.tipsme_id,
         tipsme_url=excluded.tipsme_url, league=excluded.league,
         league_en=excluded.league_en, home_ch=excluded.home_ch,
         away_ch=excluded.away_ch, home_en=excluded.home_en,
         away_en=excluded.away_en, kickoff=excluded.kickoff, status=excluded.status,
         hdc_line=excluded.hdc_line, overseas_home=excluded.overseas_home,
         overseas_away=excluded.overseas_away, basis_note=excluded.basis_note,
         label_home=excluded.label_home, label_away=excluded.label_away,
         diff_home=excluded.diff_home, diff_away=excluded.diff_away,
         updated_at=excluded.updated_at`,
      [e.race_id, e.hk_match_id ?? null, e.tipsme_id ?? null, e.tipsme_url ?? null,
       e.league ?? null, e.league_en ?? null, e.home_ch ?? null, e.away_ch ?? null,
       e.home_en ?? null, e.away_en ?? null, e.kickoff ?? null, e.status ?? null,
       e.hdc_line ?? null, e.overseas_home ?? null, e.overseas_away ?? null,
       e.basis_note ?? null, e.label_home ?? null, e.label_away ?? null,
       e.diff_home ?? null, e.diff_away ?? null,
       e.updated_at || new Date().toISOString()]
    );
  }
  return stmts;
}

async function handleIngest(request, env) {
  const secret = env.WORKER_INGEST_SECRET;
  if (!secret) return fail("WORKER_INGEST_SECRET not configured", 503);
  const auth = request.headers.get("Authorization") || "";
  const token = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
  if (!token || token !== secret) return fail("unauthorized", 401);
  if (!env.DB) return fail("D1 binding DB not configured", 503);

  let payload;
  try {
    payload = await request.json();
  } catch (e) {
    return fail("invalid JSON body: " + e.message, 400);
  }
  if (!payload || typeof payload !== "object") return fail("payload must be an object", 400);

  const stmts = upsertStatements(payload);
  if (!stmts.length) return json({ ok: true, inserted: 0, statements: 0 });
  // D1 batch has a statement limit; chunk to stay under it.
  const CHUNK = 50;
  let inserted = 0;
  for (let i = 0; i < stmts.length; i += CHUNK) {
    const chunk = stmts.slice(i, i + CHUNK);
    const prepared = chunk.map((s) => env.DB.prepare(s.sql).bind(...s.params));
    const results = await env.DB.batch(prepared);
    for (const r of results) {
      inserted += (r && r.meta && r.meta.changes) || 0;
    }
  }
  return json({ ok: true, inserted, statements: stmts.length });
}

// ---------------------------------------------------------------------------
// read APIs
// ---------------------------------------------------------------------------

async function handleMeetings(env) {
  const { results } = await env.DB.prepare(
    `SELECT m.meeting_id, m.race_date, m.venue, m.going, m.weather, m.created_at,
            COUNT(r.race_id) AS races,
            SUM(CASE WHEN r.status='COMPLETED' THEN 1 ELSE 0 END) AS completed_races
       FROM meetings m LEFT JOIN races r ON r.meeting_id = m.meeting_id
      GROUP BY m.meeting_id
      ORDER BY m.race_date DESC, m.meeting_id DESC`
  ).all();
  return json({ ok: true, count: results.length, meetings: results });
}

async function handleRace(url, env) {
  const raceId = url.searchParams.get("race_id");
  if (!raceId) return fail("race_id is required");
  const race = await env.DB.prepare(
    `SELECT * FROM races WHERE race_id = ?`
  ).bind(raceId).first();
  if (!race) return fail("race not found", 404);

  const runners = await env.DB.prepare(
    `SELECT * FROM runners WHERE race_id = ? ORDER BY horse_no`
  ).bind(raceId).all();

  const snapshots = await env.DB.prepare(
    `SELECT race_id, horse_no, captured_at, minutes_to_post, win_odds, place_odds,
            implied_prob, snapshot_tag
       FROM odds_snapshots WHERE race_id = ?
      ORDER BY horse_no, captured_at`
  ).bind(raceId).all();

  const resultsRows = await env.DB.prepare(
    `SELECT * FROM race_results WHERE race_id = ? ORDER BY horse_no`
  ).bind(raceId).all();

  const extra = await env.DB.prepare(
    `SELECT * FROM match_extra WHERE race_id = ?`
  ).bind(raceId).first();

  const meeting = await env.DB.prepare(
    `SELECT * FROM meetings WHERE meeting_id = ?`
  ).bind(race.meeting_id).first();

  return json({
    ok: true,
    race,
    meeting: meeting || null,
    runners: runners.results || [],
    snapshots: snapshots.results || [],
    results: resultsRows.results || [],
    match_extra: extra || null,
  });
}

async function handleReport(url, env) {
  let meetingId = url.searchParams.get("meeting_id");
  let summaryJson = null;
  let narrative = null;
  let generatedAt = null;
  if (meetingId) {
    const row = await env.DB.prepare(
      `SELECT summary_json, narrative_zh, generated_at FROM post_race_reports WHERE meeting_id = ?`
    ).bind(meetingId).first();
    if (!row) return fail("report not found for meeting_id", 404);
    summaryJson = row.summary_json;
    narrative = row.narrative_zh;
    generatedAt = row.generated_at;
  } else {
    const row = await env.DB.prepare(
      `SELECT meeting_id, summary_json, narrative_zh, generated_at
         FROM post_race_reports ORDER BY generated_at DESC LIMIT 1`
    ).first();
    if (!row) return fail("no post-race report available", 404);
    meetingId = row.meeting_id;
    summaryJson = row.summary_json;
    narrative = row.narrative_zh;
    generatedAt = row.generated_at;
  }
  let summary = null;
  try { summary = JSON.parse(summaryJson); } catch (e) { summary = summaryJson; }
  return json({
    ok: true,
    meeting_id: meetingId,
    generated_at: generatedAt,
    summary,
    narrative_zh: narrative,
  });
}

async function handleHistory(url, env) {
  const horse = url.searchParams.get("horse");
  const jockey = url.searchParams.get("jockey");
  const trainer = url.searchParams.get("trainer");
  const minDrop = parseFloat(url.searchParams.get("min_drop") || "0");
  if (!horse && !jockey && !trainer) {
    return fail("one of horse, jockey, trainer is required");
  }
  const where = [];
  const params = [];
  if (horse) { where.push("u.horse_name LIKE ?"); params.push("%" + horse + "%"); }
  if (jockey) { where.push("u.jockey = ?"); params.push(jockey); }
  if (trainer) { where.push("u.trainer LIKE ?"); params.push("%" + trainer + "%"); }
  const whereSql = "WHERE " + where.join(" AND ");

  // runners + placings + odds movement (open -> close) for the matching entries
  const rows = await env.DB.prepare(
    `SELECT u.runner_id, u.race_id, u.horse_no, u.horse_name, u.horse_code,
            u.jockey, u.trainer, u.draw,
            r.race_name, r.race_class, r.post_time, r.status,
            mt.meeting_id, mt.race_date,
            (SELECT win_odds FROM odds_snapshots s
              WHERE s.race_id = u.race_id AND s.horse_no = u.horse_no
              ORDER BY s.captured_at ASC LIMIT 1) AS open_odds,
            (SELECT win_odds FROM odds_snapshots s
              WHERE s.race_id = u.race_id AND s.horse_no = u.horse_no
              ORDER BY s.captured_at DESC LIMIT 1) AS close_odds,
            res.placing, res.finish_time, res.margin, res.win_dividend
       FROM runners u
       JOIN races r   ON r.race_id = u.race_id
       JOIN meetings mt ON mt.meeting_id = r.meeting_id
       LEFT JOIN race_results res ON res.race_id = u.race_id AND res.horse_no = u.horse_no
       ${whereSql}
      ORDER BY mt.race_date DESC, r.post_time DESC
      LIMIT 500`
  ).bind(...params).all();

  const items = [];
  let bets = 0, wins = 0, stake = 0, returned = 0;
  for (const row of rows.results || []) {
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
  return json({
    ok: true,
    filters: { horse, jockey, trainer, min_drop: minDrop },
    count: items.length,
    roi_pct: stake ? ((returned - stake) / stake) * 100 : null,
    items,
  });
}

async function handleBacktest(url, env) {
  const minDrop = parseFloat(url.searchParams.get("min_drop") || "25");
  const maxOdds = parseFloat(url.searchParams.get("max_odds") || "10");
  const raceClass = url.searchParams.get("race_class");
  const stake = 100;

  const where = ["r.status = 'COMPLETED'"];
  const params = [];
  if (raceClass) { where.push("r.race_class = ?"); params.push(raceClass); }

  const rows = await env.DB.prepare(
    `SELECT u.race_id, u.horse_no, u.horse_name, u.jockey, u.trainer,
            r.race_class, r.post_time,
            (SELECT win_odds FROM odds_snapshots s
              WHERE s.race_id = u.race_id AND s.horse_no = u.horse_no
              ORDER BY s.captured_at ASC LIMIT 1) AS open_odds,
            (SELECT win_odds FROM odds_snapshots s
              WHERE s.race_id = u.race_id AND s.horse_no = u.horse_no
              ORDER BY s.captured_at DESC LIMIT 1) AS close_odds,
            res.placing
       FROM runners u
       JOIN races r ON r.race_id = u.race_id
       LEFT JOIN race_results res ON res.race_id = u.race_id AND res.horse_no = u.horse_no
       WHERE ${where.join(" AND ")}
      LIMIT 5000`
  ).bind(...params).all();

  let totalBets = 0, wins = 0, places = 0, staked = 0, returned = 0;
  const picks = [];
  for (const row of rows.results || []) {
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
      let db = "absent";
      if (env && env.DB) {
        try {
          await env.DB.prepare("SELECT 1 AS ok").first();
          db = "ok";
        } catch (e) {
          db = "error: " + e.message;
        }
      }
      return new Response("ok\n", {
        headers: { "content-type": "text/plain; charset=utf-8", "x-d1": db },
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
      if (!env || !env.DB) return fail("D1 binding DB not configured", 503);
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
