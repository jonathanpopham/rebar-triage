"""Small shared primitives: canonical identity and confined atomic artifacts."""

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile


class RebarError(Exception):
    pass


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else encoded(value).encode()).hexdigest()


def sanitize(text):
    # Preserve line counts so references remain valid against original source.
    patterns = [
        r"(?is)-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",
        r"(?i)(?:api[_-]?key|access[_-]?token|password|passwd|secret|authorization)\s*[\"']?\s*[:=]\s*[^\n,;]+",
        r"(?i)\b(?:Bearer|Basic)\s+[A-Za-z0-9+/=_\-.]+",
        r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16})\b",
        r"(?i)(?:https?|postgres(?:ql)?|mysql|redis)://[^\s/@:]+:[^\s/@]+@",
        r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
    ]
    for pattern in patterns:
        text = re.sub(pattern, lambda m: "[REDACTED]" + "\n" * m[0].count("\n"), text, flags=re.I)
    return text


def sanitize_data(value):
    if isinstance(value, str):
        return sanitize(value)
    if isinstance(value, list):
        return [sanitize_data(item) for item in value]
    if isinstance(value, dict):
        return {key: sanitize_data(item) for key, item in value.items()}
    return value


def safe_path(root, name):
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise RebarError("Artifact path must stay inside output directory")
    path = root / relative
    for item in [path, *path.parents]:
        if item.is_symlink():
            raise RebarError("Symlink in artifact path")
        if item == root:
            break
    if not path.resolve().is_relative_to(root.resolve()):
        raise RebarError("Artifact escapes output directory")
    return path


def write(root, name, value):
    path = safe_path(root, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = value if isinstance(value, str) else json.dumps(value, indent=2, sort_keys=True) + "\n"
    fd, temporary = tempfile.mkstemp(prefix=".rebar-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))
