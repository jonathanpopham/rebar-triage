"""Serial stage engine with atomic, content-addressed checkpoints."""

from contextlib import contextmanager
import fcntl
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import time

from . import __version__
from .adapters import context_for, review, run_tool, tool_identity, trailtracker
from .config import STAGES
from .core import RebarError, digest, read_json, safe_path, sanitize, sanitize_data, write
from .evidence import snapshot
from .prompts import PROMPTS, SYSTEM
from .report import artifacts, render, summary
from .schema import REVIEW
from .validate import consolidate, validate_review


@contextmanager
def output_lock(out):
    out.mkdir(parents=True, exist_ok=True)
    path = safe_path(out, ".run.lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RebarError("Another assessment is using this output directory") from exc
        yield
    finally:
        os.close(fd)


def assess(repo, out, evidence, config, config_hash, resume=False):
    with output_lock(out):
        return _assess(repo, out, evidence, config, config_hash, resume)


def _assess(repo, out, evidence, config, config_hash, resume):
    manifest_path = safe_path(out, "manifest.json")
    old = {}
    if manifest_path.exists():
        if not resume:
            raise RebarError("Output already contains a run; use --resume or choose another directory")
        try:
            old = read_json(manifest_path)
            if old.get("schema") != "rebar.manifest/v1" or not isinstance(old.get("stages"), dict):
                raise ValueError()
        except (ValueError, OSError, AttributeError) as exc:
            raise RebarError("Invalid manifest; choose a fresh output directory") from exc
    elif any(p.name != ".run.lock" for p in out.iterdir()):
        raise RebarError("Output directory is nonempty and is not a Rebar run")
    started = time.monotonic()
    deadline = started + config["budgets"]["seconds"]
    source = snapshot(repo, evidence, config, out)
    tools = {key: tool_identity(config[key]["command"], repo) for key in ("trailtracker", "render")}
    for name, tool in tools.items():
        if tool["available"] and (name != "render" or config["render"]["enabled"]):
            try:
                tool["version"] = run_tool([tool["command"], "version" if name == "trailtracker" else "--version"], out, min(10, deadline - time.monotonic())).strip()
            except RebarError as exc:
                tool["version_error"] = str(exc)
            # npm's installed dependency lock captures transitive renderer changes.
            for parent in Path(tool["command"]).parents:
                if parent.name == "node_modules" and (parent / ".package-lock.json").is_file():
                    tool["dependency_lock_sha256"] = digest((parent / ".package-lock.json").read_bytes())
                    break
    renderer_config = config["render"].get("puppeteer_config")
    if renderer_config:
        path = Path(renderer_config).resolve()
        if path.is_relative_to(repo):
            raise RebarError("Renderer configuration must be operator-owned outside the target")
        tools["render"]["configuration_sha256"] = digest(path.read_bytes())
        config["render"]["puppeteer_config"] = str(path)
    implementation = digest({p.name: digest(p.read_bytes()) for p in Path(__file__).parent.glob("*.py")})
    inputs = {"snapshot": source["identity"], "configuration": config_hash, "prompts": digest([SYSTEM, PROMPTS, REVIEW]),
              "implementation": implementation, "tools": tools, "python": platform.python_version(),
              "dependencies": {name: version(name) for name in ("PyYAML", "jsonschema")}}
    base = digest(inputs)
    manifest = {"schema": "rebar.manifest/v1", "version": __version__, "status": "running", "inputs": inputs,
                "repository": source["git"], "configuration": sanitize_data(config), "stages": {},
                "omissions": list(source["omissions"]), "reserved_cost_usd": old.get("reserved_cost_usd", 0), "artifacts": [],
                "data_boundary": "Only bounded sanitized source/runtime snapshot and graph/review context sent to the explicitly configured provider. No target execution, remediation or publication."}
    if not any(f["kind"] == "runtime" for f in source["files"]):
        manifest["omissions"].append("No sanitized runtime evidence supplied; deployed behavior is unverified.")
    write(out, "manifest.json", manifest)

    def checkpoint(name, key, operation):
        previous = old.get("stages", {}).get(name, {})
        relative = f"stages/{name}.json"
        # Never trust an arbitrary path from a checkpoint when deciding reuse.
        if previous.get("status") == "complete" and previous.get("key") == key and previous.get("output") == relative:
            try:
                path = safe_path(out, relative)
                raw = path.read_bytes()
                if digest(raw) == previous.get("output_sha256"):
                    cached = json.loads(raw)
                    if name in STAGES:
                        validate_review(cached["review"])
                    if name == "render" and any(digest(safe_path(out, a["path"]).read_bytes()) != a["sha256"] for a in cached["artifacts"]):
                        raise ValueError("Rendered artifact changed")
                    manifest["stages"][name] = {**previous, "reused": True}
                    write(out, "manifest.json", manifest)
                    return cached
            except (OSError, ValueError, KeyError, TypeError, RebarError):
                pass
        state = {"status": "running", "key": key, "output": relative, "reused": False}
        safe_path(out, relative).unlink(missing_ok=True)
        manifest["stages"][name] = state
        write(out, "manifest.json", manifest)
        try:
            result = operation()
            write(out, relative, result)
            state.update(status="complete", output_sha256=digest(safe_path(out, relative).read_bytes()))
            return result
        except KeyboardInterrupt:
            state.update(status="interrupted", error="Interrupted by operator")
            raise
        except (RebarError, OSError, ValueError, KeyError, TypeError) as exc:
            state.update(status="failed", error=sanitize(str(exc))[:1000])
            return {}
        finally:
            write(out, "manifest.json", manifest)

    reviews = {}
    transmitted = {}
    interrupted = False
    try:
        source_path = out / source["directory"] / "source"
        source_path.mkdir(parents=True, exist_ok=True)
        graph = checkpoint("trailtracker", digest([base, "trailtracker"]), lambda: trailtracker(tools["trailtracker"], source_path, out, deadline))
        manifest["tool_versions"] = {"rebar": __version__, "python": platform.python_version(), "trailtracker": graph.get("version", "unavailable"), "renderer": "not run"}
        for stage in STAGES:
            if stage not in config["stages"]:
                manifest["stages"][stage] = {"status": "disabled", "reused": False}
                manifest["omissions"].append(f"Review stage disabled by operator: {stage}")
                continue
            prior = reviews if stage == "consolidation" else {}
            key = digest([base, stage, graph, prior])

            def perform(stage=stage, prior=prior):
                payload, omitted = context_for(stage, source, graph, prior, config)
                def reserve(amount):
                    manifest["reserved_cost_usd"] += amount
                    write(out, "manifest.json", manifest)
                result, usage = review(config, payload, deadline, manifest["reserved_cost_usd"], reserve)
                validate_review(result)
                return {"review": result, "request": usage, "omissions": omitted}

            result = checkpoint(stage, key, perform)
            if result:
                reviews[stage] = result["review"]
                transmitted[stage] = result["request"]["transmitted_files"]
                manifest["omissions"].extend(result["omissions"])
            else:
                manifest["omissions"].append(f"Review unavailable: {stage}")
    except KeyboardInterrupt:
        interrupted = True
    # Consolidation and source-only output remain useful after provider/tool interruption.
    data = consolidate(reviews, source, config, transmitted)
    # Remove stale managed presentation artifacts; retain checkpoints and snapshots for resume.
    for entry in old.get("artifacts", []):
        name = entry.get("path", "")
        if name.startswith("adrs/"):
            path = safe_path(out, name)
            if path.is_file():
                path.unlink()
    paths = artifacts(out, data, source, config)
    manifest["stages"]["validate"] = {"status": "complete" if not data["validation_issues"] else "partial", "issues": len(data["validation_issues"])}
    if config["render"]["enabled"] and not interrupted:
        try:
            def render_current():
                # Only a cache miss removes old images; failed rerenders cannot advertise stale diagrams.
                for entry in old.get("artifacts", []):
                    if entry["path"].endswith((".svg", ".png")):
                        safe_path(out, entry["path"]).unlink(missing_ok=True)
                return render(out, paths, config, tools["render"], deadline)
            rendered = checkpoint("render", digest([base, paths, [safe_path(out, p).read_text() for p in paths]]), render_current)
            manifest.setdefault("tool_versions", {})["renderer"] = rendered.get("version", "unavailable")
        except KeyboardInterrupt:
            interrupted = True
    else:
        for entry in old.get("artifacts", []):
            if entry["path"].endswith((".svg", ".png")):
                safe_path(out, entry["path"]).unlink(missing_ok=True)
        manifest["stages"]["render"] = {"status": "disabled" if not config["render"]["enabled"] else "interrupted", "reused": False}
    statuses = [s["status"] for s in manifest["stages"].values()]
    incomplete = any(s not in ("complete", "disabled") for s in statuses)
    incomplete |= any("context:" in omission or "collection budget" in omission for omission in manifest["omissions"])
    manifest["status"] = "interrupted" if interrupted else "incomplete" if incomplete else "complete"
    manifest["elapsed_seconds"] = round(time.monotonic() - started, 3)
    summary(out, data, manifest)
    manifest["artifacts"] = [{"path": p.relative_to(out).as_posix(), "sha256": digest(p.read_bytes())} for p in sorted(out.rglob("*")) if p.is_file() and not p.is_symlink() and p.name != "manifest.json" and not any(part.startswith(("_", ".")) for part in p.relative_to(out).parts)]
    write(out, "manifest.json", manifest)
    return 130 if interrupted else 2 if incomplete else 0
