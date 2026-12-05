"""Secret redactor. Every write path of the plugin goes through `redact` / `redact_obj`.

Two layers:
1. Known secret shapes (API keys, tokens, private keys, credentials in URLs, key=value assignments).
2. Literal values found in the project's `.env*` files (except .example/.sample/.template), so a
   secret is caught even when it has no recognizable shape.
"""
from __future__ import annotations

import glob
import math
import os
import re

MASK = "[REDACTED:{}]"

# (kind, compiled pattern, group to mask: 0 = whole match)
_PATTERNS = [
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"), 0),
    ("anthropic-key", re.compile(r"sk-ant-[A-Za-z0-9_-]{16,}"), 0),
    ("openai-key", re.compile(r"sk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}"), 0),
    ("stripe-key", re.compile(r"\b[rsp]k_(?:live|test)_[A-Za-z0-9]{16,}"), 0),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"), 0),
    ("gitlab-token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}"), 0),
    ("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{30,}"), 0),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), 0),
    ("google-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}"), 0),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), 0),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), 0),
    ("url-credentials", re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"), 0),
    ("bearer", re.compile(r"(?<=[Bb]earer )[A-Za-z0-9._~+/=-]{16,}"), 0),
    ("assignment", re.compile(
        r"(?i)\b[A-Z0-9_]*(?:api[_-]?key|secret|token|passw(?:or)?d|pwd|private[_-]?key|access[_-]?key|"
        r"client[_-]?secret)[A-Z0-9_]*\s*[:=]\s*[\"']?([^\s\"',;]{6,})"), 1),
]

_SECRET_KEY_NAME = re.compile(r"(?i)(key|secret|token|pass|pwd|private|credential|auth|dsn|salt|cert|sig)")
_BENIGN = {"true", "false", "null", "none", "yes", "no", "development", "production", "staging", "test",
           "localhost", "debug", "info", "warn", "error"}
_ENV_EXCLUDE = re.compile(r"\.(example|sample|template|dist)$", re.I)

_env_cache: dict = {}


def _entropy(s: str) -> float:
    if not s:
        return 0.0
    counts: dict = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    n = float(len(s))
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def _looks_secret(key: str, value: str) -> bool:
    v = value.strip()
    if len(v) < 4 or v.lower() in _BENIGN or v.isdigit():
        return False
    if _SECRET_KEY_NAME.search(key):
        return True
    has_alpha = any(c.isalpha() for c in v)
    has_digit = any(c.isdigit() for c in v)
    return len(v) >= 8 and ((has_alpha and has_digit) or _entropy(v) >= 3.0)


def parse_env_text(text: str) -> list:
    """Return (key, value) pairs from dotenv-style text."""
    pairs = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        pairs.append((key.strip(), value))
    return pairs


def env_files(root: str) -> list:
    found = []
    for pattern in (".env", ".env.*", "*/.env", "*/.env.*"):
        for path in glob.glob(os.path.join(root, pattern)):
            if os.path.isfile(path) and not _ENV_EXCLUDE.search(path):
                found.append(path)
    return sorted(set(found))


def env_secret_values(root: str | None) -> list:
    """Secret-looking literal values from the project's .env files (longest first)."""
    if not root:
        return []
    files = env_files(root)
    stamp = tuple((p, os.path.getmtime(p)) for p in files)
    cached = _env_cache.get(root)
    if cached and cached[0] == stamp:
        return cached[1]
    values = set()
    for path in files:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for key, value in parse_env_text(fh.read()):
                    if _looks_secret(key, value):
                        values.add(value)
        except OSError:
            continue
    result = sorted(values, key=len, reverse=True)
    _env_cache[root] = (stamp, result)
    return result


def redact(text: str, root: str | None = None) -> str:
    """Return text with every known secret masked."""
    if not text or not isinstance(text, str):
        return text
    out = text
    for value in env_secret_values(root):
        if value in out:
            out = out.replace(value, MASK.format("env-value"))
    for kind, pattern, group in _PATTERNS:
        if group == 0:
            out = pattern.sub(MASK.format(kind), out)
        else:
            out = pattern.sub(lambda m, k=kind, g=group: m.group(0).replace(m.group(g), MASK.format(k)), out)
    return out


def redact_obj(obj, root: str | None = None):
    """Recursively redact every string inside dicts/lists."""
    if isinstance(obj, str):
        return redact(obj, root)
    if isinstance(obj, list):
        return [redact_obj(x, root) for x in obj]
    if isinstance(obj, dict):
        return {k: redact_obj(v, root) for k, v in obj.items()}
    return obj


def contains_secret(text: str, root: str | None = None) -> bool:
    return redact(text, root) != text
