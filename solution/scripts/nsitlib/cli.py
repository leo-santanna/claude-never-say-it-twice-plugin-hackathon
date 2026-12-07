"""Command line for the ledger. Used by hooks.json, by Claude (via Bash) and by tests.

  nsit.py hook <Event>            run a hook (stdin: hook JSON)
  nsit.py add --statement ... --why ... --who ... [--quote ..] [--paths a,b] [--topic t]
  nsit.py add --json '<rule json>'   (or --json - to read stdin)
         [--supersedes r0001] [--also]      exit 3 = related rules exist, say which applies
  nsit.py edit <id> [--paths ..] [--tasks ..] [--commands ..] [--until ..] [--topic ..]
  nsit.py skip                    the flagged message held no durable rule (clears the Stop check)
  nsit.py list [--all] [--json]
  nsit.py render
  nsit.py redact                  (stdin -> stdout, for checks)
"""
from __future__ import annotations

import argparse
import json
import sys

from . import util


def _cmd_hook(args) -> int:
    from . import hooks
    return hooks.run(args.event)


def _cmd_add(args) -> int:
    from . import ledger, render
    if args.json:
        raw = sys.stdin.read() if args.json == "-" else args.json
        try:
            fields = json.loads(raw)
        except ValueError as exc:
            print("nsit: --json is not valid JSON: {}".format(exc), file=sys.stderr)
            return 2
    else:
        fields = {
            "statement": args.statement, "why": args.why, "topic": args.topic,
            "source": {"who": args.who, "quote": args.quote, "when": args.when},
            "scope": {"paths": args.paths, "tasks": args.tasks, "commands": args.commands},
            "supersedes": args.supersedes,
        }
        if args.until:
            from . import conditions
            try:
                fields["expires"] = conditions.parse_until(args.until)
            except ValueError as exc:
                print("nsit: rule not saved: {}".format(exc), file=sys.stderr)
                return 2
    root = util.project_root(args.project)
    try:
        res = ledger.add_rule(root, fields, also=args.also)
    except ledger.LedgerError as exc:
        print("nsit: rule not saved: {}".format(exc), file=sys.stderr)
        return 2
    if res.status == "duplicate":
        from . import state
        state.note_write(root)
        print("nsit: already {} {}: {} (nothing added)".format(
            "written in" if ":" in res.rule["id"] else "recorded as", res.rule["id"], res.rule["statement"]))
        return 0
    if res.status == "conflict":
        print("nsit: NOT saved yet: related active rules exist:")
        for r in res.conflicts:
            print("  " + render.rule_line(r))
        print("Decide from the conversation, do not ask the user to choose: rerun the same command with "
              "--supersedes <id>[,<id>] if the new rule replaces them (the old line is retired, not kept beside it), "
              "or with --also if both apply. If you must ask, propose one concrete change that a plain 'yes' applies.")
        return 3
    render.render(root)
    r = res.rule
    print("nsit: saved {}: {}".format(r["id"], render.rule_line(r)[2:]))
    for note in res.notes:
        print("nsit: " + note)
    if res.replaced:
        print("nsit: replaced {} (kept in the audit log as superseded)".format(", ".join(res.replaced)))
    print("nsit: scope: {}. Apply it from now on in this session too.".format(render.scope_text(r)))
    if (r.get("expires") or {}).get("inferred"):
        print("nsit: end condition taken from the wording: until {} (it will end by itself; change with: edit {} "
              "--until ...)".format(render.until_text(r["expires"]), r["id"]))
    hint = _folder_hint(root, r)
    if hint:
        print(hint)
    return 0


def _folder_hint(root: str, rule: dict) -> str:
    """A project-wide rule that names a top-level folder may belong to that folder only."""
    import os
    import re
    from . import ledger
    if not ledger.is_global(rule):
        return ""
    for m in re.finditer(r"(?i)\b(?:in|under|inside|within|for)\s+(?:the\s+)?`?([A-Za-z0-9_-]+(?:/[A-Za-z0-9_.-]+)*)/?`?",
                         rule["statement"]):
        name = m.group(1)
        if name not in (".claude", ".git") and os.path.isdir(os.path.join(root, name)):
            return ('nsit: hint: this mentions {n}/. If it applies only there, narrow it: '
                    '{c} edit {i} --paths "{n}/**"').format(n=name, i=rule["id"], c=_self())
    return ""


def _self() -> str:
    import os
    return 'python3 "{}"'.format(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "nsit.py"))


def _cmd_edit(args) -> int:
    from . import conditions, ledger, render
    changes = {}
    for key in ("paths", "tasks", "commands", "topic"):
        val = getattr(args, key)
        if val is not None:
            changes[key] = val
    if args.until is not None:
        try:
            changes["expires"] = conditions.parse_until(args.until) if args.until else None
        except ValueError as exc:
            print("nsit: not changed: {}".format(exc), file=sys.stderr)
            return 2
    root = util.project_root(args.project)
    try:
        r = ledger.edit_rule(root, args.id, changes)
    except ledger.LedgerError as exc:
        print("nsit: not changed: {}".format(exc), file=sys.stderr)
        return 2
    render.render(root)
    print("nsit: updated {}: {} Scope: {}.".format(r["id"], r["statement"], render.scope_text(r)))
    return 0


def _cmd_skip(args) -> int:
    from . import state
    state.note_write(util.project_root(args.project))
    print("nsit: ok, nothing recorded for that message.")
    return 0


def _cmd_enforce(args) -> int:
    """Attach a narrow enforcement spec to a written rule (model judges, code enforces)."""
    from . import enforce, ledger, render, state
    root = util.project_root(args.project)
    data = ledger.load(root)
    spec = {"tool": args.tool, "command": args.command, "path": args.path, "token": args.token, "within": args.within}
    rec, err = enforce.add_spec(root, args.rule, spec, data)
    if err:
        print("nsit: not stored: " + err, file=sys.stderr)
        return 2
    print('nsit: rule "{}" ({}) is now enforced by code: {}.'.format(rec["rule"], rec["source"], enforce.describe(
        dict(rec, kind="spec"))))
    if args.violated:
        n = state.mark_violated(root, rec["key"], rec)
        print("nsit: recorded as broken {} time(s); the next violation is blocked.".format(n))
    else:
        print("nsit: the first violation gets a reminder, later ones are blocked.")
    render.render(root, data)
    return 0


def _cmd_retire(args) -> int:
    from . import ledger
    try:
        r = ledger.retire_rule(util.project_root(args.project), args.id, args.reason)
    except ledger.LedgerError as exc:
        print("nsit: " + str(exc), file=sys.stderr)
        return 2
    print("nsit: retired {}: {} ({}); it no longer applies or is enforced.".format(r["id"], r["statement"],
                                                                                   r["status_reason"]))
    return 0


def _cmd_list(args) -> int:
    from . import ledger, render
    data = ledger.load(util.project_root(args.project))
    rules = data["rules"] if args.all else ledger.active(data)
    if args.json:
        print(json.dumps(rules, indent=2))
    else:
        for r in rules:
            print("[{}] {}".format(r["status"], render.rule_line(r)[2:]))
    return 0


def _cmd_render(args) -> int:
    from . import render
    for rel in render.render(util.project_root(args.project)):
        print("nsit: updated {}".format(rel))
    return 0


def _cmd_redact(args) -> int:
    from . import redact
    sys.stdout.write(redact.redact(sys.stdin.read(), util.project_root(args.project)))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="nsit", description="never-say-it-twice project memory")
    p.add_argument("--project", help="project folder (default: CLAUDE_PROJECT_DIR, git root, cwd)")
    sub = p.add_subparsers(dest="cmd")
    h = sub.add_parser("hook")
    h.add_argument("event")
    h.set_defaults(fn=_cmd_hook)
    a = sub.add_parser("add")
    a.add_argument("--json")
    a.add_argument("--statement")
    a.add_argument("--why")
    a.add_argument("--who", default="user")
    a.add_argument("--quote", default="")
    a.add_argument("--when")
    a.add_argument("--paths", default="")
    a.add_argument("--topic", default="")
    a.add_argument("--tasks", default="", help="task keywords: shown when a prompt mentions them")
    a.add_argument("--commands", default="", help="command patterns: shown before a matching shell command")
    a.add_argument("--until", default="", help="branch:<b> | tag:<t> | version:<x.y.z> | date:<YYYY-MM-DD> | file:<p>")
    a.add_argument("--supersedes", default="", help="comma-separated ids this rule replaces")
    a.add_argument("--also", action="store_true", help="related rules exist but both apply")
    a.set_defaults(fn=_cmd_add)
    e = sub.add_parser("edit", help="change a rule's scope, end condition or topic")
    e.add_argument("id")
    for key in ("paths", "tasks", "commands", "topic", "until"):
        e.add_argument("--" + key, default=None)
    e.set_defaults(fn=_cmd_edit)
    en = sub.add_parser("enforce", help="make code enforce a written rule from its next violation")
    en.add_argument("--rule", required=True, help="the rule line as written (or part of it), or a ledger id")
    en.add_argument("--tool", required=True, choices=["Bash", "Edit"])
    en.add_argument("--command", default="", help="regex of the forbidden shell command (--tool Bash)")
    en.add_argument("--path", default="", help="glob of files that must not be edited (--tool Edit)")
    en.add_argument("--token", default="", help="text that must not be added in edits (--tool Edit)")
    en.add_argument("--within", default="", help="glob limiting --token to some files")
    en.add_argument("--violated", action="store_true", help="the rule was just broken: block the next violation")
    en.set_defaults(fn=_cmd_enforce)
    rt = sub.add_parser("retire", help="the user lifted a rule: stop applying and enforcing it")
    rt.add_argument("id")
    rt.add_argument("--reason", default="lifted by the user")
    rt.set_defaults(fn=_cmd_retire)
    sub.add_parser("skip", help="the last flagged message held no durable rule").set_defaults(fn=_cmd_skip)
    ls = sub.add_parser("list")
    ls.add_argument("--all", action="store_true")
    ls.add_argument("--json", action="store_true")
    ls.set_defaults(fn=_cmd_list)
    sub.add_parser("render").set_defaults(fn=_cmd_render)
    sub.add_parser("redact").set_defaults(fn=_cmd_redact)
    args = p.parse_args(argv)
    if not getattr(args, "fn", None):
        p.print_help()
        return 2
    return args.fn(args)
