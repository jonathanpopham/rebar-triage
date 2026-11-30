import os
from pathlib import Path
import unittest

from tests.support import provider
from tests.test_assess import AssessmentTests, ROOT


class IntegrationTests(AssessmentTests):
    @unittest.skipUnless(os.environ.get("REBAR_INTEGRATION") == "1", "Set REBAR_INTEGRATION=1 with real TrailTracker and Mermaid installed")
    def test_real_trailtracker_and_mermaid_complete_and_resume(self):
        self.settings["trailtracker"]["command"] = os.environ.get("REBAR_TRAILTRACKER", "trailtracker")
        self.settings["render"] = {"enabled": True, "command": str(ROOT / "node_modules/.bin/mmdc"), "puppeteer_config": os.environ.get("REBAR_PUPPETEER_CONFIG")}
        with provider() as (url, requests):
            self.use_provider(url)
            self.run_cli(expected=0)
            self.assertEqual(self.read("manifest.json")["status"], "complete")
            for name in ("overview", "read", "write", "retry"):
                self.assertIn("<svg", (self.out / f"diagrams/{name}.svg").read_text())
                self.assertTrue((self.out / f"diagrams/{name}.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertIn("Inventory API", (self.out / "diagrams/overview.svg").read_text())
            stage = self.read("stages/trailtracker.json")
            self.assertIn("0.1.1", stage["version"])
            self.assertIn("api.py", stage["graph"])
            count = len(requests)
            self.run_cli("--resume", expected=0)
            self.assertEqual(count, len(requests))
            self.assertTrue(self.read("manifest.json")["stages"]["render"]["reused"])
            self.assertTrue(self.read("manifest.json")["stages"]["trailtracker"]["reused"])


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([IntegrationTests("test_real_trailtracker_and_mermaid_complete_and_resume")])
