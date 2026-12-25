import sys, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from render_ui import staleness_banner, render_page
HKT = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 21, 21, 0, tzinfo=HKT)

class StalenessTests(unittest.TestCase):
    def test_fresh_no_banner(self):
        self.assertEqual(staleness_banner({"generated_at_hkt": "2026-12-21 20:30:00（香港時間）"}, NOW), "")
    def test_old_shows_expired(self):
        html = staleness_banner({"generated_at_hkt": "2026-12-21 12:00:00（香港時間）"}, NOW)
        self.assertIn("已過期", html)
    def test_missing_time_warns(self):
        self.assertIn("已過期", staleness_banner({}, NOW))
    def test_page_includes_banner_when_old(self):
        page = render_page({"matches": []}, {"generated_at_hkt": "2020-01-01 00:00:00（香港時間）"})
        self.assertIn("已過期", page)
if __name__ == "__main__":
    unittest.main()
