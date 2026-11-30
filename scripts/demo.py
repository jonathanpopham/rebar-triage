#!/usr/bin/env python3
"""Exercise actual application operations against an explicitly synthetic provider."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.support import provider  # noqa: E402


def identity(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    parser.add_argument("--trailtracker", default="trailtracker")
    parser.add_argument("--renderer", default=str(ROOT / "node_modules/.bin/mmdc"))
    parser.add_argument("--puppeteer-config")
    args = parser.parse_args()
    out = Path(args.out).resolve()
    print("Feature demo: source-backed assessment, diagrams, ADRs, triage and resume", flush=True)
    print("Provider: deterministic local HTTP contract fixture; does not measure model reasoning quality.", flush=True)
    with tempfile.TemporaryDirectory(prefix="rebar-demo-") as temporary, provider() as (endpoint, requests):
        root = Path(temporary).resolve()
        target = root / "shop"
        shutil.copytree(ROOT / "fixtures/shop", target)
        before = identity(target)
        config = root / "rebar.json"
        config.write_text(json.dumps({"provider": {"adapter": "openai-compatible", "endpoint": endpoint, "model": "fixture-contract"}, "trailtracker": {"command": args.trailtracker}, "render": {"command": args.renderer, "puppeteer_config": args.puppeteer_config}}))
        command = [sys.executable, "-m", "rebar", "assess", str(target), "--config", str(config), "--out", str(out)]
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONDONTWRITEBYTECODE="1")
        print("Input: inventory reservation reads stock and later overwrites it; concurrency requirement: no overselling.", flush=True)
        print("Before: files=" + json.dumps(before, sort_keys=True), flush=True)
        result = subprocess.run(command, env=env)
        manifest = json.loads((out / "manifest.json").read_text())
        data = json.loads((out / "findings.json").read_text())
        print(f"Observed exit={result.returncode}, status={manifest['status']}", flush=True)
        for name, stage in manifest["stages"].items():
            print(f"Stage {name}: {stage['status']} {stage.get('error', '')}", flush=True)
        for item in data["findings"]:
            print(json.dumps({k: item[k] for k in ("id", "title", "triage", "evidence_class", "evidence", "action", "acceptance_criteria")}), flush=True)
        print("First three actions: " + json.dumps(data["first_three_actions"]), flush=True)
        print("After: target unchanged=" + str(identity(target) == before), flush=True)
        count = len(requests)
        resumed = subprocess.run(command + ["--resume"], env=env)
        resumed_manifest = json.loads((out / "manifest.json").read_text())
        print(f"Resume exit={resumed.returncode}; additional model requests={len(requests) - count}", flush=True)
        print("Reused stages: " + ", ".join(k for k, v in resumed_manifest["stages"].items() if v.get("reused")), flush=True)
        print("Artifacts: " + ", ".join(a["path"] for a in resumed_manifest["artifacts"]), flush=True)
        return result.returncode or resumed.returncode or (1 if identity(target) != before else 0)


if __name__ == "__main__":
    raise SystemExit(main())
