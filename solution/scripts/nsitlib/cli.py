"""Command line for the ledger. Used by hooks.json, by Claude (via Bash) and by tests.

  nsit.py hook <Event>            run a hook (stdin: hook JSON)
  nsit.py add --statement ... --why ... --who ... [--quote ..] [--paths a,b] [--topic t]
  nsit.py add --json '<rule json>'   (or --json - to read stdin)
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
            "scope": {"paths": args.paths},
        }
    root = util.project_root(args.project)
    try:
        rule = ledger.add_rule(root, fields)
    except ledger.LedgerError as exc:
        print("nsit: rule not saved: {}".format(exc), file=sys.stderr)
        return 2
    render.render(root)
    print("nsit: saved {}: {}".format(rule["id"], rule["statement"]))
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
    a.set_defaults(fn=_cmd_add)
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
