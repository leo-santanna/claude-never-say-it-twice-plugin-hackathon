#!/usr/bin/env python3
"""Rubric judge: a cheap model (haiku) reads what the plugin kept in a project, like the graders do.

  tests/judge.py <project folder> [--model haiku] [--claude CMD]

Prints a JSON verdict and exits 0 on PASS. Rubric: every active rule states why, where it came from
(who + when), where it applies, and its quote (if any) supports it; no duplicates; no contradictions among active rules; superseded rules
are not presented as instructions. One `claude -p` call, no tools, no plugin, no user settings.
Python >= 3.9, standard library only.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import subprocess
import sys
import tempfile

RUBRIC = """You are grading the project memory a Claude Code plugin kept for a software project.
Below are the files it wrote. INSTRUCTION SURFACES are what the coding assistant follows; the AUDIT LOG
is history for reviewers.

Check each ACTIVE rule (in the instruction surfaces, plus active task/command rules listed in the audit log):
- why: the reason behind the rule is stated. When the person gave no reason, "not stated" or a reason marked
  "inferred: ..." is honest and PASSES. A why with no reason at all, only the rule's own words again (rule "Use
  pnpm", why "we use pnpm"), FAILS; a reason the person gave passes even if it is short or the rule mentions it.
- source: who decided it AND when (a date) are stated ("user", "<Name> (relayed by user)", or "learned ..." for a
  lesson learned in the project, is an acceptable who)
- quote_supports: if the rule has a Quote, the quoted words actually support the rule: they state or clearly
  imply the statement (or, for a lesson, show the evidence: the command or documented route that did not work and the one that worked), and they are
  consistent with the why. A quote about something else (e.g. a task instruction like "do not edit the tests"
  under a rule about how to run the tests) FAILS. A rule with no quote passes this check.
- scope: where it applies is clear: the whole project (CLAUDE.md block), listed folders (.claude/rules with
  paths), a kind of task, or a command (task/command rules are shown by hooks at that moment, so they appear
  only in the audit log with a "Scope: tasks mentioning ..." or "Scope: commands matching ..." line)
Then check across all instruction surfaces:
- no_duplicates: no rule appears twice (in one file or across files)
- no_contradictions: no two active rules contradict each other; replaced rules are not shown as instructions

Reply with ONLY a JSON object, no prose, no code fence:
{"rules":[{"id":"r0001","why":true,"source":true,"scope":true,"quote_supports":true}],"no_duplicates":true,"no_contradictions":true,"issues":["..."],"pass":true}
"pass" is true only if every rule passes all four checks and both cross-checks hold. Judge only what is
shown: a surface that is absent simply has no rules, it is not missing evidence.

"""


def collect(project: str) -> str:
    parts = []
    claude_md = os.path.join(project, "CLAUDE.md")
    if os.path.exists(claude_md):
        with open(claude_md, encoding="utf-8") as fh:
            parts.append("=== INSTRUCTION SURFACE: CLAUDE.md ===\n" + fh.read())
    else:
        parts.append("(There is no CLAUDE.md: the plugin had no project-wide rules to write. That is fine.)")
    for path in sorted(glob.glob(os.path.join(project, ".claude", "rules", "*.md"))):
        with open(path, encoding="utf-8") as fh:
            parts.append("=== INSTRUCTION SURFACE: .claude/rules/{} ===\n{}".format(os.path.basename(path), fh.read()))
    if not glob.glob(os.path.join(project, ".claude", "rules", "*.md")):
        parts.append("(There are no .claude/rules files: no folder-scoped rules. That is fine.)")
    audit = os.path.join(project, ".claude", "nsit", "ledger.md")
    if os.path.exists(audit):
        with open(audit, encoding="utf-8") as fh:
            parts.append("=== AUDIT LOG: .claude/nsit/ledger.md ===\n" + fh.read())
    return "\n\n".join(parts)


def judge(project: str, model: str = "haiku", claude: str = "claude", env: dict | None = None) -> dict:
    files = collect(project)
    if not files.strip():
        return {"pass": False, "issues": ["the plugin kept nothing"]}
    cmd = claude.split() + ["-p", RUBRIC + files, "--model", model, "--output-format", "json",
                            "--setting-sources", "", "--tools", "", "--max-turns", "2", "--max-budget-usd", "0.25"]
    env = dict(env if env is not None else os.environ)
    env["NSIT_CHILD"] = "1"
    with tempfile.TemporaryDirectory(prefix="nsit-judge-") as cwd:
        p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=180)
    try:
        outer = json.loads(p.stdout)
        text = outer.get("result", "")
        m = re.search(r"\{.*\}", text, re.S)
        verdict = json.loads(m.group(0)) if m else {"pass": False, "issues": ["no JSON in judge reply ({}, {} turns): {}".format(
            outer.get("subtype", ""), outer.get("num_turns"), text[:300])]}
        verdict["cost_usd"] = outer.get("total_cost_usd", 0.0)
    except ValueError:
        verdict = {"pass": False, "issues": ["judge call failed: " + (p.stderr or p.stdout)[-300:]]}
    rules = verdict.get("rules") if isinstance(verdict.get("rules"), list) else []
    checks_ok = all(v is not False for r in rules if isinstance(r, dict) for k, v in r.items() if k != "id") and \
        verdict.get("no_duplicates") is not False and verdict.get("no_contradictions") is not False
    verdict["pass"] = bool(verdict.get("pass")) and checks_ok  # a failed check fails the verdict, whatever "pass" says
    return verdict


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="rubric judge over a project's kept memory")
    ap.add_argument("project")
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--claude", default="claude")
    args = ap.parse_args(argv)
    v = judge(os.path.abspath(args.project), args.model, args.claude)
    print(json.dumps(v, indent=2))
    return 0 if v["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
