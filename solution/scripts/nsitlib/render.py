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


def _sentence(text: str) -> str:
    text = (text or "").strip()
    return text if not text or text[-1] in ".!?" else text + "."


def until_text(exp: dict) -> str:
    kind, value = exp.get("type"), exp.get("value", "")
    return {"branch_merged": "branch {} is merged", "tag": "a tag matching {} exists",
            "version": "the project version reaches {}", "date": "{}", "file_exists": "{} exists",
            "manual": "removed by hand{}"}.get(kind, kind + " {}").format(value)


def scope_text(rule: dict) -> str:
    sc = rule.get("scope") or {}
    if sc.get("paths"):
        return "files under " + ", ".join(sc["paths"]) + " (loaded by Claude Code from .claude/rules/)"
    if sc.get("tasks"):
        return "tasks mentioning " + ", ".join(sc["tasks"]) + " (shown by the prompt hook)"
    if sc.get("commands"):
        return "commands matching " + ", ".join(sc["commands"]) + " (shown before the command runs)"
    return "whole project (CLAUDE.md)"


def rule_line(rule: dict) -> str:
    src = rule.get("source") or {}
    line = "- {} Why: {}".format(_sentence(rule["statement"]), _sentence(rule["why"]))
    exp = rule.get("expires")
    if exp:
        line += " Until: {}.".format(until_text(exp))
    return "{} Source: {} [{}]".format(line, source_text(src), rule.get("id", ""))


def source_text(src: dict) -> str:
    """'user, 2026-12-07' or 'Marta (relayed by user), decided 2026-12-06 (yesterday), recorded 2026-12-07'."""
    rec = _date(src.get("when", ""))
    dec = src.get("decided") or ""
    if dec and dec != rec:
        when = "decided {}{}, recorded {}".format(dec, " ({})".format(src["decided_phrase"]) if src.get("decided_phrase")
                                                 else "", rec)
    else:
        when = rec
    return ", ".join(x for x in (src.get("who"), when) if x)


def claude_block(rules: list, hook_rules: int = 0) -> str:
    """The managed CLAUDE.md block for global active rules, capped at BLOCK_MAX_LINES. When task/command rules
    exist (shown by hooks, never in an always-loaded file), one pointer line says so."""
    head = [BEGIN, "## Project rules (remembered by never-say-it-twice)",
            "Source of truth: .claude/nsit/ledger.json. Folder rules: .claude/rules/nsit-*.md."]
    tail = [END]
    pointer = []
    if hook_rules:
        pointer = ["- Also kept: {} task/command rule{} that hooks show only when the task or command comes up; "
                   "listed with why/source/scope in .claude/nsit/ledger.md.".format(hook_rules, "" if hook_rules == 1 else "s")]
    room = BLOCK_MAX_LINES - len(head) - len(tail) - len(pointer)
    lines = [rule_line(r) for r in rules]
    if len(lines) > room:
        hidden = len(lines) - (room - 1)
        lines = lines[: room - 1] + ["- ({} more active rules in .claude/nsit/ledger.md)".format(hidden)]
    if not lines and not pointer:
        lines = ["- (no rules yet)"]
    return "\n".join(head + lines + pointer + tail) + "\n"


def merge_block(existing: str, block: str) -> str:
    """Replace the managed block in CLAUDE.md text, or append it, leaving other content untouched."""
    if BEGIN in existing and END in existing:
        return _BLOCK_RE.sub(lambda _m: block, existing, count=1)
    if not existing.strip():
        return block
    return existing.rstrip("\n") + "\n\n" + block


def _frontmatter_paths(text: str) -> tuple:
    """(paths, body) of a .claude/rules file: `paths: [..]`, `paths: a, b` or a YAML list under `paths:`."""
    m = re.match(r"\A---\s*\n(.*?)\n---\s*\n?", text or "", re.S)
    if not m:
        return [], text or ""
    head, body, paths = m.group(1), (text or "")[m.end():], []
    lines = head.splitlines()
    for i, ln in enumerate(lines):
        mm = re.match(r"^paths:\s*(.*)$", ln.strip())
        if not mm:
            continue
        val = mm.group(1).strip()
        if val.startswith("["):
            try:
                paths = [str(x) for x in json.loads(val)]
            except ValueError:
                paths = [x.strip().strip("'\"") for x in val.strip("[]").split(",") if x.strip()]
        elif val:
            paths = [x.strip().strip("'\"") for x in val.split(",") if x.strip()]
        else:
            for nxt in lines[i + 1:]:
                item = re.match(r"^\s*-\s*(.+)$", nxt)
                if not item:
                    break
                paths.append(item.group(1).strip().strip("'\""))
        break
    return [p for p in paths if p], body


def folder_rules(root: str) -> list:
    """[(file name, path globs, body)] for every .claude/rules/*.md with `paths:` (human-written ones included)."""
    out = []
    for path in sorted(glob.glob(os.path.join(root, RULES_DIR, "*.md"))):
        paths, body = _frontmatter_paths(util.read_text(path))
        if paths and body.strip():
            out.append((os.path.basename(path), paths, body.strip()))
    return out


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


def ledger_md(data: dict, enforced: list | None = None) -> str:
    rules = data.get("rules", [])
    counts = {k: sum(1 for r in _ledger.active(data) if _ledger.kind(r) == k) for k in ("global", "path", "task", "command")}
    lines = ["# Project memory: audit log (generated, NOT instructions)", "",
             "This file is written by the never-say-it-twice plugin. It lists every rule the plugin learned in this",
             "project: what it says, why, who said it and when, and where it applies, including rules that were later",
             "replaced, expired or found stale. It is a record for people and reviewers; do not edit it by hand",
             "(the machine-readable source is ledger.json next to it).", "",
             "How each active rule reaches Claude:",
             "- Whole project ({global}): the never-say-it-twice block in CLAUDE.md, loaded every session.".format(**counts),
             "- Folders ({path}): .claude/rules/nsit-*.md, loaded by Claude Code only when it works on matching files.".format(**counts),
             "- Tasks ({task}): in no always-loaded file; a hook shows the rule when a prompt mentions the task.".format(**counts),
             "- Commands ({command}): in no always-loaded file; a hook shows the rule right before a matching shell "
             "command runs.".format(**counts), ""]
    if enforced:
        lines += ["## Enforced by code ({})".format(len(enforced)), "",
                  "Written rules (from CLAUDE.md files or this ledger) that a hook enforces without a model: the first",
                  "violation gets a reminder, every later one is blocked with the rule, its why, and a request to ask",
                  "the user to lift it. Violation counts are local (state.json).", ""]
        for e in enforced:
            lines.append('- "{}" ({}): {}{}'.format(e["rule"], e["source"], e["what"],
                                                      " [spec attached by Claude]" if e.get("spec") else ""))
        lines.append("")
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
            lines.append("- Source: {}{}{}".format(
                src.get("who", "?"), " on {}".format(src.get("when", "?")) if not src.get("decided") else
                ", decided {}{}; recorded {}".format(src["decided"], ' ("{}")'.format(src["decided_phrase"])
                                                     if src.get("decided_phrase") else "", src.get("when", "?")),
                " (session {})".format(src["session"][:8]) if src.get("session") else ""))
            if src.get("quote"):
                lines.append('- Quote: "{}"'.format(src["quote"]))
            lines.append("- Scope: {}".format(scope_text(r)))
            if r.get("expires"):
                lines.append("- Ends: {}".format(until_text(r["expires"])))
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
    hook_rules = sum(1 for r in act if _ledger.kind(r) in ("task", "command"))
    if globals_ or hook_rules or BEGIN in existing:
        write("CLAUDE.md", merge_block(existing, claude_block(globals_, hook_rules)))

    # Path-scoped rule files; remove ours that no longer have rules
    wanted = scoped_files([r for r in act if _ledger.kind(r) == "path"])
    for name, text in wanted.items():
        write(os.path.join(RULES_DIR, name), text)
    for path in glob.glob(os.path.join(root, RULES_DIR, RULE_PREFIX + "*.md")):
        name = os.path.basename(path)
        if name not in wanted:
            os.unlink(path)
            changed.append(os.path.join(RULES_DIR, name))

    from . import enforce as _enforce
    seen, enforced = set(), []
    for e in _enforce.compile_project(root, data):
        what = _enforce.describe(e)
        if (e["key"], what) not in seen:
            seen.add((e["key"], what))
            enforced.append({"rule": e["rule"], "source": e["source"], "what": what, "spec": e["kind"] == "spec"})
    write(os.path.join(util.NSIT_DIR, "ledger.md"), ledger_md(data, enforced))
    return changed
