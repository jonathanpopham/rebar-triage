"""Operator-owned configuration, never loaded implicitly from a target."""

import copy
import ipaddress
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from .core import RebarError, digest, sanitize

STAGES = ("purpose", "architecture", "databases", "failures", "security", "adrs", "capacity", "consolidation")
DEFAULTS = {
    "repositories": [], "exclude": [], "requirements": {}, "stages": list(STAGES),
    "provider": None,
    "budgets": {"context_chars": 60000, "output_tokens": 6000, "seconds": 600, "cost_usd": 0,
                "max_files": 2000, "max_file_bytes": 250000, "max_total_bytes": 10000000},
    "trailtracker": {"command": "trailtracker"},
    "render": {"enabled": True, "command": "mmdc", "puppeteer_config": None},
    "output": None,
}


def load_config(filename):
    supplied = {}
    if filename:
        try:
            supplied = yaml.safe_load(Path(filename).read_text()) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise RebarError("Cannot read configuration: " + type(exc).__name__) from exc
    if not isinstance(supplied, dict) or set(supplied) - set(DEFAULTS):
        raise RebarError("Configuration must be a mapping with documented keys")
    config = copy.deepcopy(DEFAULTS)
    for key, value in supplied.items():
        if key in ("budgets", "trailtracker", "render"):
            if not isinstance(value, dict) or set(value) - set(DEFAULTS[key]):
                raise RebarError(f"Invalid {key} configuration")
            config[key].update(value)
        else:
            config[key] = value
    for key in ("repositories", "exclude", "stages"):
        if not isinstance(config[key], list) or not all(isinstance(x, str) for x in config[key]):
            raise RebarError(f"{key} must be a list of strings")
    if len(config["repositories"]) > 1:
        raise RebarError("MVP supports exactly one repository")
    if not config["stages"] or len(set(config["stages"])) != len(config["stages"]) or set(config["stages"]) - set(STAGES):
        raise RebarError("Select unique documented review stages")
    if not isinstance(config["requirements"], dict):
        raise RebarError("requirements must be a mapping")
    for key, value in config["budgets"].items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1e9:
            raise RebarError(f"Invalid budget: {key}")
        if key not in ("seconds", "cost_usd") and (not isinstance(value, int) or value < 1):
            raise RebarError(f"{key} must be a positive integer")
    if not isinstance(config["render"]["enabled"], bool):
        raise RebarError("render.enabled must be boolean")
    for value in (config["output"], config["render"]["puppeteer_config"]):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise RebarError("output and puppeteer_config must be nonempty paths or null")
    for section in ("trailtracker", "render"):
        if not isinstance(config[section]["command"], str) or not config[section]["command"]:
            raise RebarError(f"{section}.command must be an executable name/path, not a shell command")
    p = config["provider"]
    if p is not None:
        allowed = {"adapter", "endpoint", "model", "external", "api_key_env", "temperature", "input_usd_per_million", "output_usd_per_million"}
        if not isinstance(p, dict) or set(p) - allowed or p.get("adapter") != "openai-compatible":
            raise RebarError("provider.adapter must be openai-compatible with documented options")
        if not isinstance(p.get("model"), str) or not p["model"].strip():
            raise RebarError("An explicit model is required")
        if "external" in p and not isinstance(p["external"], bool):
            raise RebarError("provider.external must be boolean")
        if not isinstance(p.get("endpoint"), str):
            raise RebarError("An explicit provider endpoint is required")
        try:
            url = urlsplit(p["endpoint"])
            local = url.hostname == "localhost" or ipaddress.ip_address(url.hostname).is_loopback
        except ValueError:
            local = False
        except (KeyError, TypeError):
            raise RebarError("An explicit provider endpoint is required") from None
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise RebarError("Provider URL must be HTTP(S), without credentials, query, or fragment")
        if not local and (p.get("external") is not True or url.scheme != "https"):
            raise RebarError("Remote provider requires external: true and HTTPS")
        for name in ("temperature", "input_usd_per_million", "output_usd_per_million"):
            value = p.get(name, 0)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1e6:
                raise RebarError(f"Invalid provider parameter {name}")
        if not local and not all(name in p for name in ("input_usd_per_million", "output_usd_per_million")):
            raise RebarError("External provider requires explicit input/output token prices for budget enforcement")
        if p.get("api_key_env") is not None and not isinstance(p["api_key_env"], str):
            raise RebarError("api_key_env must name an environment variable")
    # Hash actual configuration; expose only sanitized values in artifacts.
    try:
        identity = digest(config)
    except (TypeError, ValueError) as exc:
        raise RebarError("Configuration must contain finite JSON-compatible values") from exc
    return config, identity


def validate_paths(repository, output, evidence, config_file, config):
    repo = Path(repository).absolute().resolve()
    out = Path(output).absolute()
    if not repo.is_dir():
        raise RebarError("Target repository directory does not exist")
    if out.is_symlink():
        raise RebarError("Output directory cannot be a symlink")
    out = out.resolve()
    roots = [repo]
    if evidence:
        source = Path(evidence).resolve()
        if not source.is_dir():
            raise RebarError("Runtime evidence directory does not exist")
        roots.append(source)
    for root in roots:
        if out.is_relative_to(root) or root.is_relative_to(out):
            raise RebarError("Output must be separate from target and evidence directories")
    if config_file and Path(config_file).resolve().is_relative_to(out):
        raise RebarError("Configuration cannot be inside output directory")
    for section in ("trailtracker", "render"):
        command = Path(config[section]["command"])
        if command.exists() and command.resolve().is_relative_to(repo):
            raise RebarError("Configured tool cannot be executable target code")
    if out.exists() and not out.is_dir():
        raise RebarError("Output must be a directory")
    return repo, out
