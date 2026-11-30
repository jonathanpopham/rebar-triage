#!/usr/bin/env python3
"""Selected invariant mutations in disposable copies, with an unmodified control."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MUTANTS = [
    ("source-range", "validate.py", 'and 1 <= ref["start"] <= ref["end"] <= file["lines"]', 'and True', "tests.test_boundaries.BoundaryTests.test_valid_path_but_impossible_lines_and_false_runtime_claim_rejected"),
    ("snapshot-cache", "runner.py", '"snapshot": source["identity"]', '"snapshot": "constant"', "tests.test_assess.AssessmentTests.test_resume_and_source_evidence_config_tool_changes"),
    ("redaction", "core.py", 'text = re.sub(pattern, lambda m: "[REDACTED]" + "\\n" * m[0].count("\\n"), text, flags=re.I)', 'text = text', "tests.test_assess.AssessmentTests.test_read_only_redacted_snapshot_and_no_target_execution"),
    ("remote-opt-in", "config.py", 'if not local and (p.get("external") is not True or url.scheme != "https"):', 'if False:', "tests.test_boundaries.BoundaryTests.test_remote_opt_in_required_even_with_prices"),
    ("failed-call-budget", "adapters.py", 'reserve(reservation)', 'reserve(0)', "tests.test_boundaries.BoundaryTests.test_failed_requests_consume_budget_across_resume"),
    ("unseen-evidence", "validate.py", 'if visible is not None:', 'if False:', "tests.test_boundaries.BoundaryTests.test_stage_cannot_cite_a_file_omitted_from_its_context"),
    ("dependency-order", "validate.py", 'if not any(d in pending for d in f["dependencies"]) and f["id"] not in blocked', 'if f["id"] not in blocked', "tests.test_boundaries.BoundaryTests.test_cycle_and_missing_dependency_do_not_become_first_actions"),
]


def execute(root, names):
    env = dict(os.environ, PYTHONPATH=str(root / "src"), PYTHONDONTWRITEBYTECODE="1", REBAR_INTEGRATION="0")
    try:
        result = subprocess.run([sys.executable, "-m", "unittest", *names, "-v"], cwd=root, env=env, capture_output=True, text=True, timeout=90)
        log = result.stdout + result.stderr
        if result.returncode == 0:
            return "passed", log
        # Import/syntax/runtime setup errors are invalid mutants, never kills.
        if "ERROR:" in log or "SyntaxError" in log or "ImportError" in log or "ModuleNotFoundError" in log:
            return "invalid", log
        return ("killed" if "FAIL:" in log and "AssertionError" in log else "invalid"), log
    except subprocess.TimeoutExpired:
        return "timed-out", "Timed out after 90 seconds"


def main():
    results = []
    with tempfile.TemporaryDirectory(prefix="rebar-mutations-") as temporary:
        root = Path(temporary)
        for directory in ("src", "tests", "fixtures"):
            shutil.copytree(ROOT / directory, root / directory, ignore=shutil.ignore_patterns("__pycache__"))
        status, log = execute(root, sorted({m[4] for m in MUTANTS}))
        print(f"Unmodified control: {status}", flush=True)
        if status != "passed":
            print(log)
            return 1
        for name, filename, before, after, test in MUTANTS:
            path = root / "src/rebar" / filename
            original = path.read_text()
            if original.count(before) != 1:
                results.append({"mutant": name, "status": "invalid", "reason": "Mutation anchor is not unique"})
                continue
            try:
                path.write_text(original.replace(before, after, 1))
                status, log = execute(root, [test])
                status = "survived" if status == "passed" else status
                results.append({"mutant": name, "status": status, "test": test})
                print(f"{name}: {status}", flush=True)
                if status != "killed":
                    print(log)
            finally:
                path.write_text(original)
    print(json.dumps({"scope": "Seven selected invariants, not an exhaustive mutation score", "results": results}, indent=2))
    return 0 if all(r["status"] == "killed" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
