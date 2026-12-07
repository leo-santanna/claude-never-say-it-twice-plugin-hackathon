"""J2: when a rule stops applying. Deterministic checks only (git, files, dates); no model.

Expiry   - a rule may end by itself: a branch is merged, a tag/release exists, the project version
           reaches a value, a date passes, or a file appears. Checked at SessionStart.
Staleness - instructions that name things the code no longer has: file paths, npm/pnpm/yarn scripts
           and make targets, in the project's CLAUDE.md and .claude/rules/*.md (human-written lines
           included) and in hook-only ledger rules. Each finding comes with a proposed fix.
"""
from __future__ import annotations

import difflib
import glob
import json
import os
import re
import subprocess

from . import util

# ---------------------------------------------------------------- expiry

_UNTIL_ALIASES = {"branch": "branch_merged", "merged": "branch_merged", "branch_merged": "branch_merged",
                  "tag": "tag", "release": "tag", "version": "version", "date": "date",
                  "file": "file_exists", "file_exists": "file_exists", "manual": "manual"}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_until(text: str) -> dict:
    """'branch:redesign' | 'tag:v2.*' | 'version:2.0.0' | 'date:2026-12-31' | '2026-12-31' | 'file:path'."""
    text = (text or "").strip()
    if not text:
        return {}
    if _DATE.match(text):
        return {"type": "date", "value": text}
    kind, sep, value = text.partition(":")
    kind = _UNTIL_ALIASES.get(kind.strip().lower())
    if not sep or not kind or (kind != "manual" and not value.strip()):
        raise ValueError("--until must look like branch:<name>, tag:<pattern>, version:<x.y.z>, "
                         "date:<YYYY-MM-DD> or file:<path>")
    value = value.strip()
    if kind == "date" and not _DATE.match(value):
        raise ValueError("date must be YYYY-MM-DD")
    return {"type": kind, "value": value}


_INFER = [
    (re.compile(r"(?i)\buntil\s+(?:the\s+)?(?:branch\s+)?[`'\"]?([\w./-]+?)[`'\"]?\s+(?:branch\s+)?"
                r"(?:is\s+|gets\s+|has\s+been\s+)?(?:merged|merges|lands|is\s+in\s+main)\b"), "branch_merged"),
    (re.compile(r"(?i)\buntil\s+(\d{4}-\d{2}-\d{2})\b"), "date"),
    (re.compile(r"(?i)\buntil\s+(?:we\s+(?:ship|release)\s+|the\s+)?(?:release\s+|version\s+)?v?(\d+(?:\.\d+){0,2})"
                r"(?:\s+(?:is\s+)?(?:released|ships|is\s+out))?\b"), "version"),
]


def infer_until(text: str) -> dict:
    """Best-effort end condition from wording like 'until the redesign branch is merged', 'until v3',
    'until 2027-01-31'. Used when the caller gave none; announced in the add output."""
    for pattern, kind in _INFER:
        m = pattern.search(text or "")
        if m and m.group(1).lower() not in ("the", "it", "this", "that", "we"):
            return {"type": kind, "value": m.group(1), "inferred": True}
    return {}


def _git(root: str, *args) -> tuple:
    try:
        p = subprocess.run(["git", "-C", root] + list(args), capture_output=True, text=True, timeout=5)
        return p.returncode, p.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def _sha(root: str, ref: str) -> str:
    rc, out = _git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    return out if rc == 0 else ""


def merge_target(root: str) -> str:
    for name in ("main", "master", "trunk", "develop"):
        if _sha(root, "refs/heads/" + name):
            return "refs/heads/" + name
    return "HEAD"


def _is_ancestor(root: str, a: str, b: str) -> bool:
    return bool(a and b) and _git(root, "merge-base", "--is-ancestor", a, b)[0] == 0


def baseline(root: str, expires: dict) -> dict:
    """Facts recorded when the rule is created, so 'merged' can be told apart from 'never diverged'."""
    if not expires or expires.get("type") != "branch_merged":
        return expires
    tip = _sha(root, "refs/heads/" + expires["value"]) or _sha(root, expires["value"])
    target = merge_target(root)
    out = dict(expires)
    out["tip"] = tip
    out["already_merged"] = bool(tip) and _is_ancestor(root, tip, target)
    return out


def _version_tuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4])


def project_version(root: str) -> str:
    pkg = os.path.join(root, "package.json")
    if os.path.exists(pkg):
        try:
            with open(pkg, encoding="utf-8") as fh:
                v = json.load(fh).get("version")
            if v:
                return str(v)
        except (OSError, ValueError):
            pass
    for name, pat in (("pyproject.toml", r'(?m)^version\s*=\s*["\']([^"\']+)'),
                      ("setup.cfg", r"(?m)^version\s*=\s*(\S+)"), ("VERSION", r"(\S+)")):
        text = util.read_text(os.path.join(root, name))
        m = re.search(pat, text) if text else None
        if m:
            return m.group(1)
    return ""


def expiry_reason(root: str, expires: dict) -> str:
    """Why the rule has ended, or '' if it still applies."""
    if not expires:
        return ""
    kind, value = expires.get("type"), expires.get("value", "")
    if kind == "date":
        return "the date {} has passed".format(value) if util.today() >= value else ""
    if kind == "file_exists":
        return "{} now exists".format(value) if os.path.exists(os.path.join(root, value)) else ""
    if kind == "tag":
        rc, out = _git(root, "tag", "-l", value)
        return "tag {} exists".format(out.splitlines()[0]) if rc == 0 and out else ""
    if kind == "version":
        cur = project_version(root)
        if cur and _version_tuple(cur) >= _version_tuple(value):
            return "the project version is now {} (>= {})".format(cur, value)
        return ""
    if kind == "branch_merged":
        target = merge_target(root)
        tip_now = _sha(root, "refs/heads/" + value)
        tip = tip_now or expires.get("tip", "")
        if not tip or not _is_ancestor(root, tip, target):
            return ""
        if expires.get("already_merged") and tip == expires.get("tip"):
            return ""  # it had not diverged yet when the rule was made: wait for new work to be merged
        return "branch {} was merged into {}".format(value, target.replace("refs/heads/", ""))
    return ""


def expire_due(root: str, data: dict) -> list:
    """Mark active rules whose end condition is met as expired. Returns [(rule, reason)]."""
    ended = []
    for r in data.get("rules", []):
        if r.get("status") != "active" or not r.get("expires"):
            continue
        reason = expiry_reason(root, r["expires"])
        if reason:
            r["status"] = "expired"
            r["status_reason"] = "ended on {}: {}".format(util.today(), reason)
            r["updated"] = util.now_iso()
            ended.append((r, reason))
    return ended


# ---------------------------------------------------------------- staleness

_CODE = re.compile(r"`([^`\n]+)`")
_PATH = re.compile(r"(?<![\w/.:@-])((?:\.{1,2}/)?(?:[\w@.-]+/)+[\w.-]+|[\w-]+\.(?:sh|py|js|ts|mjs|cjs|json|ya?ml|toml|md|rb|go))(?![\w/])")
_PKG_CMD = re.compile(r"\b(npm|pnpm|yarn|bun)\s+(run\s+)?([\w:.-]+)")
_MAKE_CMD = re.compile(r"\bmake\s+([\w.-]+)")
_PKG_BUILTINS = {"install", "i", "ci", "add", "remove", "rm", "uninstall", "update", "up", "upgrade", "exec", "dlx",
                 "x", "init", "create", "publish", "link", "unlink", "list", "ls", "outdated", "audit", "why", "info",
                 "view", "pack", "version", "config", "set", "get", "login", "logout", "whoami", "cache", "prune",
                 "dedupe", "store", "env", "help", "-v", "--version", "global", "workspace", "workspaces", "import",
                 "fetch", "rebuild", "patch", "start", "test", "t", "run", "npx"}
# A line that is itself conditional/optional is not stale because the thing is absent.
_CONDITIONAL = re.compile(
    r"(?i)\b(?:optional(?:ly)?|if\s+(?:you\s+have|any|needed|present|available|installed|enabled|configured|exists?)|"
    r"(?:when|where|whenever)\s+(?:present|available|installed|enabled|configured|it\s+exists)|"
    r"(?:if|when|unless)\b[^;\n]{0,60}?\b(?:is|are|isn'?t|aren'?t|gets?|was)?\s*(?:installed|available|present|"
    r"exists?|configured|enabled|set\s+up|on\s+(?:your\s+)?PATH|missing|absent)\b)")
# Installed/generated trees: a missing file there is a missing tool or build output, not a stale instruction.
_GENERATED = {"node_modules", ".venv", "venv", "env", ".env", "vendor", "target", "dist", "build", "out", ".tox",
              "__pycache__", "site-packages", ".cache", "coverage", ".next", ".nuxt", "bin", ".bin", ".local",
              ".cargo", ".npm", ".yarn", ".pnpm-store"}
_DOMAIN = re.compile(r"(?i)^[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|io|dev|app|co|ai|gov|edu|sh|me|xyz|cloud)$")


def conditional(line: str) -> bool:
    return bool(_CONDITIONAL.search(line or ""))


def _is_anchor(tok: str, root: str, in_code: bool) -> bool:
    """A path token that names a project file/folder (not prose like 'and/or', a git ref, a URL, a domain path, or
    something inside an installed/generated tree)."""
    parts = [p for p in tok.split("/") if p not in ("", ".", "..")]
    if not parts:
        return False
    if parts[0] in _GENERATED or _DOMAIN.match(parts[0]):
        return False
    has_ext = bool(os.path.splitext(parts[-1])[1]) and not parts[-1].startswith(".")
    if len(parts) == 1:
        return has_ext
    if os.path.exists(os.path.join(root, parts[0])):
        return True  # the folder exists: the named file inside it should too
    return has_ext and (in_code or tok.startswith(("./", "../")) or "/" in tok)


_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", ".claude"}
_MAX_FILES = 5000


def _project_files(root: str) -> list:
    out = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
        for f in files:
            out.append(os.path.relpath(os.path.join(base, f), root))
            if len(out) >= _MAX_FILES:
                return out
    return out


def _scripts(root: str):
    try:
        with open(os.path.join(root, "package.json"), encoding="utf-8") as fh:
            return dict(json.load(fh).get("scripts") or {})
    except (OSError, ValueError):
        return None


def _make_targets(root: str):
    text = util.read_text(os.path.join(root, "Makefile")) or util.read_text(os.path.join(root, "makefile"))
    if not text:
        return None
    return sorted(set(re.findall(r"(?m)^([A-Za-z0-9_.-]+)\s*:(?!=)", text)))


def _unique_rename(name: str, options: list) -> str:
    """A replacement only when it is unambiguous (fixes get auto-accepted): exactly one option that keeps the
    name's stem (lint:legacy -> lint, test-unit -> test:unit) or exactly one very close spelling."""
    def stem(x):
        return re.split(r"[:._-]", x.lower())
    keep = [o for o in options if stem(o)[0] == stem(name)[0] or o.lower().replace("-", ":") == name.lower().replace("-", ":")]
    if len(keep) == 1:
        return keep[0]
    close = [o for o in options if difflib.SequenceMatcher(None, name.lower(), o.lower()).ratio() >= 0.8]
    return close[0] if len(close) == 1 else ""


def _path_fix(token: str, files: list) -> str:
    """Only a moved file: exactly one file in the project with the same name."""
    base = os.path.basename(token)
    same = [f for f in files if os.path.basename(f) == base]
    return same[0] if len(same) == 1 else ""


def _candidates(line: str) -> list:
    spans = _CODE.findall(line)
    return [(x, True) for x in spans] if spans else [(line, False)]


def _task_targets(root: str):
    """Taskfile.yml task names, or None without a Taskfile (top-level keys under `tasks:`)."""
    for name in ("Taskfile.yml", "Taskfile.yaml", "taskfile.yml"):
        text = util.read_text(os.path.join(root, name))
        if text:
            m = re.search(r"(?ms)^tasks:\s*\n(.*?)(?=^\S|\Z)", text)
            if not m:
                return []
            ind = re.findall(r"(?m)^(\s+)[\w:.-]+\s*:", m.group(1))
            lead = min((len(i) for i in ind), default=2)
            return sorted(set(re.findall(r"(?m)^\s{%d}([\w:.-]+)\s*:" % lead, m.group(1))))
    return None


def _just_recipes(root: str):
    for name in ("justfile", "Justfile", ".justfile"):
        text = util.read_text(os.path.join(root, name))
        if text:
            return sorted(set(re.findall(r"(?m)^@?([A-Za-z0-9_-]+)(?:\s+[^:=\n]*)?:(?!=)", text)))
    return None


_TASK_CMD = re.compile(r"(?:^|[\s;&|(])(task|just)\s+([A-Za-z0-9_:.-]+)")


_GLOB_CHARS = "*?[]{}"


def _in_glob(chunk: str, start: int, end: int) -> bool:
    """The path token touches a glob wildcard on either side, so it is a pattern, not a path."""
    return (end < len(chunk) and chunk[end] in _GLOB_CHARS) or (start > 0 and chunk[start - 1] in _GLOB_CHARS)


def _without_managed_block(text: str) -> str:
    """Blank out the plugin's own CLAUDE.md block (keeping line numbers): its lines are written by the plugin,
    never by the person, so they are never raised as stale."""
    from .render import BEGIN, END
    out, inside = [], False
    for line in text.splitlines():
        if line.strip() == BEGIN:
            inside = True
        out.append("" if inside else line)
        if line.strip() == END:
            inside = False
    return "\n".join(out)


def scan_text(root: str, text: str, label: str, ctx: dict) -> list:
    findings = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith(("<!--", "---", "paths:")) or conditional(line):
            continue
        for chunk, in_code in _candidates(line):
            for tool, run, script in _PKG_CMD.findall(chunk):
                scripts = ctx["scripts"]
                if scripts is None or script in scripts or (not run and script in _PKG_BUILTINS):
                    continue
                fix = _unique_rename(script, list(scripts))
                if not run and tool != "npm" and not fix:
                    continue  # `pnpm eslint` may run an installed binary: a tool, not a project script
                if not in_code and not run and tool == "npm":
                    continue  # prose like "npm packages"
                findings.append({"where": "{}:{}".format(label, n), "token": "{} {}{}".format(tool, run, script),
                                 "problem": "package.json has no script '{}' (scripts: {})".format(
                                     script, ", ".join(sorted(scripts)) or "none"),
                                 "fix": "{} run {}".format(tool, fix) if fix else "", "line": line.strip()})
            for target in _MAKE_CMD.findall(chunk):
                targets = ctx["make"]
                if targets is not None and target not in targets:
                    fix = _unique_rename(target, targets)
                    findings.append({"where": "{}:{}".format(label, n), "token": "make " + target,
                                     "problem": "the Makefile has no target '{}'".format(target),
                                     "fix": "make " + fix if fix else "", "line": line.strip()})
            for kind, name in _TASK_CMD.findall(chunk):
                targets = ctx.get("task") if kind == "task" else ctx.get("just")
                if targets is not None and name not in targets and (in_code or kind == "just"):
                    fix = _unique_rename(name, targets)
                    findings.append({"where": "{}:{}".format(label, n), "token": "{} {}".format(kind, name),
                                     "problem": "the {} has no {} '{}'".format(
                                         "Taskfile" if kind == "task" else "justfile",
                                         "task" if kind == "task" else "recipe", name),
                                     "fix": "{} {}".format(kind, fix) if fix else "", "line": line.strip()})
            for m in _PATH.finditer(chunk):
                tok = m.group(1).rstrip(".,:;)")
                if _in_glob(chunk, m.start(1), m.end(1)):
                    continue  # part of a glob pattern (`.claude/rules/nsit-*.md`, `src/**/x.ts`): not a file name
                if ("*" in tok or "://" in tok or tok.startswith(("/", "~", "@", "$")) or "{" in tok or "<" in tok
                        or not _is_anchor(tok, root, in_code)):
                    continue
                if os.path.exists(os.path.join(root, tok)):
                    continue
                if tok.count("/") == 0 and any(os.path.basename(f) == tok for f in ctx["files"]):
                    continue  # bare file name that exists somewhere: not stale
                fix = _path_fix(tok, ctx["files"])
                findings.append({"where": "{}:{}".format(label, n), "token": tok,
                                 "problem": "{} does not exist".format(tok),
                                 "fix": fix, "line": line.strip()})
    return findings


def scan_staleness(root: str, data: dict | None = None) -> list:
    """Stale references in instruction files (human lines too) and in hook-only ledger rules."""
    ctx = {"scripts": _scripts(root), "make": _make_targets(root), "files": _project_files(root),
           "task": _task_targets(root), "just": _just_recipes(root)}
    findings = []
    sources = [("CLAUDE.md", os.path.join(root, "CLAUDE.md")), ("CLAUDE.local.md", os.path.join(root, "CLAUDE.local.md"))]
    sources += [(os.path.relpath(p, root), p) for p in sorted(glob.glob(os.path.join(root, ".claude", "rules", "*.md")))
                if not os.path.basename(p).startswith("nsit-")]  # plugin-written folder rules
    for label, path in sources:
        text = util.read_text(path)
        if text and label in ("CLAUDE.md", "CLAUDE.local.md"):
            text = _without_managed_block(text)
        if text:
            findings += scan_text(root, text, label, ctx)
    for r in (data or {}).get("rules", []):
        sc = r.get("scope") or {}
        if r.get("status") == "active" and (sc.get("tasks") or sc.get("commands")):
            findings += scan_text(root, r["statement"], "ledger " + r["id"], ctx)
    seen, unique = set(), []
    for f in findings:
        key = (f["where"], f["token"])
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique
