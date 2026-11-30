"""Capture bounded regular files without importing or executing target code."""

import fnmatch
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess

from .core import RebarError, digest, sanitize, write

EXCLUDED = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", "target", "dist", "build", ".beads", ".interlinked", ".ssh", ".aws", ".terraform"}
SENSITIVE = (".env*", "*.pem", "*.key", "*credentials*", "*secret*", "*.p12", "*.pfx", "*.db", "*.sqlite*", "*.log", "*.csv", "*.parquet", ".npmrc", ".netrc")


def git_info(root):
    executable = shutil.which("git")
    if executable and Path(executable).resolve().is_relative_to(root):
        raise RebarError("Git executable resolves to target code")
    def run(*args):
        if not executable:
            return None
        try:
            result = subprocess.run([executable, "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "-C", str(root), *args], capture_output=True, text=True, timeout=10, env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1"})
            return result.stdout.rstrip("\n") if result.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            return None
    # `git status` can execute target-defined clean filters when hashing dirty files.
    # Read index/tree metadata only; compare raw bytes ourselves, without any filters.
    index = []
    for entry in (run("ls-files", "--stage", "-z") or "").split("\0"):
        if entry:
            metadata, path = entry.split("\t", 1)
            mode, object_id, stage = metadata.split()
            index.append({"path": path, "mode": mode, "object": object_id, "stage": stage})
    tree = {}
    for entry in (run("ls-tree", "-r", "-z", "HEAD") or "").split("\0"):
        if entry:
            metadata, path = entry.split("\t", 1)
            tree[path] = metadata.split()[-1]
    return {"revision": run("rev-parse", "--verify", "HEAD"), "index": index, "head_tree": tree,
            "object_format": run("rev-parse", "--show-object-format") or "sha1",
            "deployment_match": "unknown; requires deployment/version evidence"}


def collect(root, kind, config):
    files, omissions = [], []
    total = 0
    limits = config["budgets"]
    for directory, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED and not (Path(directory) / d).is_symlink() and not any(fnmatch.fnmatch((Path(directory) / d).relative_to(root).as_posix(), pattern.rstrip("/")) for pattern in config["exclude"]))
        for name in sorted(names):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            if any(fnmatch.fnmatch(relative, pattern) or fnmatch.fnmatch(name, pattern) for pattern in [*SENSITIVE, *config["exclude"]]):
                omissions.append(f"{kind}:{relative}: excluded")
                continue
            try:
                metadata = path.lstat()
                if not stat.S_ISREG(metadata.st_mode):
                    omissions.append(f"{kind}:{relative}: non-regular file")
                    continue
                if metadata.st_size > limits["max_file_bytes"] or len(files) >= limits["max_files"] or total + metadata.st_size > limits["max_total_bytes"]:
                    omissions.append(f"{kind}:{relative}: collection budget")
                    continue
                # O_NOFOLLOW closes the symlink substitution window on supported OSes.
                fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
                with os.fdopen(fd, "rb") as stream:
                    opened = os.fstat(stream.fileno())
                    if not stat.S_ISREG(opened.st_mode):
                        raise RebarError("Source changed to a non-regular file during collection")
                    raw = stream.read(limits["max_file_bytes"] + 1)
                    if len(raw) > limits["max_file_bytes"]:
                        omissions.append(f"{kind}:{relative}: collection budget")
                        continue
                final = path.lstat()
                if (metadata.st_ino, metadata.st_size, metadata.st_mtime_ns) != (final.st_ino, final.st_size, final.st_mtime_ns):
                    raise RebarError("Source changed while collecting; retry with a stable checkout")
                original = raw.decode("utf-8")
                if "\x00" in original:
                    raise UnicodeError()
                text = sanitize(original)
                blob = f"blob {len(raw)}\0".encode() + raw
                files.append({"kind": kind, "path": relative, "sha256": digest(raw), "git_sha1": hashlib.sha1(blob).hexdigest(), "git_sha256": hashlib.sha256(blob).hexdigest(), "text": text, "lines": len(text.splitlines()), "redacted": original != text})
                total += len(raw)
            except (OSError, UnicodeError):
                omissions.append(f"{kind}:{relative}: unreadable, binary, or unsafe")
    return files, omissions


def snapshot(repo, evidence, config, out):
    before = git_info(repo)
    files, omissions = collect(repo, "source", config)
    if evidence:
        runtime, skipped = collect(Path(evidence).resolve(), "runtime", config)
        files.extend(runtime)
        omissions.extend(skipped)
    # Re-read included files to reject observed mutations across the collection pass.
    verified, verified_omissions = collect(repo, "source", config)
    if evidence:
        runtime, skipped = collect(Path(evidence).resolve(), "runtime", config)
        verified.extend(runtime)
        verified_omissions.extend(skipped)
    if [(f["kind"], f["path"], f["sha256"]) for f in files] != [(f["kind"], f["path"], f["sha256"]) for f in verified] or omissions != verified_omissions:
        raise RebarError("Source/evidence changed during collection; retry with stable inputs")
    after = git_info(repo)
    if before != after:
        raise RebarError("Working tree changed during collection; retry with a stable checkout")
    by_path = {f["path"]: f for f in files if f["kind"] == "source"}
    indexed = {entry["path"]: entry for entry in after["index"]}
    after["working_tree"] = {
        "staged": sorted(p for p in set(indexed) | set(after["head_tree"]) if indexed.get(p, {}).get("object") != after["head_tree"].get(p)),
        "modified_reviewed": sorted(p for p in set(indexed) & set(by_path) if by_path[p]["git_" + after["object_format"]] != indexed[p]["object"]),
        "untracked_reviewed": sorted(set(by_path) - set(indexed)),
        "deleted": sorted(p for p in indexed if not (repo / p).exists()),
        "not_reviewed": sorted(p for p in indexed if p not in by_path and (repo / p).exists()),
        "comparison": "Raw content against Git index; no clean filters, text conversion or target hooks. Excluded file content is not assessed.",
    }
    identity = digest({"git": after, "files": [{k: f[k] for k in ("kind", "path", "sha256")} for f in files], "omissions": omissions})
    # Each content identity gets a distinct immutable tree. No stale removed files.
    base = f"_snapshots/{identity}"
    for file in files:
        write(out, f"{base}/{file['kind']}/{file['path']}", file["text"])
    result = {"identity": identity, "git": after, "files": files, "omissions": omissions, "directory": base}
    write(out, "evidence.json", result)
    return result
