"""Render the ledger into native Claude Code memory surfaces.

- Global active rules -> managed block in the project CLAUDE.md (<= 40 lines).
- Path-scoped active rules -> .claude/rules/nsit-<slug>.md with `paths:` frontmatter
  (Claude Code loads these only when it works on a matching file).
- Every rule, any status, with full source -> .claude/nsit/ledger.md (human/grader view).

All output passes through the redactor before it is written.
"""
from __future__ import annotations

import glob
import json
import os
import re

from . import ledger as _ledger
from . import redact as _redact
from . import util

BEGIN = "<!-- nsit:begin -->"
END = "<!-- nsit:end -->"
BLOCK_MAX_LINES = 40
RULES_DIR = os.path.join(".claude", "rules")
RULE_PREFIX = "nsit-"
_BLOCK_RE = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", re.S)


def _date(ts: str) -> str:
    return (ts or "")[:10]


def rule_line(rule: dict) -> str:
    src = rule.get("source") or {}
    line = "- {} Why: {}".format(rule["statement"].rstrip(), rule["why"].rstrip())
    exp = rule.get("expires")
    if exp:
        line += " Until: {} {}.".format(exp.get("type"), exp.get("value", "")).rstrip()
    who = ", ".join(x for x in (src.get("who"), _date(src.get("when", ""))) if x)
    return "{} Source: {} [{}]".format(line, who, rule.get("id", ""))


def claude_block(rules: list) -> str:
    """The managed CLAUDE.md block for global active rules, capped at BLOCK_MAX_LINES."""
    head = [BEGIN, "## Project rules (remembered by never-say-it-twice)",
            "Source of truth: .claude/nsit/ledger.json. Folder rules: .claude/rules/nsit-*.md."]
    tail = [END]
    room = BLOCK_MAX_LINES - len(head) - len(tail)
    lines = [rule_line(r) for r in rules]
    if len(lines) > room:
        hidden = len(lines) - (room - 1)
        lines = lines[: room - 1] + ["- ({} more rules in .claude/nsit/ledger.md)".format(hidden)]
    if not lines:
        lines = ["- (no rules yet)"]
    return "\n".join(head + lines + tail) + "\n"


def merge_block(existing: str, block: str) -> str:
    """Replace the managed block in CLAUDE.md text, or append it, leaving other content untouched."""
    if BEGIN in existing and END in existing:
        return _BLOCK_RE.sub(lambda _m: block, existing, count=1)
    if not existing.strip():
        return block
    return existing.rstrip("\n") + "\n\n" + block


def scope_slug(paths: list) -> str:
    raw = "-".join(paths)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", raw.replace("**", "").replace("*", "")).strip("-").lower()
    return (slug or "root")[:60]


def scoped_files(rules: list) -> dict:
    """Map file name -> content for path-scoped rules, grouped by identical path lists."""
    groups: dict = {}
    for r in rules:
        key = tuple(sorted(r["scope"]["paths"]))
        groups.setdefault(key, []).append(r)
    out = {}
    for paths, items in sorted(groups.items()):
        name = RULE_PREFIX + scope_slug(list(paths)) + ".md"
        body = ["---", "paths: " + json.dumps(list(paths)), "---",
                "# Rules for {} (managed by never-say-it-twice)".format(", ".join(paths)), ""]
        body += [rule_line(r) for r in items]
        out[name] = "\n".join(body) + "\n"
    return out


def ledger_md(data: dict) -> str:
    lines = ["# Project memory ledger (generated from ledger.json, do not edit by hand)", ""]
    rules = data.get("rules", [])
    if not rules:
        lines.append("No rules yet.")
    for status in _ledger.STATUSES:
        items = [r for r in rules if r.get("status") == status]
        if not items:
            continue
        lines += ["## {} ({})".format(status.capitalize(), len(items)), ""]
        for r in items:
            src = r.get("source") or {}
            scope = r.get("scope") or {}
            lines.append("### {} {}".format(r["id"], r["statement"]))
            lines.append("- Why: {}".format(r["why"]))
            lines.append("- Source: {} on {}{}".format(
                src.get("who", "?"), src.get("when", "?"),
                " (session {})".format(src["session"][:8]) if src.get("session") else ""))
            if src.get("quote"):
                lines.append('- Quote: "{}"'.format(src["quote"]))
            lines.append("- Scope: {}".format(", ".join(scope.get("paths") or []) or "whole project"))
            if r.get("expires"):
                lines.append("- Ends: {} {}".format(r["expires"].get("type"), r["expires"].get("value", "")))
            if r.get("status_reason"):
                lines.append("- Status reason: {}".format(r["status_reason"]))
            if r.get("supersedes"):
                lines.append("- Replaces: {}".format(", ".join(r["supersedes"])))
            if r.get("superseded_by"):
                lines.append("- Replaced by: {}".format(r["superseded_by"]))
            lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def render(root: str, data: dict | None = None) -> list:
    """Write every rendered surface. Returns the list of files that changed (relative paths)."""
    if data is None:
        data = _ledger.load(root)
    act = _ledger.active(data)
    changed = []

    def write(rel: str, text: str) -> None:
        if util.atomic_write(os.path.join(root, rel), _redact.redact(text, root)):
            changed.append(rel)

    # CLAUDE.md managed block (only create CLAUDE.md once there is something to say)
    claude_md = os.path.join(root, "CLAUDE.md")
    existing = util.read_text(claude_md)
    globals_ = [r for r in act if _ledger.is_global(r)]
    if globals_ or BEGIN in existing:
        write("CLAUDE.md", merge_block(existing, claude_block(globals_)))

    # Path-scoped rule files; remove ours that no longer have rules
    wanted = scoped_files([r for r in act if not _ledger.is_global(r)])
    for name, text in wanted.items():
        write(os.path.join(RULES_DIR, name), text)
    for path in glob.glob(os.path.join(root, RULES_DIR, RULE_PREFIX + "*.md")):
        name = os.path.basename(path)
        if name not in wanted:
            os.unlink(path)
            changed.append(os.path.join(RULES_DIR, name))

    write(os.path.join(util.NSIT_DIR, "ledger.md"), ledger_md(data))
    return changed
