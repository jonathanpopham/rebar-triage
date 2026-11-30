"""Trusted operator-selected tools and a tool-free OpenAI-compatible adapter."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .core import RebarError, digest, encoded, sanitize, sanitize_data
from .prompts import PROMPTS, SYSTEM
from .schema import REVIEW


def tool_identity(command, forbidden):
    executable = shutil.which(command)
    if not executable:
        return {"command": command, "available": False}
    path = Path(executable).resolve()
    if path.is_relative_to(forbidden):
        raise RebarError("Tool resolves to target code; refusing execution")
    return {"command": str(path), "available": True, "sha256": digest(path.read_bytes())}


def run_tool(command, out, timeout):
    if timeout <= 0:
        raise RebarError("Time budget exhausted")
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("TRAILTRACKER_"):
            env.pop(key)
    # Cache destinations under output; tools run against the sanitized snapshot.
    env.update(XDG_CACHE_HOME=str(out / "_cache"))
    try:
        result = subprocess.run(command, cwd=out, capture_output=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired as exc:
        raise RebarError("Tool time budget exhausted") from exc
    except OSError as exc:
        raise RebarError("Tool unavailable: " + str(exc.filename)) from exc
    if result.returncode:
        raise RebarError(f"Tool exited {result.returncode}: {sanitize(result.stderr.decode(errors='replace')[:1000])}")
    if len(result.stdout) > 20_000_000:
        raise RebarError("Tool output exceeds 20 MB limit")
    return sanitize(result.stdout.decode("utf-8", errors="replace"))


def trailtracker(tool, source, out, deadline):
    command = tool["command"]
    def invoke(args):
        return run_tool([command, *args], out, min(60, deadline - time.monotonic()))
    help_text = invoke(["help"])
    capabilities = json.loads(invoke(["capabilities"]))
    names = {entry["name"] for entry in capabilities.get("commands", [])}
    if not {"brief", "stats", "graph", "extract"} <= names:
        raise RebarError("Installed TrailTracker lacks required documented capabilities")
    result = {"version": invoke(["version"]).strip(), "capabilities": capabilities, "help": help_text,
              "limitations": "Heuristic domains/layers; language-dependent coverage, dynamic/framework/cross-language resolution gaps. Verify relationships against source. No runtime proof."}
    for name, args in {"brief": ["brief", str(source), "--json"], "stats": ["stats", str(source), "--json"], "graph": ["graph", str(source)], "domains": ["extract", "domains", str(source)], "layers": ["extract", "layers", str(source)]}.items():
        result[name] = invoke(args)
    return result


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RebarError("Provider redirects are disabled to preserve data boundaries")


def context_for(stage, snapshot, graph, previous, config):
    payload = {"stage": stage, "task": PROMPTS[stage], "requirements": sanitize_data(config["requirements"]),
               "files": [], "graph": {}, "prior_reviews": {}, "response_schema": REVIEW}
    maximum = config["budgets"]["context_chars"]
    omitted = []
    if len(SYSTEM) + len(encoded(payload)) > maximum:
        raise RebarError("Context budget too small for instructions and schema; no data transmitted")
    # Reserve modest graph space, then select complete files; line numbering is never shifted.
    for key in ("version", "limitations", "stats", "brief", "domains", "layers"):
        if key in graph:
            candidate = dict(payload["graph"], **{key: graph[key]})
            if len(encoded(candidate)) < maximum // 5:
                payload["graph"] = candidate
            else:
                omitted.append(f"context:{stage}:graph:{key}")
    graph_paths = set()
    try:
        brief = json.loads(graph.get("brief", "{}"))
        for section in ("hotspots", "entry_points"):
            for entries in brief.get(section, {}).values():
                graph_paths.update(entry["file"] for entry in entries if isinstance(entry, dict) and "file" in entry)
    except (ValueError, TypeError, AttributeError):
        omitted.append(f"context:{stage}:unreadable brief; using source inventory")
    hints = {
        "purpose": ("readme", "docs/", "routes", "adr"),
        "architecture": ("routes", "api", "docker", "terraform", "schema"),
        "databases": ("schema", "migration", "query", "model", "db"),
        "failures": ("retry", "queue", "worker", "client", "timeout"),
        "security": ("auth", "permission", "policy", ".github/", "agent"),
        "adrs": ("adr", "decisions", "design", "docs/"),
        "capacity": ("worker", "pool", "limit", "deploy", "config"),
    }.get(stage, ())
    selected = sorted(snapshot["files"], key=lambda f: (f["path"] not in graph_paths, not any(h in f["path"].lower() for h in hints), f["kind"], f["path"]))
    for file in selected:
        entry = {key: file[key] for key in ("kind", "path", "text", "lines")}
        payload["files"].append(entry)
        if len(SYSTEM) + len(encoded(payload)) > maximum:
            payload["files"].pop()
            omitted.append(f"context:{stage}:{file['kind']}:{file['path']}")
    if stage == "consolidation":
        for key, value in previous.items():
            payload["prior_reviews"][key] = value
            if len(SYSTEM) + len(encoded(payload)) > maximum:
                del payload["prior_reviews"][key]
                omitted.append(f"context:consolidation:prior:{key}")
    return payload, omitted


def review(config, payload, deadline, spent, reserve):
    provider = config["provider"]
    if provider is None:
        raise RebarError("No provider configured; manual source inventory only")
    budget = config["budgets"]
    body = {"model": provider["model"], "temperature": provider.get("temperature", 0),
            "max_tokens": budget["output_tokens"], "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": encoded(payload)}]}
    raw = encoded(body).encode()
    # One UTF-8 byte per token is a conservative reservation for common BPE tokenizers.
    # Provider prices and tokenizer/billing semantics remain operator-supplied assumptions.
    reservation = (len(raw) * provider.get("input_usd_per_million", 0) + budget["output_tokens"] * provider.get("output_usd_per_million", 0)) / 1e6
    if spent + reservation > budget["cost_usd"]:
        raise RebarError("Cost budget would be exceeded by conservative request reservation")
    timeout = min(120, deadline - time.monotonic())
    if timeout <= 0:
        raise RebarError("Time budget exhausted before model request")
    headers = {"Content-Type": "application/json"}
    if provider.get("api_key_env"):
        token = os.environ.get(provider["api_key_env"])
        if not token:
            raise RebarError("Configured provider credential environment variable is missing")
        headers["Authorization"] = "Bearer " + token
    request = Request(provider["endpoint"].rstrip("/") + "/chat/completions", raw, headers)
    # Persist before dispatch: a failed or interrupted response may still be billed.
    reserve(reservation)
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=timeout) as response:
            data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise RebarError("Provider response exceeds 2 MB limit")
        envelope = json.loads(data)
        content = envelope["choices"][0]["message"]["content"]
        parsed = sanitize_data(json.loads(content))
    except HTTPError as exc:
        raise RebarError(f"Provider HTTP {exc.code}; response body omitted") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RebarError("Provider transport failed: " + type(exc).__name__) from exc
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise RebarError("Provider returned invalid JSON completion") from exc
    return parsed, {"reserved_cost_usd": reservation, "usage": envelope.get("usage", {}), "request_sha256": digest(raw), "transmitted_files": [{k: f[k] for k in ("kind", "path")} for f in payload["files"]]}
