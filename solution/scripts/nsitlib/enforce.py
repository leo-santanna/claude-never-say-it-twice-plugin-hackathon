"""J6: stop a written rule being broken again. Deterministic, no model.

Prohibitions are compiled into NARROW patterns from the project's CLAUDE.md / CLAUDE.local.md lines
(human-written included) and from active ledger rules. Only a few unambiguous shapes compile:

  protect-path  "never edit legacy/", "do not modify files in vendor/", "`gen/` is generated, don't touch it"
                -> Edit/Write/MultiEdit/NotebookEdit on a file under that existing path, or a Bash command that
                   writes there (sed -i, >, tee, mv, cp, rm, perl -pi)
  ban-tool      "use pnpm, not npm", "never use yarn"  (known package/CLI tools only)
                -> a Bash command segment that starts with the banned tool
  ban-command   "never run `make deploy`" (backticked commands only)
  no-force-push "never force-push"

Violations are counted across sessions (state.json). First violation: allowed, with a reminder that the next
one is blocked. Every later one: denied, quoting the rule, its why, and how to proceed (ask the user to lift it).
A false block costs more than a missed one, so anything not clearly matching is left alone.
"""
from __future__ import annotations

import hashlib
import os
import re

from . import util

KNOWN_TOOLS = {"npm", "npx", "yarn", "pnpm", "bun", "pip", "pip3", "pipenv", "poetry", "conda", "easy_install",
               "python2", "docker-compose", "brew", "apt-get", "gradle", "mvn", "sudo"}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}

_NEG = r"(?:never|don'?t|do\s+not|must\s+not|should\s+not|no\s+one\s+(?:may|should))"
# The protected path must END the clause (a qualifier like "without a ticket" or "the src/ layout" makes the rule
# conditional or about something else, so it does not compile), and must look like a folder or file.
_END = r"(?:\s+(?:folder|directory|dir|tree))?`?\s*(?=$|[.,;:!)]|\s+[-\u2013\u2014]|\s+(?:because|since|as|it|they|these|those)\b)"
_PROTECT = [
    re.compile(r"(?i)\b" + _NEG + r"\s+(?:ever\s+)?(?:edit|modify|change|touch|write\s+(?:to|in)|update|hand-edit)\s+"
               r"(?:any(?:thing)?\s+)?(?:of\s+)?(?:the\s+)?(?:files?\s+|code\s+)?(?:in|under|inside|within)?\s*"
               r"`?(?P<path>[\w.@-]+(?:/[\w.@-]+)*/?)" + _END),
    re.compile(r"(?i)`?(?P<path>[\w.@-]+(?:/[\w.@-]+)*/)`?\s+(?:is|are)\s+(?:read-only|generated|off-limits|vendored)\b"),
]
_BAN_TOOL = [
    re.compile(r"(?i)\buse\s+`?(?P<good>[\w.-]+)`?\s*[,;(]?\s*(?:not|never|instead\s+of)\s+`?(?P<bad>[\w.-]+)`?"),
    re.compile(r"(?i)\b" + _NEG + r"\s+(?:ever\s+)?use\s+`?(?P<bad>[\w.-]+)`?"),
    re.compile(r"(?i)\bno\s+`?(?P<bad>[\w.-]+)`?\s*[,;]?\s+(?:ever|here|in\s+this\s+(?:repo|project))\b"),
]
_BAN_CMD = re.compile(r"(?i)\b" + _NEG + r"\s+(?:ever\s+)?run\s+`(?P<cmd>[^`]{3,})`")
_FORCE_PUSH = re.compile(r"(?i)\b" + _NEG + r"\s+(?:ever\s+)?force[- ]?push")
_WHY = re.compile(r"(?i)(?:\bbecause\b|\bsince\b|\s[-–—]{1,2}\s|:\s)(?P<why>.+)$")
_BASH_WRITE = r"(?:sed\s+-i|perl\s+-p?i|>>?|\btee\b|\bmv\b|\bcp\b|\brm\b|\btruncate\b|\bpatch\b)"


def _why(line: str, fallback: str = "") -> str:
    m = _WHY.search(line)
    return (m.group("why").strip().rstrip(".") if m else "") or fallback


def _key(source: str, text: str) -> str:
    return hashlib.sha1((source + "|" + " ".join(text.split())).encode("utf-8")).hexdigest()[:12]


def compile_line(line: str, root: str, source: str, why: str = "") -> list:
    """Narrow enforceable patterns from one rule line. Unknown shapes compile to nothing."""
    text = line.strip().lstrip("-*0123456789. ").strip()
    if not text or text.startswith("<!--"):
        return []
    out = []
    base = {"source": source, "rule": text, "why": _why(text, why)}
    for pat in _PROTECT:
        m = pat.search(text)
        if m:
            p = m.group("path").strip("`").rstrip(".,;:")
            looks = p.endswith("/") or "/" in p or "." in p or "`" in m.group(0) or re.search(r"(?i)files?\s+(?:in|under)|folder|directory", m.group(0))
            if looks and p not in (".", "/") and os.path.exists(os.path.join(root, p.rstrip("/"))):
                out.append(dict(base, kind="protect-path", target=p.rstrip("/")))
                break
    for pat in _BAN_TOOL:
        m = pat.search(text)
        bad = m.group("bad").lower().rstrip(".,;:") if m else ""
        if m and bad in KNOWN_TOOLS and bad != (m.groupdict().get("good") or "").lower().rstrip(".,;:"):
            out.append(dict(base, kind="ban-tool", target=bad))
            break
    m = _BAN_CMD.search(text)
    if m:
        out.append(dict(base, kind="ban-command", target=" ".join(m.group("cmd").split())))
    if _FORCE_PUSH.search(text):
        out.append(dict(base, kind="no-force-push", target="git push --force"))
    for c in out:
        c["key"] = _key(source, text + "|" + c["kind"] + "|" + c["target"])
    return out


def compile_project(root: str, data: dict | None = None) -> list:
    rules = []
    for name in ("CLAUDE.md", "CLAUDE.local.md"):
        text = util.read_text(os.path.join(root, name))
        in_block = False
        for n, line in enumerate(text.splitlines(), 1):
            if "nsit:begin" in line:
                in_block = True
            if "nsit:end" in line:
                in_block = False
                continue
            if in_block:
                continue  # ledger rules are compiled from the ledger itself (with their own why)
            rules += compile_line(line, root, "{}:{}".format(name, n))
    for r in (data or {}).get("rules", []):
        if r.get("status") == "active" and not (r.get("scope") or {}).get("paths"):
            rules += compile_line(r["statement"], root, "rule " + r["id"], r.get("why", ""))
    return rules


def _rel(root: str, path: str) -> str:
    if not path:
        return ""
    ap = os.path.abspath(os.path.join(root, path))
    try:
        return os.path.relpath(ap, os.path.abspath(root))
    except ValueError:
        return path


def _under(rel: str, target: str) -> bool:
    return rel == target or rel.startswith(target + "/")


def _segment_writes(seg: str, root: str, target: str) -> bool:
    """Does this shell segment write to (or delete/move) something under `target`? Reads never count."""
    def hit(arg: str) -> bool:
        return bool(arg) and _under(_rel(root, arg.strip("'\"")), target)
    for m in re.finditer(r">>?\s*(\S+)", seg):
        if hit(m.group(1)):
            return True
    words = seg.split()
    if not words:
        return False
    while words and re.match(r"^\w+=", words[0]):
        words = words[1:]
    if words and words[0] == "sudo":
        words = words[1:]
    if not words:
        return False
    head, args = words[0], [w for w in words[1:] if not w.startswith("-") and not w.startswith(">")]
    inplace = (head == "sed" and any(w.startswith("-i") for w in words)) or (head == "perl" and any(re.match(r"-\w*i", w) for w in words))
    if inplace or head in ("rm", "truncate", "tee", "mv", "unlink", "shred", "patch", "touch"):
        return any(hit(a) for a in args)
    if head in ("cp", "rsync", "install", "ln") and args:
        return hit(args[-1])
    return False


def violates(rule: dict, root: str, tool: str, tool_input: dict) -> bool:
    kind, target = rule["kind"], rule["target"]
    if kind == "protect-path":
        if tool in EDIT_TOOLS:
            path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
            return _under(_rel(root, path), target)
        if tool == "Bash":
            return any(_segment_writes(seg, root, target) for seg in re.split(r"&&|\|\||[;|\n]", tool_input.get("command", "")))
        return False
    if tool != "Bash":
        return False
    cmd = " ".join((tool_input.get("command") or "").split())
    if kind == "ban-tool":
        return re.search(r"(?:^|[;&|(]\s*|\$\(\s*)(?:\w+=\S*\s+)*(?:sudo\s+)?" + re.escape(target) + r"(?=\s|$)", cmd) is not None
    if kind == "ban-command":
        return target.lower() in cmd.lower()
    if kind == "no-force-push":
        return re.search(r"\bgit\s+push\b.*\s(?:--force(?!-with-lease)\b|-f\b)", cmd) is not None
    return False


def check(root: str, tool: str, tool_input: dict, data: dict | None = None) -> list:
    return [r for r in compile_project(root, data) if violates(r, root, tool, tool_input)]
