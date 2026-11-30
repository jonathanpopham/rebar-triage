"""Command-line entry point."""

import argparse


def main():
    parser = argparse.ArgumentParser(prog="rebar")
    commands = parser.add_subparsers(dest="command", required=True)
    assess = commands.add_parser("assess")
    assess.add_argument("repository", nargs="?")
    assess.add_argument("--config")
    assess.add_argument("--evidence")
    assess.add_argument("--out", required=True)
    assess.add_argument("--resume", action="store_true")
    parser.parse_args()
    print("Assessment is not implemented yet.")
    return 2
