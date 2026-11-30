import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.support import finding, provider, reference

ROOT = Path(__file__).resolve().parents[1]


class AssessmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "shop"
        shutil.copytree(ROOT / "fixtures/shop", self.repo)
        self.out = self.root / "report"
        self.config = self.root / "rebar.json"
        self.settings = {"render": {"enabled": False}, "trailtracker": {"command": "/missing/trailtracker"}}

    def run_cli(self, *extra, expected=2):
        self.config.write_text(json.dumps(self.settings))
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run([sys.executable, "-m", "rebar", "assess", str(self.repo), "--config", str(self.config), "--out", str(self.out), *extra], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def use_provider(self, endpoint):
        self.settings["provider"] = {"adapter": "openai-compatible", "endpoint": endpoint, "model": "fixture-contract"}

    def read(self, name):
        return json.loads((self.out / name).read_text())

    def test_artifacts_source_finding_ambiguity_and_adr_separation(self):
        with provider() as (url, requests):
            self.use_provider(url)
            self.run_cli()
        for name in ["report.md", "findings.json", "components.md", "retry-policy.md", "adrs/index.md", "backlog.md", "manifest.json", "diagrams/overview.mmd", "diagrams/read.mmd", "diagrams/write.mmd", "diagrams/retry.mmd"]:
            self.assertTrue((self.out / name).is_file(), name)
        findings = self.read("findings.json")["findings"]
        self.assertTrue(any(f["triage"] == "Fix now" and f["evidence"][0]["path"] == "api.py" for f in findings))
        self.assertTrue(any(f["triage"] == "Investigate next" and f["evidence_class"] == "Unknown" for f in findings))
        self.assertEqual({f["triage"] for f in findings}, {"Fix now", "Investigate next", "Defer with a trigger", "Keep"})
        self.assertTrue(all(f["acceptance_criteria"] and f["id"].startswith("RB-") for f in findings))
        index = (self.out / "adrs/index.md").read_text()
        self.assertIn("0001-sqlite.md", index)
        self.assertIn("Documented decision", index)
        self.assertIn("Newly proposed change", index)
        self.assertEqual(len(requests), 8)
        diagram = (self.out / "diagrams/overview.mmd").read_text()
        self.assertIn("Inventory API", diagram)
        self.assertIn("SQLite inventory", diagram)
        self.assertIn("Boundary: Application host", diagram)
        self.assertIn("unverified", (self.out / "diagrams/retry.mmd").read_text())
        report = (self.out / "report.md").read_text()
        self.assertIn("First three actions", report)
        self.assertIn("deployment", report.lower())

    def test_invalid_source_reference_cannot_support_fix_now(self):
        def invalid(result, request):
            if request["stage"] == "databases":
                result["findings"][0]["evidence"] = [reference("../outside.py", 0, 900)]
            return result
        with provider(invalid) as (url, _):
            self.use_provider(url)
            self.run_cli()
        data = self.read("findings.json")
        self.assertTrue(data["validation_issues"])
        self.assertFalse(any(f["triage"] == "Fix now" for f in data["findings"]))

    def test_read_only_redacted_snapshot_and_no_target_execution(self):
        (self.repo / "evil.py").write_text(f"open({str(self.root / 'EXECUTED')!r}, 'w').write('bad')\npassword = 'do-not-transmit-me'\n")
        (self.repo / ".env").write_text("TOKEN=never-send-env\n")
        (self.repo / "escape.py").symlink_to(self.config)
        before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in self.repo.rglob("*") if p.is_file() and not p.is_symlink()}
        with provider() as (url, requests):
            self.use_provider(url)
            self.run_cli()
        after = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in self.repo.rglob("*") if p.is_file() and not p.is_symlink()}
        self.assertEqual(before, after)
        self.assertFalse((self.root / "EXECUTED").exists())
        context = json.dumps(requests)
        self.assertNotIn("do-not-transmit-me", context)
        self.assertNotIn("never-send-env", context)
        self.assertNotIn('"path": "escape.py"', context)
        self.assertIn("[REDACTED]", context)

    def test_missing_tools_and_provider_are_honest_partial_results(self):
        self.run_cli()
        manifest = self.read("manifest.json")
        self.assertEqual(manifest["status"], "incomplete")
        self.assertEqual(manifest["stages"]["trailtracker"]["status"], "failed")
        self.assertEqual(manifest["stages"]["purpose"]["status"], "failed")
        self.assertIn("manual", (self.out / "report.md").read_text().lower())

    def test_provider_failure_keeps_inventory_and_diagnostics(self):
        with provider(fail=True) as (url, _):
            self.use_provider(url)
            self.run_cli()
        self.assertTrue((self.out / "components.md").exists())
        stage = self.read("manifest.json")["stages"]["databases"]
        self.assertEqual(stage["status"], "failed")
        self.assertIn("503", stage["error"])

    def test_resume_and_source_evidence_config_tool_changes(self):
        evidence = self.root / "runtime"
        evidence.mkdir()
        (evidence / "trace.txt").write_text("No deployment version supplied\n")
        with provider() as (url, requests):
            self.use_provider(url)
            self.run_cli("--evidence", str(evidence))
            count = len(requests)
            self.run_cli("--resume", "--evidence", str(evidence))
            self.assertEqual(len(requests), count)
            self.assertTrue(self.read("manifest.json")["stages"]["databases"]["reused"])
            for change in [
                lambda: (self.repo / "api.py").write_text((self.repo / "api.py").read_text() + "\n# changed\n"),
                lambda: (evidence / "trace.txt").write_text("Different evidence\n"),
                lambda: self.settings.update(requirements={"journeys": ["Reserve stock"]}),
                lambda: self.settings["trailtracker"].update(command="/different/missing/trailtracker"),
            ]:
                change()
                self.run_cli("--resume", "--evidence", str(evidence))
                self.assertGreater(len(requests), count)
                count = len(requests)

    def test_corrupt_or_interrupted_checkpoint_is_recomputed(self):
        with provider() as (url, requests):
            self.use_provider(url)
            self.run_cli()
            manifest = self.read("manifest.json")
            stage = manifest["stages"]["databases"]
            (self.out / stage["output"]).write_text('{"corrupt":true}')
            manifest["stages"]["purpose"]["status"] = "running"
            (self.out / "manifest.json").write_text(json.dumps(manifest))
            count = len(requests)
            self.run_cli("--resume")
            self.assertEqual(len(requests) - count, 2)

    def test_duplicate_findings_merge_and_disagreements_survive(self):
        def duplicate(result, request):
            if request["stage"] in ["security", "capacity"]:
                item = finding()
                if request["stage"] == "capacity":
                    item["triage"] = "Investigate next"
                result["findings"] = [item]
            return result
        with provider(duplicate) as (url, _):
            self.use_provider(url)
            self.run_cli()
        items = [f for f in self.read("findings.json")["findings"] if f["key"] == "lost-update"]
        self.assertEqual(len(items), 1)
        self.assertEqual(len(items[0]["reviews"]), 3)
        self.assertTrue(items[0]["disagreements"])

    def test_dependency_order_and_cycles_are_explicit(self):
        def dependent(result, request):
            if request["stage"] == "failures":
                result["findings"][0]["dependencies"] = ["lost-update"]
            return result
        with provider(dependent) as (url, _):
            self.use_provider(url)
            self.run_cli()
        data = self.read("findings.json")
        order = {f["key"]: n for n, f in enumerate(data["findings"])}
        self.assertLess(order["lost-update"], order["replay"])
        self.assertEqual(data["first_three_actions"][0], data["findings"][0]["id"])

    def test_unsafe_output_and_remote_provider_config_rejected(self):
        self.out = self.repo / "report"
        self.run_cli(expected=3)
        self.assertFalse(self.out.exists())
        self.out = self.root / "report"
        self.use_provider("https://example.com/v1")
        self.run_cli(expected=3)
        self.assertFalse(self.out.exists())

    def test_output_symlink_rejected(self):
        victim = self.root / "victim"
        victim.mkdir()
        self.out.symlink_to(victim, target_is_directory=True)
        self.run_cli(expected=3)
        self.assertEqual(list(victim.iterdir()), [])

    def test_context_and_time_budgets_produce_visible_omissions(self):
        self.settings["budgets"] = {"context_chars": 100, "seconds": 0.01}
        with provider() as (url, requests):
            self.use_provider(url)
            self.run_cli()
        manifest = self.read("manifest.json")
        self.assertEqual(manifest["status"], "incomplete")
        self.assertTrue(manifest["omissions"])

    def test_renderer_failure_is_explicit(self):
        self.settings["render"] = {"enabled": True, "command": "/missing/mmdc"}
        with provider() as (url, _):
            self.use_provider(url)
            self.run_cli()
        self.assertEqual(self.read("manifest.json")["stages"]["render"]["status"], "failed")
        self.assertTrue((self.out / "diagrams/overview.mmd").is_file())


if __name__ == "__main__":
    unittest.main()
