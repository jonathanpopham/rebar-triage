"""Command-line entry point."""

import argparse
from pathlib import Path
import sys

from . import __version__
from .config import load_config, validate_paths
from .core import RebarError
from .runner import assess as run_assessment


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(3, f"rebar: {message}\n")


def main():
    parser = Parser(prog="rebar")
    parser.add_argument("--version", action="version", version="rebar " + __version__)
    commands = parser.add_subparsers(dest="command", required=True)
    assess = commands.add_parser("assess")
    assess.add_argument("repository", nargs="?")
    assess.add_argument("--config")
    assess.add_argument("--evidence")
    assess.add_argument("--out")
    assess.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    try:
        config, config_hash = load_config(args.config)
        repository = args.repository or next(iter(config["repositories"]), None)
        output = args.out or config["output"]
        if not repository or not output:
            raise RebarError("Provide one repository and an output directory via arguments or configuration")
        if args.repository and config["repositories"] and Path(args.repository).resolve() != Path(config["repositories"][0]).resolve():
            raise RebarError("Positional repository conflicts with configured repository")
        repo, out = validate_paths(repository, output, args.evidence, args.config, config)
        code = run_assessment(repo, out, args.evidence, config, config_hash, args.resume)
        print(f"Assessment {'complete' if code == 0 else 'interrupted' if code == 130 else 'incomplete'}: {out / 'report.md'}")
        return code
    except (RebarError, OSError) as exc:
        print(f"rebar: {exc}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("rebar: interrupted before report completion; use --resume", file=sys.stderr)
        return 130
