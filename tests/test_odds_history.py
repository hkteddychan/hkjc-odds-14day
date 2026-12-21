import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_daily

COMP = [{"frontEndId": "M1", "kickOff": "2026-12-21T20:00:00+08:00", "status": "x",
         "official_had": {"decimal_home": 1.9, "decimal_away": 1.9}, "official_hdc": {}}]

class OddsHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = run_daily.ROOT
        run_daily.ROOT = Path(self.tmp.name)
    def tearDown(self):
        run_daily.ROOT = self.old; self.tmp.cleanup()
    def test_corrupt_file_not_overwritten(self):
        p = run_daily.ROOT / "odds_history.json"
        p.write_text("{corrupt!!", encoding="utf-8")
        with self.assertRaises(Exception):
            run_daily.append_odds_history(COMP, "2026-12-21 12:00:00")
        self.assertEqual(p.read_text(encoding="utf-8"), "{corrupt!!")
    def test_valid_append_still_works(self):
        p = run_daily.ROOT / "odds_history.json"
        p.write_text(json.dumps({"snapshots": []}), encoding="utf-8")
        run_daily.append_odds_history(COMP, "2026-12-21 12:00:00")
        rows = json.loads(p.read_text())["snapshots"]
        self.assertEqual(len(rows), 2)
if __name__ == "__main__":
    unittest.main()
