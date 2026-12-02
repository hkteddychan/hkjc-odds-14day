-- hkjc-odds-14day — Racing Intelligence Platform : Cloudflare D1 schema
--
-- Domain note (IMPORTANT):
--   The schema shape below is the one mandated by Issue #1. In this repository
--   the underlying sport is FOOTBALL (HKJC 足智彩 football pools vs Tipsme Asian
--   lines), so the horse-racing column names are mapped onto football concepts:
--
--     meetings            -> one league's card on one date  (meeting_id = "<YYYY-MM-DD>_<LEAGUE_CODE>")
--     races               -> one football match              (race_id = HKJC frontEndId, e.g. "FB9963")
--     runners             -> the two teams of a match        (horse_no 1 = home, 2 = away)
--     runners.draw        -> implied-probability price rank of the team inside that match
--                             (1 = shortest price = favourite). Used for the
--                             "inside / middle / outside price band" bias analysis.
--     runners.jockey      -> side marker "HOME" / "AWAY" (team being backed)
--     runners.trainer     -> league name (competition grouping for the leaderboards)
--     races.distance      -> NULL (not applicable to football)
--     races.course        -> "FOOTBALL"
--     odds_snapshots.win_odds   -> HAD decimal price for that side
--     odds_snapshots.place_odds -> HDC (handicap) decimal price for that side
--     race_results.placing -> 1 = won, 2 = lost, 99 = draw / not settled
--
--   All football-specific extras live in the additive `match_extra` table at the
--   bottom so the mandated tables stay byte-compatible with the issue spec.

CREATE TABLE IF NOT EXISTS meetings (
  meeting_id TEXT PRIMARY KEY,          -- e.g. "2026-12-02_HV"
  race_date TEXT NOT NULL,              -- YYYY-MM-DD
  venue TEXT NOT NULL,                  -- ST or HV
  going TEXT,
  weather TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS races (
  race_id TEXT PRIMARY KEY,             -- e.g. "2026-12-02_HV_R1"
  meeting_id TEXT NOT NULL,
  race_no INTEGER NOT NULL,
  race_name TEXT,
  race_class TEXT,
  distance INTEGER,
  course TEXT,
  post_time TEXT,
  status TEXT DEFAULT 'SCHEDULED',      -- SCHEDULED | COMPLETED | ABANDONED
  FOREIGN KEY (meeting_id) REFERENCES meetings(meeting_id)
);

CREATE TABLE IF NOT EXISTS runners (
  runner_id TEXT PRIMARY KEY,           -- e.g. "2026-12-02_HV_R1_01"
  race_id TEXT NOT NULL,
  horse_no INTEGER NOT NULL,
  horse_code TEXT,
  horse_name TEXT NOT NULL,
  jockey TEXT,
  trainer TEXT,
  draw INTEGER,
  actual_weight INTEGER,
  rating INTEGER,
  scratched INTEGER DEFAULT 0,
  FOREIGN KEY (race_id) REFERENCES races(race_id)
);

CREATE TABLE IF NOT EXISTS odds_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  race_id TEXT NOT NULL,
  horse_no INTEGER NOT NULL,
  captured_at TEXT NOT NULL,            -- ISO8601 timestamp
  minutes_to_post INTEGER,
  win_odds REAL,
  place_odds REAL,
  implied_prob REAL,
  snapshot_tag TEXT,                    -- OVERNIGHT | T60 | T30 | T15 | T5 | CLOSING
  FOREIGN KEY (race_id) REFERENCES races(race_id)
);

CREATE INDEX IF NOT EXISTS idx_snapshots_race_horse ON odds_snapshots(race_id, horse_no, captured_at);
CREATE INDEX IF NOT EXISTS idx_runners_jockey ON runners(jockey);
CREATE INDEX IF NOT EXISTS idx_runners_trainer ON runners(trainer);

CREATE TABLE IF NOT EXISTS race_results (
  race_id TEXT NOT NULL,
  horse_no INTEGER NOT NULL,
  placing INTEGER,                      -- 1, 2, 3, 4... (99 for DNF/PU/SCR)
  finish_time TEXT,
  margin TEXT,
  sectional_json TEXT,
  win_dividend REAL,
  place_dividend REAL,
  PRIMARY KEY (race_id, horse_no),
  FOREIGN KEY (race_id) REFERENCES races(race_id)
);

CREATE TABLE IF NOT EXISTS post_race_reports (
  meeting_id TEXT PRIMARY KEY,
  summary_json TEXT NOT NULL,
  narrative_zh TEXT NOT NULL,
  generated_at TEXT DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (meeting_id) REFERENCES meetings(meeting_id)
);

-- ---------------------------------------------------------------------------
-- Additive: football-only detail not covered by the mandated tables.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS match_extra (
  race_id TEXT PRIMARY KEY,
  hk_match_id TEXT,
  tipsme_id TEXT,
  tipsme_url TEXT,
  league TEXT,
  league_en TEXT,
  home_ch TEXT,
  away_ch TEXT,
  home_en TEXT,
  away_en TEXT,
  kickoff TEXT,
  status TEXT,
  hdc_line TEXT,
  overseas_home REAL,
  overseas_away REAL,
  basis_note TEXT,
  label_home TEXT,
  label_away TEXT,
  diff_home REAL,
  diff_away REAL,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (race_id) REFERENCES races(race_id)
);

CREATE INDEX IF NOT EXISTS idx_races_meeting ON races(meeting_id);
CREATE INDEX IF NOT EXISTS idx_races_status ON races(status);
CREATE INDEX IF NOT EXISTS idx_results_race ON race_results(race_id);
