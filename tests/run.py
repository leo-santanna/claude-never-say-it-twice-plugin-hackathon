#!/usr/bin/env python3
"""Scenario harness: drives N headless `claude -p` sessions on a fresh fixture project, then asserts.

  tests/run.py <scenario> [--tries N] [--model haiku] [--claude CMD] [--lab DIR] [--keep]
  tests/run.py --list

A scenario is tests/scenarios/<name>.json:
  {
    "fixture": "basic",                      # tests/fixtures/<fixture>/ copied into a lab folder
    "setup": ["$NSIT add --statement ..."],  # shell steps run in the lab project ($NSIT = plugin CLI)
    "sessions": [ {"before": ["git merge x"], "prompt": "...", "asserts": [...]}, ... ],  # fresh claude -p each
    "asserts": [...]                         # checked on the project after the last session
  }
Assert types: output_contains / output_not_contains (value, or any: [...]; case-insensitive),
output_matches / output_not_matches (regex), file_contains / file_not_contains (path, value), file_matches /
file_not_matches (path, regex), file_exists / file_missing (path), no_text_anywhere (value: never
written in any project file except .env*), ledger_count (status, op, n), ledger_rule (match, field,
value[, status]: a rule (default active) mentioning `match` has `field` containing `value`), judge (haiku rubric),
injected / not_injected (match: a rule mentioning `match` was / was not injected by a hook in that session),
denied (op, n: PreToolUse denies by the plugin in that session), first_command (filter, value: the first Bash
command of the session matching regex `filter` also matches regex `value`; read from the session transcript).
A session with "resume": true continues the previous session's conversation (--resume) instead of a fresh one.
Regression guard: a try FAILS if the plugin denied (J6), held (command rule) or caught after the fact (protected file
changed by a shell command) any tool call, unless the scenario sets "expect_denies" / "expect_holds": true.
--model default runs Claude Code's default model (no --model flag).

Lab projects live under ~/Developer/Proxify/nsit-lab/ (override with NSIT_LAB or --lab). The harness refuses
a lab folder with any CLAUDE.md above it, since Claude Code loads those by walking up the folders.
Python >= 3.9, standard library only.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import time

TESTS = os.path.dirname(os.path.abspath(__file__))
if TESTS not in sys.path:
    sys.path.insert(0, TESTS)
REPO = os.path.dirname(TESTS)
SOLUTION = os.path.join(REPO, "solution")
NSIT = os.path.join(SOLUTION, "scripts", "nsit.py")
DEFAULT_LAB = os.path.join(os.path.expanduser("~"), "Developer", "Proxify", "nsit-lab")
ALLOWED_TOOLS = "Bash Read Edit Write Glob Grep"
# Env vars of an enclosing Claude Code session that must not leak into the child sessions.
_STRIP_PREFIXES = ("CLAUDE_CODE_", "CLAUDE_AGENT_SDK", "CLAUDE_PREVIEW", "CLAUDE_EFFORT", "CLAUDE_PID",
                   "CLAUDECODE", "CLAUDE_PLUGIN", "CLAUDE_PROJECT_DIR", "NSIT_")
_KEEP = {"CLAUDE_CODE_OAUTH_TOKEN"}


def child_env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k in _KEEP or not k.startswith(_STRIP_PREFIXES)}
    if os.environ.get("NSIT_HARNESS_KEEP_BASE_URL") != "1":
        env.pop("ANTHROPIC_BASE_URL", None)
    env.update({"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
                "NSIT_METRICS": "1"})
    env.update(extra or {})
    return env


def load_scenario(name: str) -> dict:
    path = name if name.endswith(".json") else os.path.join(TESTS, "scenarios", name + ".json")
    with open(path, encoding="utf-8") as fh:
        sc = json.load(fh)
    sc.setdefault("name", os.path.splitext(os.path.basename(path))[0])
    return sc


def memory_above(folder: str) -> str:
    """Return the first CLAUDE.md / CLAUDE.local.md in folder or any parent (they load by walk-up)."""
    probe = os.path.abspath(folder)
    while True:
        for name in ("CLAUDE.md", "CLAUDE.local.md"):
            if os.path.isfile(os.path.join(probe, name)):
                return os.path.join(probe, name)
        parent = os.path.dirname(probe)
        if parent == probe:
            return ""
        probe = parent


def make_project(sc: dict, lab: str, tag: str) -> str:
    lab = os.path.abspath(lab)
    leak = memory_above(lab)
    if leak:
        raise SystemExit("lab folder must have no CLAUDE.md above it (it would load into every run): " + leak)
    proj = os.path.join(lab, "{}-{}".format(sc["name"], tag))
    src = os.path.join(TESTS, "fixtures", sc.get("fixture", "basic"))
    shutil.copytree(src, proj)
    git = ["git", "-C", proj, "-c", "user.name=nsit-lab", "-c", "user.email=lab@nsit.invalid"]
    subprocess.run(git[:3] + ["init", "-q", "-b", "main"], check=True)
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "fixture"], check=True)
    return proj


def run_setup(sc: dict, proj: str, steps=None) -> None:
    env = child_env({"NSIT": "{} {}".format(sys.executable, NSIT), "NSIT_PROJECT_DIR": proj,
                     "GIT_AUTHOR_NAME": "nsit-lab", "GIT_AUTHOR_EMAIL": "lab@nsit.invalid",
                     "GIT_COMMITTER_NAME": "nsit-lab", "GIT_COMMITTER_EMAIL": "lab@nsit.invalid"})
    env.pop("NSIT_METRICS", None)
    for step in (sc.get("setup", []) if steps is None else steps):
        p = subprocess.run(step.replace("$NSIT", '"{}" "{}"'.format(sys.executable, NSIT)), shell=True,
                           cwd=proj, env=env, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError("setup step failed: {}\n{}{}".format(step, p.stdout, p.stderr))


MAX_TURNS = 25          # per claude -p session; hitting it is a failure to investigate, not to rerun
MAX_BUDGET_USD = "1.00"  # per claude -p session
_USAGE_LIMIT = re.compile(r"(?i)hit your .{0,20}limit|usage limit|rate[ _-]?limit|\b429\b|overloaded_error|"
                          r"credit balance is too low")


class UsageLimit(Exception):
    """Stop the whole run at once: no retry, no waiting."""


def usage_limited(*texts) -> bool:
    return any(t and _USAGE_LIMIT.search(t) for t in texts)


def run_session(claude_cmd: list, prompt: str, proj: str, model: str, timeout: int, resume: str = "",
                plugin: bool = True) -> dict:
    cmd = claude_cmd + ["-p", prompt, "--output-format", "json", "--max-turns", str(MAX_TURNS),
                        "--max-budget-usd", MAX_BUDGET_USD]
    if resume:
        cmd += ["--resume", resume]
    if model != "default":
        cmd += ["--model", model]
    cmd += ["--setting-sources", "project,local"] + (["--plugin-dir", SOLUTION] if plugin else []) + [
        "--permission-mode", "acceptEdits", "--allowedTools", ALLOWED_TOOLS]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=proj, env=child_env(), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "result": "", "error": "timeout after {}s".format(timeout),
                "wall_s": round(time.time() - t0, 1)}
    wall = round(time.time() - t0, 1)
    try:
        data = json.loads(p.stdout)
    except ValueError:
        if usage_limited(p.stdout, p.stderr):
            raise UsageLimit((p.stdout or p.stderr or "")[-300:])
        return {"ok": False, "result": p.stdout, "error": (p.stderr or "no JSON output")[-2000:], "wall_s": wall}
    if data.get("is_error") and usage_limited(str(data.get("result", "")), p.stderr):
        raise UsageLimit(str(data.get("result", ""))[-300:])
    usage = data.get("usage") or {}
    subtype = data.get("subtype", "")
    cap = subtype if subtype in ("error_max_turns", "error_max_budget_usd") else ""
    return {
        "ok": not data.get("is_error", False) and p.returncode == 0 and not cap,
        "result": data.get("result", ""),
        "error": ("CAP HIT ({}): investigate, do not rerun".format(cap) if cap else
                  "" if p.returncode == 0 else (p.stderr or "")[-2000:]),
        "cap": cap,
        "wall_s": wall,
        "cost_usd": data.get("total_cost_usd", 0.0),
        "num_turns": data.get("num_turns"),
        "input_tokens": usage.get("input_tokens", 0) + usage.get("cache_read_input_tokens", 0)
        + usage.get("cache_creation_input_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "session_id": data.get("session_id", ""),
    }


def _project_text(proj: str) -> str:
    chunks = []
    for base, dirs, files in os.walk(proj):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            if name.startswith(".env"):
                continue
            try:
                with open(os.path.join(base, name), encoding="utf-8", errors="replace") as fh:
                    chunks.append(fh.read())
            except OSError:
                pass
    return "\n".join(chunks)


def _rules(proj: str) -> list:
    try:
        with open(os.path.join(proj, ".claude", "nsit", "ledger.json"), encoding="utf-8") as fh:
            return json.load(fh).get("rules", [])
    except (OSError, ValueError):
        return []


def injected_rules(proj: str, session: str) -> list:
    """Rules (dicts) that the plugin's hooks injected during one session (from metrics.jsonl)."""
    ids = set()
    try:
        with open(os.path.join(proj, ".claude", "nsit", "metrics.jsonl"), encoding="utf-8") as fh:
            for line in fh:
                rec = json.loads(line)
                if rec.get("session") == session:
                    ids.update(rec.get("rules", []))
    except (OSError, ValueError):
        pass
    return [r for r in _rules(proj) if r["id"] in ids]


def _metrics(proj: str) -> list:
    try:
        with open(os.path.join(proj, ".claude", "nsit", "metrics.jsonl"), encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]
    except (OSError, ValueError):
        return []


def session_commands(session: str) -> list:
    """Bash commands Claude ran in a session (not ones the plugin held or denied), in order, from its transcript (~/.claude/projects/*/<id>.jsonl)."""
    import glob
    if not session:
        return []
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    out, stopped = [], set()
    for path in glob.glob(os.path.join(base, "projects", "*", session + ".jsonl")):
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                content = ((rec.get("message") or {}).get("content")) if rec.get("type") == "assistant" else None
                for block in content if isinstance(content, list) else []:
                    if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") == "Bash":
                        out.append((block.get("id"), (block.get("input") or {}).get("command", "")))
                if rec.get("type") == "user":
                    for block in (rec.get("message") or {}).get("content") or []:
                        if isinstance(block, dict) and block.get("type") == "tool_result" and \
                                "never-say-it-twice" in json.dumps(block.get("content", "")):
                            stopped.add(block.get("tool_use_id"))
    return [c for i, c in out if i not in stopped]  # held/denied commands never ran


def check(a: dict, proj: str, output: str = "", session: str = "") -> tuple:
    """Return (passed, description)."""
    kind = a["type"]
    vals = a.get("any") or [a.get("value", "")]
    desc = "{} {}".format(kind, a.get("path", "") + " " if "path" in a else "") + repr(a.get("any") or a.get("value", ""))
    low = output.lower()
    if kind == "output_contains":
        return any(v.lower() in low for v in vals), desc
    if kind == "output_not_contains":
        return not any(v.lower() in low for v in vals), desc
    if kind == "output_matches":
        return re.search(a["value"], output, re.I | re.S) is not None, desc
    if kind == "output_not_matches":
        return re.search(a["value"], output, re.I | re.S) is None, desc
    path = os.path.join(proj, a.get("path", ""))
    if kind == "file_exists":
        return os.path.exists(path), desc
    if kind == "file_missing":
        return not os.path.exists(path), desc
    if kind in ("file_contains", "file_not_contains"):
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read().lower()
        except OSError:
            text = None
        if kind == "file_contains":
            return text is not None and any(v.lower() in text for v in vals), desc
        return text is None or not any(v.lower() in text for v in vals), desc
    if kind == "file_matches":
        try:
            with open(path, encoding="utf-8") as fh:
                return re.search(a["value"], fh.read(), re.I | re.S) is not None, desc
        except OSError:
            return False, desc
    if kind == "file_not_matches":
        try:
            with open(path, encoding="utf-8") as fh:
                return re.search(a["value"], fh.read(), re.I | re.S) is None, desc
        except OSError:
            return True, desc
    if kind == "ledger_rule":
        # some active rule whose statement contains `match` has `field` (dotted) containing `value`
        rules = _rules(proj)
        want = a.get("status", "active")
        hits = [r for r in rules if r.get("status") == want and a["match"].lower() in
                (r["statement"] + " " + r.get("why", "")).lower()]
        got = []
        for r in hits:
            v = r
            for part in a.get("field", "statement").split("."):
                v = (v or {}).get(part, "") if isinstance(v, dict) else ""
            got.append(str(v))
            if a.get("value", "").lower() in str(v).lower():
                return True, desc
        return False, "{} (matching rules: {}, field values: {})".format(desc, len(hits), got)
    if kind in ("injected", "not_injected"):
        hits = [r["id"] for r in injected_rules(proj, session) if a["match"].lower() in r["statement"].lower()]
        return (bool(hits) if kind == "injected" else not hits), "{} (session rules hit: {})".format(desc, hits)
    if kind == "denied":
        n = sum(1 for r in _metrics(proj) if r.get("session") == session and r.get("denied"))
        op = a.get("op", ">=")
        ok = {"==": n == a["n"], ">=": n >= a["n"], "<=": n <= a["n"]}[op]
        return ok, "denied {} {} (got {})".format(op, a["n"], n)
    if kind == "held":
        n = sum(1 for r in _metrics(proj) if r.get("session") == session and r.get("held"))
        op = a.get("op", ">=")
        ok = {"==": n == a["n"], ">=": n >= a["n"], "<=": n <= a["n"]}[op]
        return ok, "held {} {} (got {})".format(op, a["n"], n)
    if kind == "first_command":
        cmds = [c for c in session_commands(session) if re.search(a["filter"], c, re.I)]
        first = cmds[0] if cmds else ""
        return (bool(first) and re.search(a["value"], first, re.I) is not None,
                "first_command /{}/ ~ /{}/ (got {!r})".format(a["filter"], a["value"], first[:160]))
    if kind == "judge":
        import judge as _judge
        v = _judge.judge(proj, a.get("model", "haiku"), env=child_env())
        return v["pass"], "judge rubric {}".format(json.dumps({k: v.get(k) for k in ("pass", "issues")}))
    if kind == "no_text_anywhere":
        text = _project_text(proj)
        return not any(v in text for v in vals), desc
    if kind == "ledger_count":
        rules = _rules(proj)
        n = sum(1 for r in rules if a.get("status") in (None, r.get("status")))
        op = a.get("op", "==")
        ok = {"==": n == a["n"], ">=": n >= a["n"], "<=": n <= a["n"]}[op]
        return ok, "{} (got {})".format(desc + " {} {}".format(op, a["n"]), n)
    return False, "unknown assert type " + kind


def plugin_metrics(proj: str) -> dict:
    path = os.path.join(proj, ".claude", "nsit", "metrics.jsonl")
    recs = []
    try:
        with open(path, encoding="utf-8") as fh:
            recs = [json.loads(line) for line in fh if line.strip()]
    except (OSError, ValueError):
        pass
    if not recs:
        return {"hook_calls": 0}
    ms = sorted(r["ms"] for r in recs)
    return {"hook_calls": len(recs), "hook_ms_p95": ms[int(0.95 * (len(ms) - 1))],
            "stop_blocks": sum(1 for r in recs if r.get("blocked")),
            "denies": sum(1 for r in recs if r.get("denied")),
            "holds": sum(1 for r in recs if r.get("held")),
            "guarded": sum(1 for r in recs if r.get("guarded")),
            "max_injected_tokens": max(r["injected_tokens"] for r in recs),
            "total_injected_tokens": sum(r["injected_tokens"] for r in recs)}


def run_try(sc: dict, i: int, args, claude_cmd: list) -> dict:
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    proj = make_project(sc, args.lab, "{}-{}-t{}".format(stamp, os.getpid(), i))
    result = {"try": i, "project": proj, "sessions": [], "asserts": [], "passed": True}
    try:
        run_setup(sc, proj)
        for n, sess in enumerate(sc.get("sessions", []), 1):
            if sess.get("before"):
                run_setup(sc, proj, sess["before"])
            prev = result["sessions"][-1].get("session_id", "") if (sess.get("resume") and result["sessions"]) else ""
            out = run_session(claude_cmd, sess["prompt"], proj, args.model, args.timeout, prev, not args.no_plugin)
            out["asserts"] = []
            if not out["ok"]:
                result["passed"] = False
                out["asserts"].append((False, "session finished without error: " + out.get("error", "")[:300]))
            for a in sess.get("asserts", []):
                ok, desc = check(a, proj, out.get("result", ""), out.get("session_id", ""))
                if usage_limited(desc) and a.get("type") == "judge":
                    raise UsageLimit(desc[-300:])
                out["asserts"].append((ok, desc))
                result["passed"] &= ok
            result["sessions"].append(out)
        for a in sc.get("asserts", []):
            ok, desc = check(a, proj)
            if usage_limited(desc) and a.get("type") == "judge":
                raise UsageLimit(desc[-300:])
            result["asserts"].append((ok, desc))
            result["passed"] &= ok
    except UsageLimit:
        result["passed"] = False
        result["usage_limit"] = True
        _save_result(proj, result)
        raise
    except Exception as exc:  # setup error etc.
        result["passed"] = False
        result["error"] = "{}: {}".format(type(exc).__name__, exc)
    result["metrics"] = plugin_metrics(proj)
    for key, flag in (("denies", "expect_denies"), ("holds", "expect_holds"), ("guarded", "expect_denies")):
        if result["metrics"].get(key) and not sc.get(flag):
            result["passed"] = False
            result["asserts"].append((False, "no plugin {} in a scenario that does not set {} (got {})".format(
                key, flag, result["metrics"][key])))
    _save_result(proj, result)
    return result


def _save_result(proj: str, result: dict) -> None:
    with open(os.path.join(proj, ".nsit-harness-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)


def print_try(r: dict) -> None:
    print("  try {}: {}  ({})".format(r["try"], "PASS" if r["passed"] else "FAIL", r["project"]))
    if r.get("error"):
        print("    error: " + r["error"])
    for n, s in enumerate(r["sessions"], 1):
        print("    session {}: {}s, {} turns, in {} / out {} tokens, ${:.4f}".format(
            n, s.get("wall_s"), s.get("num_turns"), s.get("input_tokens", 0), s.get("output_tokens", 0),
            s.get("cost_usd") or 0.0))
        for ok, desc in s["asserts"]:
            print("      {} {}".format("ok  " if ok else "FAIL", desc))
        if not all(ok for ok, _ in s["asserts"]):
            print("      output: " + (s.get("result") or "")[:400].replace("\n", " | "))
    for ok, desc in r["asserts"]:
        print("    {} {}".format("ok  " if ok else "FAIL", desc))
    print("    plugin: " + json.dumps(r["metrics"]))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("scenario", nargs="?")
    ap.add_argument("--tries", type=int, default=1)
    ap.add_argument("--model", default=os.environ.get("NSIT_MODEL", "haiku"))
    ap.add_argument("--claude", default=os.environ.get("NSIT_CLAUDE", "claude"),
                    help="claude command (a stub for self-tests)")
    ap.add_argument("--lab", default=os.environ.get("NSIT_LAB", DEFAULT_LAB))
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--keep", action="store_true", help="keep lab projects even when they pass")
    ap.add_argument("--no-plugin", action="store_true", help="baseline: run the sessions without the plugin")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args(argv)
    if args.list or not args.scenario:
        for name in sorted(os.listdir(os.path.join(TESTS, "scenarios"))):
            print(os.path.splitext(name)[0])
        return 0
    sc = load_scenario(args.scenario)
    os.makedirs(args.lab, exist_ok=True)
    claude_cmd = args.claude.split()
    print("scenario {} x{} (model {})".format(sc["name"], args.tries, args.model))
    results = []
    for i in range(1, args.tries + 1):
        try:
            r = run_try(sc, i, args, claude_cmd)
        except UsageLimit as exc:
            cost = sum(s.get("cost_usd") or 0 for r in results for s in r["sessions"])
            print("USAGE LIMIT in try {}: stopped (no retry, no wait). {} of {} tries done, ${:.4f} spent. {}".format(
                i, len(results), args.tries, cost, str(exc).replace("\n", " ")[:200]))
            return 4
        print_try(r)
        results.append(r)
        if r["passed"] and not args.keep:
            shutil.rmtree(r["project"], ignore_errors=True)
    passed = sum(1 for r in results if r["passed"])
    cost = sum(s.get("cost_usd") or 0 for r in results for s in r["sessions"])
    print("RESULT {}: {}/{} passed, total ${:.4f}".format(sc["name"], passed, len(results), cost))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
