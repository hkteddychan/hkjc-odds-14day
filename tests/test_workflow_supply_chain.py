import re, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows"

class SupplyChainTests(unittest.TestCase):
    def test_scraper_pinned_to_sha(self):
        for name in ("daily-refresh.yml", "personal-refresh.yml"):
            text = (WF / name).read_text()
            self.assertRegex(text, r"SCRAPER_SHA pinned: [0-9a-f]{40}", name)
            self.assertNotIn("git clone --depth 1 https://github.com/sososo829", text, name)
    def test_actions_pinned_to_sha(self):
        for p in WF.glob("*.yml"):
            if p.name == "dns-emergency.yml":
                continue
            for m in re.finditer(r"uses:\s*([\w./-]+)@(\S+)", p.read_text()):
                self.assertRegex(m.group(2), r"^[0-9a-f]{40}$", f"{p.name} {m.group(1)}")
    def test_fetch_step_has_no_secret(self):
        text = (WF / "daily-refresh.yml").read_text()
        fetch = text.split("Fetch odds + results")[1].split("- name:")[0]
        self.assertNotIn("secrets.", fetch)
if __name__ == "__main__":
    unittest.main()
