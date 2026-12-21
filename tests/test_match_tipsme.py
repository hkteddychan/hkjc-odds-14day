import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run_daily import match_tipsme

HK = {"home_ch": "阿仙奴", "away_ch": "車路士", "kickOffTime": "2026-12-21T20:00:00+08:00",
      "league_ch": "英超", "league_en": "Premier League"}

class MatchTipsmeTests(unittest.TestCase):
    def test_exact_match_within_30min(self):
        s = [{"home": "阿仙奴", "away": "車路士", "fullMatchTime": "2026-12-21 20:15", "league": "英超"}]
        self.assertIsNotNone(match_tipsme(HK, s))
    def test_rejects_different_day_same_teams(self):
        s = [{"home": "阿仙奴", "away": "車路士", "fullMatchTime": "2026-12-28 20:00", "league": "英超"}]
        self.assertIsNone(match_tipsme(HK, s))
    def test_rejects_over_30min(self):
        s = [{"home": "阿仙奴", "away": "車路士", "fullMatchTime": "2026-12-21 21:00", "league": "英超"}]
        self.assertIsNone(match_tipsme(HK, s))
    def test_rejects_league_mismatch_when_present(self):
        s = [{"home": "阿仙奴", "away": "車路士", "fullMatchTime": "2026-12-21 20:00", "league": "英足盃"}]
        self.assertIsNone(match_tipsme(HK, s))
    def test_rejects_missing_time(self):
        s = [{"home": "阿仙奴", "away": "車路士", "league": "英超"}]
        self.assertIsNone(match_tipsme(HK, s))
if __name__ == "__main__":
    unittest.main()
