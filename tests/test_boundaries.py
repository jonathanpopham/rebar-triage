import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import unittest

from tests.support import finding, provider, reference
from tests.test_assess import AssessmentTests, ROOT


class BoundaryTests(AssessmentTests):
    # Inherit setup/helpers, without running the parent suite a second time.
    def test_remote_opt_in_required_even_with_prices(self):
        self.use_provider("https://example.com/v1")
        self.settings["provider"].update(input_usd_per_million=1, output_usd_per_million=1)
        self.run_cli(expected=3)
        self.assertFalse(self.out.exists())

    def test_tool_version_change_invalidates_cached_reviews(self):
        tool = self.root / "tool.py"
        tool_version = self.root / "tool-version.txt"
        tool_version.write_text("version-one")
        tool.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nprint(Path({str(tool_version)!r}).read_text())\n")
        tool.chmod(0o755)
        self.settings["trailtracker"]["command"] = str(tool)
        with provider() as (url, requests):
            self.use_provider(url)
            self.run_cli()
            count = len(requests)
            tool_version.write_text("version-two")
            self.run_cli("--resume")
            self.assertGreater(len(requests), count)

    def test_failed_requests_consume_budget_across_resume(self):
        self.settings["budgets"] = {"output_tokens": 1000, "cost_usd": 0.001}
        with provider(fail=True) as (url, requests):
            self.use_provider(url)
            self.settings["provider"].update(input_usd_per_million=0, output_usd_per_million=1)
            self.run_cli()
            self.assertEqual(len(requests), 1)
            self.assertEqual(self.read("manifest.json")["reserved_cost_usd"], 0.001)
            self.run_cli("--resume")
            self.assertEqual(len(requests), 1)

    def test_failed_refresh_does_not_leave_stale_stage_output(self):
        with provider() as (url, _):
            self.use_provider(url)
            self.run_cli()
        self.assertTrue((self.out / "stages/databases.json").exists())
        with provider(fail=True) as (url, _):
            self.use_provider(url)
            self.run_cli("--resume")
        self.assertFalse((self.out / "stages/databases.json").exists())

    def test_graph_hotspots_guide_context_selection(self):
        from rebar.adapters import context_for
        from rebar.config import DEFAULTS
        files = [{"kind": "source", "path": name, "text": "example", "lines": 1} for name in ("a.py", "z-critical.py")]
        graph = {"brief": json.dumps({"hotspots": {"fan_in": [{"file": "z-critical.py"}]}})}
        payload, _ = context_for("databases", {"files": files}, graph, {}, DEFAULTS)
        self.assertEqual(payload["files"][0]["path"], "z-critical.py")

    def test_cycle_and_missing_dependency_do_not_become_first_actions(self):
        def cycle(result, request):
            if request["stage"] == "databases":
                result["findings"][0]["dependencies"] = ["replay"]
            if request["stage"] == "failures":
                result["findings"][0]["dependencies"] = ["lost-update"]
                orphan = finding("Missing prerequisite", "Investigate next")
                orphan.update(key="orphan", dependencies=["nonexistent"])
                result["findings"].append(orphan)
            return result
        with provider(cycle) as (url, _):
            self.use_provider(url)
            self.run_cli()
        data = self.read("findings.json")
        blocked = {f["id"] for f in data["findings"] if f["key"] in ("lost-update", "replay", "orphan")}
        self.assertTrue(blocked.isdisjoint(data["first_three_actions"]))
        self.assertTrue(blocked <= set(data["blocked_findings"]))

    def test_valid_path_but_impossible_lines_and_false_runtime_claim_rejected(self):
        def invalid(result, request):
            if request["stage"] == "databases":
                result["findings"][0]["evidence"] = [reference("api.py", 2, 10000)]
            if request["stage"] == "failures":
                result["findings"][0].update(evidence_class="Observed at runtime", triage="Fix now")
            return result
        with provider(invalid) as (url, _):
            self.use_provider(url)
            self.run_cli()
        self.assertTrue(all(f["triage"] != "Fix now" for f in self.read("findings.json")["findings"]))

    def test_invalid_schema_is_a_failed_stage(self):
        def invalid(result, request):
            if request["stage"] == "databases":
                del result["findings"][0]["acceptance_criteria"]
            return result
        with provider(invalid) as (url, _):
            self.use_provider(url)
            self.run_cli()
        self.assertEqual(self.read("manifest.json")["stages"]["databases"]["status"], "failed")

    def test_stage_cannot_cite_a_file_omitted_from_its_context(self):
        # The operator supplied the file, but this request never received it.
        (self.repo / "zz-hidden.txt").write_text("s" * 45000)
        self.settings["budgets"] = {"context_chars": 20000}
        def hidden(result, request):
            if request["stage"] == "databases":
                result["findings"][0]["evidence"] = [reference("zz-hidden.txt", 1, 1)]
            return result
        with provider(hidden) as (url, _):
            self.use_provider(url)
            self.run_cli()
        self.assertFalse(any(f["triage"] == "Fix now" for f in self.read("findings.json")["findings"]))

    def test_git_fsmonitor_is_not_executed(self):
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        hook = self.repo / "fsmonitor.sh"
        hook.write_text(f"#!/bin/sh\ntouch '{self.root / 'EXECUTED'}'\n")
        hook.chmod(0o755)
        subprocess.run(["git", "-C", str(self.repo), "config", "core.fsmonitor", str(hook)], check=True)
        self.run_cli()
        self.assertFalse((self.root / "EXECUTED").exists())

    def test_git_clean_filter_is_not_executed(self):
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        (self.repo / ".gitattributes").write_text("api.py filter=tripwire\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        hook = self.repo / "clean-filter.sh"
        hook.write_text(f"#!/bin/sh\ntouch '{self.root / 'EXECUTED'}'\ncat\n")
        hook.chmod(0o755)
        subprocess.run(["git", "-C", str(self.repo), "config", "filter.tripwire.clean", str(hook)], check=True)
        (self.repo / "api.py").write_text((self.repo / "api.py").read_text().replace("stock - quantity", "stock + quantity"))
        self.run_cli()
        self.assertFalse((self.root / "EXECUTED").exists())

    def test_nested_artifact_symlink_does_not_escape_output(self):
        self.run_cli()
        victim = self.root / "victim"
        victim.write_text("preserve me")
        artifact = self.out / "report.md"
        artifact.unlink()
        artifact.symlink_to(victim)
        self.run_cli("--resume", expected=3)
        self.assertEqual(victim.read_text(), "preserve me")

    def test_real_interrupt_saves_partial_results_and_resumes(self):
        arrived = threading.Event()
        release = threading.Event()
        def pause(result, request):
            if request["stage"] == "architecture" and not release.is_set():
                arrived.set()
                release.wait(15)
            return result
        with provider(pause) as (url, requests):
            self.use_provider(url)
            self.config.write_text(json.dumps(self.settings))
            env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONDONTWRITEBYTECODE="1")
            process = subprocess.Popen([sys.executable, "-m", "rebar", "assess", str(self.repo), "--config", str(self.config), "--out", str(self.out)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                self.assertTrue(arrived.wait(10))
                process.send_signal(signal.SIGINT)
                stdout, stderr = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 130, stdout + stderr)
                self.assertEqual(self.read("manifest.json")["stages"]["architecture"]["status"], "interrupted")
                self.assertTrue((self.out / "report.md").exists())
                count = len(requests)
                release.set()
                self.run_cli("--resume")
                self.assertEqual(len(requests) - count, 7)
                self.assertTrue(self.read("manifest.json")["stages"]["purpose"]["reused"])
            finally:
                release.set()
                if process.poll() is None:
                    process.kill()
                    process.communicate()


def load_tests(loader, tests, pattern):
    names = [name for name in BoundaryTests.__dict__ if name.startswith("test_")]
    return unittest.TestSuite(BoundaryTests(name) for name in names)
