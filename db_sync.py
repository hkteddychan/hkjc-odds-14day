#!/usr/bin/env python3
"""
db_sync.py — Cloudflare D1 persistence helper for hkjc-odds-14day.

Two transports, same payload:

  1. Worker ingest (preferred when the Worker is deployed)
       env WORKER_INGEST_URL     e.g. https://hkjc-odds-14day.<subdomain>.workers.dev
       env WORKER_INGEST_SECRET  shared secret -> "Authorization: Bearer <secret>"
     POST <WORKER_INGEST_URL>/api/ingest  with the JSON payload below.

  2. Cloudflare D1 REST API (used when WORKER_INGEST_URL is unset)
       env CLOUDFLARE_ACCOUNT_ID
       env CLOUDFLARE_D1_DATABASE_ID
       env CLOUDFLARE_API_TOKEN
     POST https://api.cloudflare.com/client/v4/accounts/<acct>/d1/database/<db>/query

Payload shape (also understood by src/worker.js POST /api/ingest):
  {"meetings":[...], "races":[...], "runners":[...], "snapshots":[...],
   "results":[...], "reports":[...], "match_extra":[...]}

Football -> Issue #1 schema mapping is documented in schema.sql. Key points:
  meeting  = one league's card on one date  -> meeting_id "<date>_<LEAGUE_CODE>"
  race     = one football match              -> race_id = HKJC frontEndId ("FB9963")
  runner   = a team (horse_no 1 home / 2 away)
  snapshot = one HAD/HDC price observation for that team

Usage:
  python3 db_sync.py --backfill                 # import comparisons.json
  python3 db_sync.py --backfill --dry-run       # build payload, print summary only
  python3 db_sync.py --backfill --payload-out payload.json
  python3 db_sync.py --stats                    # local payload statistics
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent
HKT = timezone(timedelta(hours=8))

# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def now_hkt() -> datetime:
    return datetime.now(HKT)


def iso_hkt(dt: datetime | None = None) -> str:
    return (dt or now_hkt()).astimezone(HKT).isoformat(timespec="seconds")


def slug(text: str | None, maxlen: int = 24) -> str:
    """Stable league code used inside meeting_id.

    Chinese league names do not survive an ASCII-only slug (「亞冠2」 became
    "2"), so a pure-ASCII rendering is used only when it is informative.
    Otherwise a short deterministic hash of the original name is returned so
    different leagues never collapse onto the same meeting_id.
    """
    raw = (text or "").strip()
    ascii_slug = re.sub(r"[^0-9A-Za-z]+", "_", raw).strip("_").upper()
    # "informative" = has at least two ASCII letters (not just a digit)
    if len(re.sub(r"[^A-Za-z]", "", ascii_slug)) >= 2:
        return ascii_slug[:maxlen]
    if raw:
        return "L" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:8].upper()
    return "MISC"


def parse_kickoff(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=HKT)
    return dt.astimezone(HKT)


def fnum(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return round(f, 4)


def snapshot_tag(minutes_to_post: int | None) -> str:
    """Map time-to-kickoff onto the OVERNIGHT / T60 / ... / CLOSING vocabulary."""
    if minutes_to_post is None:
        return "OVERNIGHT"
    if minutes_to_post >= 720:
        return "OVERNIGHT"
    if minutes_to_post >= 60:
        return "T60"
    if minutes_to_post >= 30:
        return "T30"
    if minutes_to_post >= 15:
        return "T15"
    if minutes_to_post >= 5:
        return "T5"
    return "CLOSING"


def status_bucket(status: str | None, score: dict | None) -> str:
    """Map HKJC football status onto SCHEDULED / COMPLETED / ABANDONED."""
    st = (status or "").upper()
    if st == "MATCHVOIDED":
        return "ABANDONED"
    if st in ("FINISHED", "FULLTIME", "RESULT", "COMPLETED", "MATCHRESULT",
              "ENDED", "MATCHENDED", "INPLAYMATCHENDED", "RESULTED"):
        return "COMPLETED"
    if st in ("PREEVENT", "FIRSTHALF", "SECONDHALF", "HALFTIME", "INPLAY", "LIVE"):
        # an in-play match is NOT completed even if a running score exists
        return "SCHEDULED"
    # unknown status: only trust a score for the terminal states HKJC uses
    if score and score.get("homeScore") is not None:
        return "COMPLETED"
    return "SCHEDULED"


def implied_prob(decimal_odds: float | None) -> float | None:
    if not decimal_odds or decimal_odds <= 1:
        return None
    return round(1.0 / decimal_odds, 6)


# --------------------------------------------------------------------------- #
# normalisation: comparisons.json -> D1 payload
# --------------------------------------------------------------------------- #


def build_payload(comparisons: list[dict], captured_at: str | None = None) -> dict[str, list[dict]]:
    """Convert the scraper's comparisons.json list into D1 rows.

    Rows are plain dicts so they can be posted as JSON to the Worker or
    converted into bound statements for the D1 REST API.
    """
    captured = captured_at or iso_hkt()
    cap_dt = now_hkt()

    # group by (date, league) -> meeting
    meetings: dict[str, dict] = {}
    races: list[dict] = []
    runners: list[dict] = []
    snapshots: list[dict] = []
    results: list[dict] = []
    extras: list[dict] = []

    # first pass: assign race_no inside each meeting (kickoff order)
    by_meeting: dict[str, list[dict]] = {}
    for c in comparisons:
        ko = parse_kickoff(c.get("kickOff"))
        race_date = (ko.date().isoformat() if ko else cap_dt.date().isoformat())
        league = c.get("league") or c.get("league_en") or "UNKNOWN"
        meeting_id = f"{race_date}_{slug(league)}"
        by_meeting.setdefault(meeting_id, []).append(c)

    for meeting_id, items in by_meeting.items():
        items.sort(key=lambda x: (x.get("kickOff") or "", x.get("frontEndId") or ""))
        first = items[0]
        ko0 = parse_kickoff(first.get("kickOff"))
        race_date = (ko0.date().isoformat() if ko0 else cap_dt.date().isoformat())
        league = first.get("league") or first.get("league_en") or "UNKNOWN"
        meetings[meeting_id] = {
            "meeting_id": meeting_id,
            "race_date": race_date,
            "venue": slug(league),
            "going": None,
            "weather": None,
        }

        for idx, c in enumerate(items, start=1):
            race_id = c.get("frontEndId") or c.get("id") or f"{meeting_id}_R{idx}"
            ko = parse_kickoff(c.get("kickOff"))
            score = c.get("score") if isinstance(c.get("score"), dict) else None
            status = status_bucket(c.get("status"), score)
            had = c.get("official_had") or {}
            hdc = c.get("official_hdc") or {}
            ov = c.get("overseas") or {}
            lh = c.get("label_home") or {}
            la = c.get("label_away") or {}
            basis = ov.get("basis") or {}

            races.append({
                "race_id": race_id,
                "meeting_id": meeting_id,
                "race_no": idx,
                "race_name": c.get("match"),
                "race_class": c.get("league") or c.get("league_en"),
                "distance": None,
                "course": "FOOTBALL",
                "post_time": ko.isoformat(timespec="seconds") if ko else None,
                "status": status,
            })

            # --- runners (home / away) ---
            sides = [
                (1, c.get("home_ch"), c.get("home_en"), had.get("decimal_home"),
                 hdc.get("decimal_home"), "HOME"),
                (2, c.get("away_ch"), c.get("away_en"), had.get("decimal_away"),
                 hdc.get("decimal_away"), "AWAY"),
            ]
            # implied-probability price rank inside this match (draw included)
            priced = []
            for no, _zh, _en, w, _p, _sd in sides:
                ip = implied_prob(w)
                if ip is not None:
                    priced.append((ip, no))
            if had.get("decimal_draw") is not None:
                priced.append((implied_prob(had.get("decimal_draw")) or 0.0, 3))
            priced.sort(key=lambda t: -t[0])
            rank_map = {no: i + 1 for i, (_p, no) in enumerate(priced)}

            for no, zh, en, win_dec, place_dec, side in sides:
                if not zh:
                    continue
                runners.append({
                    "runner_id": f"{race_id}_{no:02d}",
                    "race_id": race_id,
                    "horse_no": no,
                    "horse_code": en or zh,
                    "horse_name": zh,
                    "jockey": side,               # HOME / AWAY — who is being backed
                    "trainer": c.get("league") or c.get("league_en"),  # competition grouping
                    "draw": rank_map.get(no),     # price rank (1 = shortest)
                    "actual_weight": None,
                    "rating": None,
                    "scratched": 0,
                })
                if win_dec is None and place_dec is None:
                    continue
                minutes_to_post = None
                if ko:
                    minutes_to_post = int((ko - cap_dt).total_seconds() // 60)
                snapshots.append({
                    "race_id": race_id,
                    "horse_no": no,
                    "captured_at": captured,
                    "minutes_to_post": minutes_to_post,
                    "win_odds": fnum(win_dec),
                    "place_odds": fnum(place_dec),
                    "implied_prob": implied_prob(win_dec),
                    "snapshot_tag": snapshot_tag(minutes_to_post),
                })

            # --- results (only when settled) ---
            if status == "COMPLETED" and score and score.get("homeScore") is not None:
                hs = score.get("homeScore")
                as_ = score.get("awayScore")
                try:
                    hs_i, as_i = int(hs), int(as_)
                except (TypeError, ValueError):
                    hs_i = as_i = None
                if hs_i is not None and as_i is not None:
                    for no, dec in ((1, had.get("decimal_home")), (2, had.get("decimal_away"))):
                        if hs_i == as_i:
                            placing = 99
                        else:
                            won = (hs_i > as_i) if no == 1 else (as_i > hs_i)
                            placing = 1 if won else 2
                        results.append({
                            "race_id": race_id,
                            "horse_no": no,
                            "placing": placing,
                            "finish_time": f"{hs_i}-{as_i}",
                            "margin": str(abs(hs_i - as_i)),
                            "sectional_json": json.dumps(
                                {"home": hs_i, "away": as_i, "status": c.get("status")},
                                ensure_ascii=False),
                            "win_dividend": fnum(dec),      # HAD decimal payout factor
                            "place_dividend": fnum(
                                hdc.get("decimal_home") if no == 1 else hdc.get("decimal_away")),
                        })

            extras.append({
                "race_id": race_id,
                "hk_match_id": c.get("id"),
                "tipsme_id": ov.get("tipsme_id"),
                "tipsme_url": ov.get("url"),
                "league": c.get("league"),
                "league_en": c.get("league_en"),
                "home_ch": c.get("home_ch"),
                "away_ch": c.get("away_ch"),
                "home_en": c.get("home_en"),
                "away_en": c.get("away_en"),
                "kickoff": ko.isoformat(timespec="seconds") if ko else None,
                "status": c.get("status"),
                "hdc_line": hdc.get("line_label"),
                "overseas_home": fnum(basis.get("home")),
                "overseas_away": fnum(basis.get("away")),
                "basis_note": c.get("market_basis") or ov.get("basis_note"),
                "label_home": lh.get("label"),
                "label_away": la.get("label"),
                "diff_home": fnum(lh.get("diff")),
                "diff_away": fnum(la.get("diff")),
            })

    return {
        "meetings": list(meetings.values()),
        "races": races,
        "runners": runners,
        "snapshots": snapshots,
        "results": results,
        "reports": [],
        "match_extra": extras,
    }


def load_comparisons(json_path: str | Path = "comparisons.json") -> list[dict]:
    p = Path(json_path)
    if not p.is_absolute():
        p = ROOT / p
    data = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("comparisons") or []
    return list(data)


# --------------------------------------------------------------------------- #
# transports
# --------------------------------------------------------------------------- #


class WorkerTransport:
    """POST batches to the deployed Worker's protected /api/ingest endpoint."""

    name = "worker"

    def __init__(self, url: str, secret: str):
        self.base = url.rstrip("/")
        self.secret = secret

    def send(self, payload: dict) -> dict:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.base + "/api/ingest",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.secret}",
                "User-Agent": "hkjc-odds-14day/db_sync",
            },
        )
        with urllib.request.urlopen(req, timeout=90) as resp:
            raw = resp.read().decode("utf-8")
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                return {"ok": True, "raw": raw[:500]}


class D1RestTransport:
    """Direct Cloudflare D1 REST API: /accounts/{acct}/d1/database/{db}/query."""

    name = "d1-rest"

    def __init__(self, account_id: str, database_id: str, token: str):
        self.account_id = account_id
        self.database_id = database_id
        self.token = token
        self.url = (f"https://api.cloudflare.com/client/v4/accounts/{account_id}"
                    f"/d1/database/{database_id}/query")

    def query(self, sql: str, params: list | None = None) -> dict:
        body = json.dumps({"sql": sql, "params": params or []}).encode("utf-8")
        req = urllib.request.Request(
            self.url, data=body, method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.token}",
                "User-Agent": "hkjc-odds-14day/db_sync",
            },
        )
        with urllib.request.urlopen(req, timeout=90) as resp:
            raw = resp.read().decode("utf-8")
            data = json.loads(raw)
            if not data.get("success", False):
                raise RuntimeError(f"D1 REST error: {json.dumps(data.get('errors'))[:400]}")
            return data

    def send(self, payload: dict) -> dict:
        stmts = build_statements(payload)
        total = 0
        for sql, params in stmts:
            res = self.query(sql, params)
            meta = res.get("meta") or {}
            total += int(meta.get("changes") or 0)
        return {"ok": True, "transport": self.name, "statements": len(stmts), "changes": total}


# --------------------------------------------------------------------------- #
# SQL statements (canonical mirror of src/worker.js upsert logic)
# --------------------------------------------------------------------------- #

MEETING_UPSERT = """INSERT INTO meetings (meeting_id, race_date, venue, going, weather)
VALUES (?, ?, ?, ?, ?)
ON CONFLICT(meeting_id) DO UPDATE SET
  race_date=excluded.race_date, venue=excluded.venue,
  going=COALESCE(excluded.going, meetings.going),
  weather=COALESCE(excluded.weather, meetings.weather)"""

RACE_UPSERT = """INSERT INTO races (race_id, meeting_id, race_no, race_name, race_class,
  distance, course, post_time, status)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(race_id) DO UPDATE SET
  meeting_id=excluded.meeting_id, race_no=excluded.race_no,
  race_name=excluded.race_name, race_class=excluded.race_class,
  distance=excluded.distance, course=excluded.course,
  post_time=excluded.post_time, status=excluded.status"""

RUNNER_UPSERT = """INSERT INTO runners (runner_id, race_id, horse_no, horse_code, horse_name,
  jockey, trainer, draw, actual_weight, rating, scratched)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(runner_id) DO UPDATE SET
  race_id=excluded.race_id, horse_no=excluded.horse_no,
  horse_code=excluded.horse_code, horse_name=excluded.horse_name,
  jockey=excluded.jockey, trainer=excluded.trainer, draw=excluded.draw,
  actual_weight=excluded.actual_weight, rating=excluded.rating,
  scratched=excluded.scratched"""

SNAPSHOT_INSERT = """INSERT INTO odds_snapshots
  (race_id, horse_no, captured_at, minutes_to_post, win_odds, place_odds,
   implied_prob, snapshot_tag)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)"""

RESULT_UPSERT = """INSERT INTO race_results
  (race_id, horse_no, placing, finish_time, margin, sectional_json,
   win_dividend, place_dividend)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(race_id, horse_no) DO UPDATE SET
  placing=excluded.placing, finish_time=excluded.finish_time,
  margin=excluded.margin, sectional_json=excluded.sectional_json,
  win_dividend=excluded.win_dividend, place_dividend=excluded.place_dividend"""

REPORT_UPSERT = """INSERT INTO post_race_reports
  (meeting_id, summary_json, narrative_zh, generated_at)
VALUES (?, ?, ?, ?)
ON CONFLICT(meeting_id) DO UPDATE SET
  summary_json=excluded.summary_json, narrative_zh=excluded.narrative_zh,
  generated_at=excluded.generated_at"""

EXTRA_UPSERT = """INSERT INTO match_extra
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
  updated_at=excluded.updated_at"""


def build_statements(payload: dict) -> list[tuple[str, list]]:
    """Payload -> [(sql, params), ...] for the D1 REST transport."""
    out: list[tuple[str, list]] = []
    for m in payload.get("meetings") or []:
        out.append((MEETING_UPSERT, [m.get("meeting_id"), m.get("race_date"), m.get("venue"),
                                     m.get("going"), m.get("weather")]))
    for r in payload.get("races") or []:
        out.append((RACE_UPSERT, [r.get("race_id"), r.get("meeting_id"), r.get("race_no"),
                                  r.get("race_name"), r.get("race_class"), r.get("distance"),
                                  r.get("course"), r.get("post_time"), r.get("status")]))
    for u in payload.get("runners") or []:
        out.append((RUNNER_UPSERT, [u.get("runner_id"), u.get("race_id"), u.get("horse_no"),
                                    u.get("horse_code"), u.get("horse_name"), u.get("jockey"),
                                    u.get("trainer"), u.get("draw"), u.get("actual_weight"),
                                    u.get("rating"), u.get("scratched")]))
    for s in payload.get("snapshots") or []:
        out.append((SNAPSHOT_INSERT, [s.get("race_id"), s.get("horse_no"), s.get("captured_at"),
                                      s.get("minutes_to_post"), s.get("win_odds"),
                                      s.get("place_odds"), s.get("implied_prob"),
                                      s.get("snapshot_tag")]))
    for x in payload.get("results") or []:
        out.append((RESULT_UPSERT, [x.get("race_id"), x.get("horse_no"), x.get("placing"),
                                    x.get("finish_time"), x.get("margin"), x.get("sectional_json"),
                                    x.get("win_dividend"), x.get("place_dividend")]))
    for p in payload.get("reports") or []:
        out.append((REPORT_UPSERT, [p.get("meeting_id"), p.get("summary_json"),
                                    p.get("narrative_zh"), p.get("generated_at")]))
    for e in payload.get("match_extra") or []:
        out.append((EXTRA_UPSERT, [e.get("race_id"), e.get("hk_match_id"), e.get("tipsme_id"),
                                   e.get("tipsme_url"), e.get("league"), e.get("league_en"),
                                   e.get("home_ch"), e.get("away_ch"), e.get("home_en"),
                                   e.get("away_en"), e.get("kickoff"), e.get("status"),
                                   e.get("hdc_line"), e.get("overseas_home"),
                                   e.get("overseas_away"), e.get("basis_note"),
                                   e.get("label_home"), e.get("label_away"),
                                   e.get("diff_home"), e.get("diff_away"),
                                   e.get("updated_at") or iso_hkt()]))
    return out


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #


def _load_env_file() -> None:
    """Load WORKER_INGEST_* from ~/.config/hkjc-odds-14day.env if unset.

    Cron runs with a bare environment, so relying on shell exports means the
    transport silently degrades to "D1 SKIP: no transport configured" every
    scheduled run. The file is the durable source of truth; real environment
    variables still win so a manual override behaves as expected.
    """
    path = Path(os.path.expanduser("~/.config/hkjc-odds-14day.env"))
    if not path.exists():
        return
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if k and not os.environ.get(k):
                os.environ[k] = v
    except OSError:
        pass


def get_transport() -> WorkerTransport | D1RestTransport | None:
    """Pick the transport from environment. Returns None when not configured."""
    _load_env_file()
    worker_url = os.environ.get("WORKER_INGEST_URL", "").strip()
    worker_secret = os.environ.get("WORKER_INGEST_SECRET", "").strip()
    if worker_url and worker_secret:
        return WorkerTransport(worker_url, worker_secret)
    acct = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    db_id = os.environ.get("CLOUDFLARE_D1_DATABASE_ID", "").strip()
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if acct and db_id and token:
        return D1RestTransport(acct, db_id, token)
    return None


def sync_payload(payload: dict, transport=None) -> dict:
    transport = transport or get_transport()
    if transport is None:
        raise RuntimeError(
            "No D1 transport configured. Set WORKER_INGEST_URL + WORKER_INGEST_SECRET "
            "or CLOUDFLARE_ACCOUNT_ID + CLOUDFLARE_D1_DATABASE_ID + CLOUDFLARE_API_TOKEN.")
    return transport.send(payload)


def backfill_from_comparisons(json_path: str | Path = "comparisons.json",
                              transport=None, dry_run: bool = False,
                              payload_out: str | Path | None = None) -> dict:
    """One-time import of the historical comparisons.json snapshot into D1."""
    comparisons = load_comparisons(json_path)
    payload = build_payload(comparisons)
    if payload_out:
        p = Path(payload_out)
        if not p.is_absolute():
            p = ROOT / p
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    summary: dict[str, Any] = {k: len(v) for k, v in payload.items()}
    summary["meetings_list"] = [m["meeting_id"] for m in payload["meetings"]]
    if dry_run:
        summary["dry_run"] = True
        return summary
    res = sync_payload(payload, transport)
    summary["result"] = res
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="D1 sync helper for hkjc-odds-14day")
    ap.add_argument("--backfill", action="store_true",
                    help="import comparisons.json into D1")
    ap.add_argument("--json", default="comparisons.json", help="source json path")
    ap.add_argument("--dry-run", action="store_true", help="build payload, do not send")
    ap.add_argument("--payload-out", default=None, help="also write the payload to this file")
    ap.add_argument("--stats", action="store_true", help="print local payload statistics")
    args = ap.parse_args(argv)

    try:
        if args.stats or args.backfill:
            summary = backfill_from_comparisons(
                args.json, dry_run=(args.dry_run or args.stats),
                payload_out=args.payload_out)
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0
        ap.print_help()
        return 1
    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
