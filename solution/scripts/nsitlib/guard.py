"""J6 defense in depth: did a shell command change a protected file anyway?

Shell parsing in PreToolUse will always leak (bash -c, python scripts, xargs, make targets...). So before each
Bash command, the protected files (protect-path rules and path specs) are fingerprinted (mtime, size, sha1), and
after it they are compared. A change counts as a violation of that rule, exactly like a caught attempt: the first
one in a user turn gets a "restore it" reminder, and the next violation is denied before it runs.

Deterministic, no model, no network. Hashes are cached by (mtime, size) so unchanged files are not re-read.
"""
from __future__ import annotations

import hashlib
import json
import os

from . import util

SNAP_FILE = "snap.json"
MAX_FILES = 3000          # per protected target: beyond this, the guard skips the target (keeps hooks fast)
MAX_HASH_BYTES = 2 << 20  # files above 2 MiB are compared by mtime and size only
MAX_PENDING = 8
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".claude"}


def _static_prefix(glob: str) -> str:
    """`src/generated/**/*.ts` -> `src/generated`; `**/*.gen.ts` -> ``."""
    parts = []
    for p in glob.strip("/").split("/"):
        if any(c in p for c in "*?["):
            break
        parts.append(p)
    return "/".join(parts)


def targets(rules: list) -> list:
    """(rule, base folder or file, matcher(rel)) for every rule that protects files from being changed."""
    from .enforce import _under, glob_match
    out = []
    for r in rules:
        if r.get("kind") == "protect-path" and r.get("target"):
            t = r["target"]
            out.append((r, t, lambda rel, t=t: _under(rel, t)))
        elif r.get("kind") == "spec" and r.get("tool") == "Edit" and r.get("path") and not r.get("token"):
            g = r["path"]
            out.append((r, _static_prefix(g), lambda rel, g=g: glob_match(rel, g)))
    return out


def _sid(rule: dict) -> str:
    return "{}|{}".format(rule["key"], rule.get("target") or rule.get("path", ""))


def _walk(root: str, base: str, match) -> list:
    top = os.path.join(root, base) if base else root
    if os.path.isfile(top):
        return [base] if match(base) else []
    found = []
    for d, dirs, files in os.walk(top):
        dirs[:] = [x for x in dirs if x not in _SKIP_DIRS]
        for name in files:
            rel = os.path.relpath(os.path.join(d, name), root).replace(os.sep, "/")
            if match(rel):
                found.append(rel)
                if len(found) > MAX_FILES:
                    return []
    return found


def _fingerprint(root: str, rel: str, cache: dict) -> list:
    try:
        st = os.stat(os.path.join(root, rel))
    except OSError:
        return []
    old = cache.get(rel)
    if old and old[0] == st.st_mtime_ns and old[1] == st.st_size:
        return old
    digest = ""
    if st.st_size <= MAX_HASH_BYTES:
        try:
            with open(os.path.join(root, rel), "rb") as fh:
                digest = hashlib.sha1(fh.read()).hexdigest()
        except OSError:
            digest = ""
    return [st.st_mtime_ns, st.st_size, digest]


def snapshot(root: str, rules: list, cache: dict | None = None) -> dict:
    """{rule target id: {rel: [mtime_ns, size, sha1]}}"""
    cache = cache if cache is not None else {}
    out = {}
    for r, base, match in targets(rules):
        files = {}
        for rel in _walk(root, base, match):
            fp = _fingerprint(root, rel, cache)
            if fp:
                files[rel] = cache[rel] = fp
        out[_sid(r)] = files
    return out


def changed(before: dict, after: dict) -> list:
    """Files added, removed or whose content changed (a rewrite with the same content is not a change)."""
    out = []
    for rel in sorted(set(before) | set(after)):
        a, b = before.get(rel), after.get(rel)
        if not a or not b:
            out.append(rel)
        elif a[1] != b[1] or (a[2] and b[2] and a[2] != b[2]) or (not (a[2] and b[2]) and a[0] != b[0]):
            out.append(rel)
    return out


def _load(root: str) -> dict:
    try:
        data = json.loads(util.read_text(util.nsit_path(root, SNAP_FILE)) or "{}")
    except ValueError:
        data = {}
    data.setdefault("cache", {})
    data.setdefault("pending", {})
    return data


def _save(root: str, data: dict) -> None:
    from . import state
    state.ensure_gitignore(root)
    util.atomic_write(util.nsit_path(root, SNAP_FILE), json.dumps(data))


def before(root: str, tool_use_id: str, rules: list, caught: bool) -> None:
    """PreToolUse (Bash): remember the protected files as they are now. `caught` = the command itself was already
    flagged by the parser, so the after-check must not count it a second time."""
    prot = targets(rules)
    if not prot or not tool_use_id:
        return
    with util.locked(root):
        data = _load(root)
        snap = snapshot(root, rules, data["cache"])
        pending = data["pending"]
        pending[tool_use_id] = {"t": util.now_iso(), "caught": caught, "snap": snap}
        if len(pending) > MAX_PENDING:
            for k in sorted(pending, key=lambda k: pending[k].get("t", ""))[:-MAX_PENDING]:
                pending.pop(k, None)
        live = {rel for files in snap.values() for rel in files}
        data["cache"] = {k: v for k, v in data["cache"].items() if k in live}
        _save(root, data)


def after(root: str, tool_use_id: str, rules: list) -> list:
    """PostToolUse (Bash): [(rule, [changed files])] for protected files this command changed."""
    if not tool_use_id or not os.path.exists(util.nsit_path(root, SNAP_FILE)):
        return []
    with util.locked(root):
        data = _load(root)
        rec = data["pending"].pop(tool_use_id, None)
        if rec is None:
            return []
        now = snapshot(root, rules, data["cache"])
        _save(root, data)
    if rec.get("caught"):
        return []
    hits = []
    for r, _base, _m in targets(rules):
        if _sid(r) in rec["snap"]:
            files = changed(rec["snap"][_sid(r)], now.get(_sid(r), {}))
            if files:
                hits.append((r, files))
    return hits
