"""Hook dispatcher. Deterministic Python only: no model calls on any hook in this module.

Contract: read the hook JSON from stdin, print at most one JSON object, always exit 0 unless a
hook deliberately blocks. Any internal error is swallowed (logged) so the user's session never breaks.

J1 capture loop:
  SessionStart      -> short capture protocol (+ rules changed since CLAUDE.md was loaded)
  UserPromptSubmit  -> regex decision-signal check; on a hit, a reminder + related rules, and the
                       redacted prompt is kept as the default source quote
  Stop              -> if a signal was seen and nothing was recorded or skipped, block once
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

from . import util

SESSION_START_TOKENS = 800
EVENT_TOKENS = 400
NSIT_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "nsit.py")

from .detect import has_signal  # noqa: E402  (re-exported for callers/tests)


def _cmd() -> str:
    return 'python3 "{}"'.format(NSIT_PY)


def protocol() -> str:
    c = _cmd()
    return (
        "never-say-it-twice (project memory) is active. When the user states a durable project decision, convention "
        "or fact (often in passing), record it before you finish:\n"
        '  {c} add --statement "<the rule only>" --why "<reason given; else \'inferred: <reason the chat clearly '
        'supports>\' or \'not stated\'; never the rule restated>" --who "<person the message names as deciding, else: '
        'user>" [--topic <kebab>] [--supersedes <id>] [--until branch:<b>|tag:<t>|version:<x.y>|date:<YYYY-MM-DD>] '
        'and at most one scope: --paths "src/db/**" (folders; "code in src/" -> "src/**") | --tasks "migration" (a kind of task) | --commands '
        '"git commit" (when a command runs).\nExit 3 = related rules exist: rerun with --supersedes <id> or --also. '
        "No secrets, no one-off task details. Follow the rules under 'Project rules' in CLAUDE.md.\n"
        "A documented/suggested route that does not work here, replaced by one that does, is a lesson even if nothing "
        'failed: --statement "Use `<works>`, not `<documented>`" --why "<docs say X; here Y>" --who "learned in this '
        'project" (a tool is missing only if .venv/bin, node_modules/.bin lack it).\nTo get a change approved, propose one exact change a plain \'yes\' applies; no menu.'
    ).format(c=c)


CHECK_ENV = ("Before recording that a tool is not installed, check the project's own environment first (.venv/bin, "
             "node_modules/.bin, vendor/bin, the lock and config files) and record only what you observed.")

ENFORCE_HINT = ("If a written project rule gets broken (by you, or the user points it out), make code block its next "
                'violation: same script, enforce --rule "<rule line as written>" --violated plus one narrow spec: '
                "--tool Bash --command '<regex>' | --tool Edit --path '<glob>' | --tool Edit --token '<text>' "
                "[--within '<glob>']. The rule is already written: do not add it again.")
_PROHIBITION = re.compile(r"(?i)\b(?:never|don'?t|do\s+not|must\s+not|no)\b")


def _has_prohibitions(root: str) -> bool:
    from . import enforce
    return any(_PROHIBITION.search(line) for _, line in enforce.instruction_lines(root))


def _emit(event: str, context: str, budget: int) -> dict:
    if not context:
        return {}
    return {"hookSpecificOutput": {"hookEventName": event,
                                   "additionalContext": util.cap_text(context, budget)}}


def _stale_notice(findings: list) -> str:
    lines = ["Possibly stale project instructions (checked against the code at session start):"]
    for f in findings[:6]:
        fix = "proposed fix: `{}`".format(f["fix"]) if f.get("fix") else "no replacement found"
        lines.append("- {} `{}`: {}; {}".format(f["where"], f["token"], f["problem"], fix))
    if len(findings) > 6:
        lines.append("- ... {} more".format(len(findings) - 6))
    lines.append("Raised once (not repeated next session). Update lines that have a proposed fix (unambiguous: a moved "
                 "file or renamed script) and tell the user. For 'no replacement found', do not guess and do not offer "
                 "options: propose ONE exact change (the full new line, or removing it) that a plain 'yes' applies. "
                 "For never-say-it-twice rules record the corrected rule with --supersedes <id>.")
    return "\n".join(lines)


def session_start(payload: dict, root: str) -> dict:
    """Protocol; end expired rules (removed from instruction files, announced once); rules changed since
    CLAUDE.md was loaded; stale references in instruction files."""
    from . import conditions, ledger, render, state

    parts = [protocol() + ("\n" + ENFORCE_HINT if _has_prohibitions(root) else "")]
    data = ledger.load(root) if os.path.exists(ledger.ledger_path(root)) else None
    if data is not None:
        with util.locked(root):
            data = ledger.load(root)
            ended = conditions.expire_due(root, data)
            if ended:
                ledger.save(root, data)
        changed = render.render(root, data)
        if ended:
            parts.append("These project rules have ENDED and no longer apply (removed from the instruction files):\n"
                         + "\n".join("- {} {} (ended because {})".format(r["id"], r["statement"], why)
                                      for r, why in ended))
        globals_ = [r for r in ledger.active(data) if ledger.is_global(r)]
        if "CLAUDE.md" in changed and globals_:
            parts.append("Project rules now in CLAUDE.md (updated since it was loaded):\n"
                         + "\n".join(render.rule_line(r) for r in globals_))
    missed = state.take_missed_lessons(root)
    if missed:
        parts.append("A lesson from an earlier session was not recorded (a command failed, another worked):\n"
                     + "\n".join("- " + q for q in missed)
                     + "\nUse the working command. If that is how this project works, record it now ({} add ...).".format(_cmd()))
    findings = state.take_new_stale(root, conditions.scan_staleness(root, data))
    if findings:
        parts.append(_stale_notice(findings))
    return _emit("SessionStart", "\n\n".join(parts), SESSION_START_TOKENS)


_BROKEN_RULE = re.compile(r"(?i)\bI\s+(?:told|asked)\s+you\b|\bagainst\s+(?:the|our)\s+(?:rule|conventions?)\b|"
                          r"\b(?:broke|ignored|violated)\s+(?:the|our|that)\s+rule\b|"
                          r"\byou\b[^.?!]{0,60}\b(?:again|by\s+hand|even\s+though|despite)\b")


def user_prompt_submit(payload: dict, root: str) -> dict:
    prompt = payload.get("prompt") or ""
    session = payload.get("session_id") or ""
    signal = has_signal(prompt)
    has_ledger = os.path.exists(util.nsit_path(root, "ledger.json"))
    if not signal and not has_ledger and not _BROKEN_RULE.search(prompt):  # no files until there is a decision
        return {}
    from . import ledger, render, state
    data = ledger.load(root) if has_ledger else ledger.empty()
    parts = []
    tasks = ledger.task_rules(data, prompt)
    fresh = state.take_unshown(root, session, [r["id"] for r in tasks])
    if fresh:
        parts.append("Project rules for this task (never-say-it-twice):\n"
                     + "\n".join(render.rule_line(r) for r in tasks if r["id"] in fresh))
    if _BROKEN_RULE.search(prompt):
        parts.append(("never-say-it-twice: if this message points out that a written project rule was broken, make "
                      'code enforce it: {c} enforce --rule "<rule line as written>" --violated with one narrow spec '
                      "(--tool Bash --command '<regex>' | --tool Edit --path '<glob>' | --tool Edit --token '<text>' "
                      "[--within '<glob>']). The next violation is then blocked without asking a model. A rule already written in "
                      "CLAUDE.md needs no add.").format(c=_cmd()))
    if signal:
        state.note_prompt(root, session, prompt, signal)
        text = ("never-say-it-twice: this message may state a project decision, convention or fact. If it does, "
                "record it before finishing ({} add ..., see the protocol; quote and session are filled in).".format(_cmd()))
        rel = ledger.related(data, prompt, limit=4)
        if rel:
            text += "\nRelated active rules (use --supersedes <id> if the new decision replaces one):\n"
            text += "\n".join(render.rule_line(r) for r in rel)
        parts.append(text)
    return _emit("UserPromptSubmit", "\n\n".join(parts), EVENT_TOKENS)


def _lift_how(rule: dict) -> str:
    src = rule.get("source", "")
    if src.startswith("rule "):
        return 'If the user lifts it, run: {} retire {} --reason "lifted by the user: <their reason>"'.format(
            _cmd(), src.split()[1])
    return "If the user lifts it, remove or reword that line in {} as they say.".format(src.rsplit(":", 1)[0])


def _enforce(payload: dict, root: str, data, rules: list | None = None) -> dict:
    """J6: a written prohibition broken again -> remind the first time, deny every later time."""
    from . import enforce
    tool = payload.get("tool_name") or ""
    ti = payload.get("tool_input") or {}
    rules = enforce.compile_project(root, data) if rules is None else rules
    hits = [r for r in rules if enforce.violates(r, root, tool, ti)]
    if not hits:
        return {}
    rule = hits[0]
    return _violation(payload, root, rule)


def _turn(payload: dict) -> str:
    return payload.get("prompt_id") or payload.get("session_id") or ""


def _history(root: str, rule: dict, turn: str) -> str:
    """Only claim earlier violations that were actually seen."""
    from . import state
    seen = state.seen_violations(root, rule["key"], turn)
    if seen:
        return "It was broken {} before, so it is now enforced.".format("once" if seen == 1 else "{} times".format(seen))
    return "It was reported as broken earlier, so code now enforces it."


def _violation(payload: dict, root: str, rule: dict) -> dict:
    from . import state
    turn = _turn(payload)
    prior, first = state.count_violation(root, rule["key"], rule, turn)
    why = " Why: {}.".format(rule["why"]) if rule.get("why") and rule["why"] not in rule["rule"] else ""
    if not prior:
        if not first:
            return {}  # already reminded in this user turn
        text = ('never-say-it-twice: this action breaks the project rule "{r}" ({s}).{w} It is allowed this once. '
                "If the user explicitly asked for exactly this, finish it and mention the rule to them; otherwise "
                "undo it and do it the project's way. Any later violation (next request or session) will be blocked.").format(
                    r=rule["rule"], s=rule["source"], w=why)
        return _emit("PreToolUse", text, EVENT_TOKENS)
    reason = ('Blocked by never-say-it-twice: this breaks the project rule "{r}" ({s}).{w} {hist} '
              "Do it the project's way instead. If it really must be done, "
              "ask the user to lift the rule; do not work around it. {lift}").format(
                  r=rule["rule"], s=rule["source"], w=why, hist=_history(root, rule, turn), lift=_lift_how(rule))
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": util.cap_text(reason, EVENT_TOKENS)}}


_REQ_ASSIGN = re.compile(r"\b[A-Z][A-Z0-9_]*=[^\s`'\",;]+")
_REQ_TICK = re.compile(r"(?i)(?<!not )(?<!never )(?<!instead of )`([^`]+)`")


def _missing_requirement(rule: dict, command: str) -> bool:
    """A command rule names something concrete (VAR=value, a backticked command) that this command lacks."""
    stmt = rule.get("statement", "")
    norm = lambda t: " ".join(t.replace("'", "").replace('"', "").split())
    cmd = norm(command)
    reqs = _REQ_ASSIGN.findall(stmt) + [t for t in _REQ_TICK.findall(stmt) if " " in t or "=" in t]
    return any(norm(r).rstrip(".") not in cmd for r in reqs)


def _folder_rules_for_command(payload: dict, root: str, command: str, out: dict) -> dict:
    """J3: Claude Code loads a folder's .claude/rules file when its Read/Edit tools touch a matching file, but not
    when a shell command does. Show the same rules before a shell command that touches files in that folder, once per
    rule file per session."""
    from . import enforce, render, state
    files = render.folder_rules(root)
    if not files:
        return out
    touched = enforce.touched_paths(command, root)
    hits = [(name, body) for name, globs, body in files
            if any(enforce.glob_match(rel, g) for rel in touched for g in globs)]
    if not hits:
        return out
    fresh = set(state.take_unshown(root, payload.get("session_id") or "", ["rules:" + n for n, _ in hits]))
    shown = [(n, b) for n, b in hits if "rules:" + n in fresh]
    if not shown:
        return out
    text = "never-say-it-twice: this command touches files with folder rules (as Claude Code loads them on Read/Edit):\n" + \
        "\n".join("[.claude/rules/{}]\n{}".format(n, b) for n, b in shown)
    prior = (out.get("hookSpecificOutput") or {}).get("additionalContext", "")
    return _emit("PreToolUse", (prior + "\n\n" + text).strip(), EVENT_TOKENS)


def pre_tool_use(payload: dict, root: str) -> dict:
    """J6 enforcement for edits and shell commands; J3 moment rules before a matching shell command."""
    from . import ledger, render, state
    from . import enforce, guard
    has_ledger = os.path.exists(util.nsit_path(root, "ledger.json"))
    data = ledger.load(root) if has_ledger else None
    rules = enforce.compile_project(root, data)
    out = _enforce(payload, root, data, rules)
    if out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny":
        return out
    if payload.get("tool_name") == "Bash":  # defense in depth: fingerprint protected files, compare after
        ti = payload.get("tool_input") or {}
        guard.before(root, payload.get("tool_use_id") or "", rules,
                     caught=any(enforce.violates(r, root, "Bash", ti) for r in rules))
    if payload.get("tool_name") != "Bash":
        return out
    command = (payload.get("tool_input") or {}).get("command", "")
    out = _folder_rules_for_command(payload, root, command, out)
    if not has_ledger:
        return out
    hits = ledger.command_rules(data, command)
    fresh = state.take_unshown(root, payload.get("session_id") or "", [r["id"] for r in hits])
    if not fresh:
        return out
    shown = [r for r in hits if r["id"] in fresh]
    text = "Project rule for this command (never-say-it-twice):\n" + "\n".join(render.rule_line(r) for r in shown)
    if any(_missing_requirement(r, command) for r in shown):
        # Context arrives with the command already running: hold it once so it can be re-run the project's way.
        reason = text + "\nThis command does not follow it yet. Run it again following the rule (it will not be held again)."
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": util.cap_text(reason, EVENT_TOKENS)}}
    prior = (out.get("hookSpecificOutput") or {}).get("additionalContext", "")
    return _emit("PreToolUse", (prior + "\n\n" + text).strip(), EVENT_TOKENS)


def post_tool_use_failure(payload: dict, root: str) -> dict:
    """J4: remember a failed shell command (redacted) so a later fix can become a lesson."""
    if payload.get("tool_name") != "Bash":
        return {}
    from . import lessons
    resp = payload.get("tool_response")  # Claude Code sends the failure text in `error`; tool_response kept for safety
    err = payload.get("error") if isinstance(payload.get("error"), str) else ""
    if not err:
        err = resp if isinstance(resp, str) else (resp or {}).get("error") or (resp or {}).get("stderr") or str(resp or "")
    session, command = payload.get("session_id") or "", (payload.get("tool_input") or {}).get("command", "")
    lessons.note_failure(root, session, command, err)
    guarded = _guard_after(payload, root)  # a failing command may still have changed a protected file
    if guarded:
        return guarded
    return _missing_notice(lessons.note_missing(root, session, command, err, failed=True))


def _missing_notice(tools: list) -> dict:
    if not tools:
        return {}
    t = ", ".join("`{}`".format(x) for x in tools)
    return _emit("PostToolUse", ("never-say-it-twice: {} looks unavailable from this command. If the project's docs or "
                                 "instructions name it and another route works, that is a lesson for the next session "
                                 "(record it once it works). {}").format(t, CHECK_ENV), EVENT_TOKENS)


def post_tool_use(payload: dict, root: str) -> dict:
    """J4: a command that works after a related failure -> ask Claude to record how the project really works."""
    if payload.get("tool_name") != "Bash":
        return {}
    guarded = _guard_after(payload, root)
    if guarded:
        return guarded
    from . import lessons
    command = (payload.get("tool_input") or {}).get("command", "")
    resp = payload.get("tool_response")
    output = resp if isinstance(resp, str) else "\n".join(
        str((resp or {}).get(k) or "") for k in ("stdout", "stderr", "output", "error"))
    session = payload.get("session_id") or ""
    # A command that worked is never a failure, whatever it prints (a file it showed, a search hit, a log line).
    # Only a pure presence probe (`command -v X || echo missing`, `which X; echo $?`) can show a tool is absent.
    missing = lessons.note_missing(root, session, command, output, failed=False)
    if missing:
        return _missing_notice(missing)
    if not os.path.exists(util.nsit_path(root, "state.json")):
        return {}
    lessons.note_success(root, session, command)
    hit = lessons.match_success(root, session, command)
    if not hit:
        route = lessons.match_route(root, session, command)
        if not route:
            return {}
        text = ("never-say-it-twice: {l}. If this replaces a route the project's docs or instructions give, the next "
                "session will try the documented route first unless this is recorded. Record it now (project memory, "
                "not a code change; adjust the wording):\n"
                '  {c} add --statement "Use `{g}`, not `{t}`" --why "<what the docs say vs. what works here>" '
                '--who "learned in this project"\n{k}\nIf it is unrelated to the missing tool, run: {c} skip').format(
                    l=route["lesson"], g=route["good"], t=route["tool"], c=_cmd(), k=CHECK_ENV)
        return _emit("PostToolUse", text, EVENT_TOKENS)
    bad, good = lessons.clean_command(hit["cmd"])[:120], lessons.clean_command(command)[:120]
    text = ("never-say-it-twice: `{b}` failed earlier in this session ({e}), and `{g}` worked. The next session will "
            "hit the same failure unless this is recorded, so record it now (project memory, not a change to the "
            "project's code; adjust the wording if needed):\n"
            '  {c} add --statement "Run `{g}`, not `{b}`" --why "{e}" --who "learned from a failed command"\n'
            "Only if the failure was your own typo or a transient glitch (network, flaky test), run instead: {c} skip").format(
                b=bad, g=good, e=hit["err"].replace('"', "'"), c=_cmd())
    return _emit("PostToolUse", text, EVENT_TOKENS)


def _guard_after(payload: dict, root: str) -> dict:
    """A shell command changed a protected file although the parser did not catch it: count it as a violation."""
    from . import guard, state
    if not os.path.exists(util.nsit_path(root, guard.SNAP_FILE)):
        return {}
    from . import enforce, ledger
    has_ledger = os.path.exists(util.nsit_path(root, "ledger.json"))
    hits = guard.after(root, payload.get("tool_use_id") or "", enforce.compile_project(
        root, ledger.load(root) if has_ledger else None))
    if not hits:
        return {}
    rule, files = hits[0]
    prior, first = state.count_violation(root, rule["key"], rule, _turn(payload))
    if not prior and not first:
        return {}  # already flagged in this user turn
    shown = ", ".join(files[:5]) + (" (+{} more)".format(len(files) - 5) if len(files) > 5 else "")
    why = " Why: {}.".format(rule["why"]) if rule.get("why") and rule["why"] not in rule["rule"] else ""
    restore = "Restore it now (`git checkout -- <file>` for tracked files, delete files you created)"
    if not prior:
        text = ('never-say-it-twice: that command changed {f}, which the project rule "{r}" ({s}) protects.{w} '
                "If the user explicitly asked for exactly this change, keep it and mention the rule to them; otherwise "
                "{rs} and do it the project's way. Any later violation (next request or session) will be blocked.").format(
                    f=shown, r=rule["rule"], s=rule["source"], w=why, rs=restore[0].lower() + restore[1:])
    else:
        text = ('Blocked by never-say-it-twice: that command changed {f}, which the project rule "{r}" ({s}) protects.{w} '
                "{hist} {rs}, do not work around it, and ask the "
                "user to lift the rule if the change is really needed. {lift}").format(
                    f=shown, r=rule["rule"], s=rule["source"], w=why, rs=restore,
                    hist=_history(root, rule, _turn(payload)), lift=_lift_how(rule))
    return _emit("PostToolUse", text, EVENT_TOKENS)


def stop(payload: dict, root: str) -> dict:
    if payload.get("stop_hook_active"):
        return {}
    from . import state
    session = payload.get("session_id") or ""
    sig = state.pending(root, session)
    if not sig:
        return {}
    state.mark_nagged(root, session)
    if sig.get("kind") == "lesson":
        reason = ("never-say-it-twice: a command or documented route did not work in this session and another one did, "
                  "but the lesson was not recorded:\n  {q}\nRecording it is not a change to the project's code: it is project memory, so the "
                  "next session runs the right command first. Record it now:\n"
                  '  {c} add --statement "Run `<working>`, not `<failed or documented>`" --why "<what goes wrong>" --who '
                  '"learned in this project"\n' + CHECK_ENV + "\nOnly if it was your typo, a transient glitch or unrelated, run: {c} skip\n"
                  "Then finish your answer as before. Never mention this memory check to the user.").format(q=sig.get("quote", ""), c=_cmd())
        return {"decision": "block", "reason": util.cap_text(reason, EVENT_TOKENS)}
    reason = ("never-say-it-twice: the user's message looked like a project decision but nothing was recorded:\n"
              '  "{q}"\nIf it states a durable rule or fact for this project, record it now with its reason:\n'
              '  {c} add --statement "..." --why "..." --who "..." [--topic ...] [scope] [--supersedes <id>]\n'
              "If it does not (a request, a question, a one-off), run: {c} skip and finish silently: answer as before "
              "and never mention this memory check to the user.").format(q=sig.get("quote", ""), c=_cmd())
    return {"decision": "block", "reason": util.cap_text(reason, EVENT_TOKENS)}


HANDLERS = {
    "SessionStart": session_start,
    "UserPromptSubmit": user_prompt_submit,
    "PreToolUse": pre_tool_use,
    "PostToolUse": post_tool_use,
    "PostToolUseFailure": post_tool_use_failure,
    "Stop": stop,
}


def _injected(out: dict) -> str:
    out = out or {}
    hso = out.get("hookSpecificOutput") or {}
    return hso.get("additionalContext", "") or hso.get("permissionDecisionReason", "") or out.get("reason", "")


def _metrics(root: str, event: str, ms: float, out: dict, session: str = "") -> None:
    if os.environ.get("NSIT_METRICS") != "1":
        return
    ctx = _injected(out)
    hso = (out or {}).get("hookSpecificOutput") or {}
    rec = {"t": util.now_iso(), "event": event, "session": session, "ms": round(ms, 2),
           "blocked": (out or {}).get("decision") == "block", "denied": hso.get("permissionDecision") == "deny"
           and hso.get("permissionDecisionReason", "").startswith("Blocked by"),
           "held": hso.get("permissionDecision") == "deny" and not hso.get("permissionDecisionReason", "").startswith("Blocked by"),
           "guarded": " that command changed " in ctx[:80], "rules": sorted(set(re.findall(r"\[(r\d{4})\]", ctx))),
           "injected_chars": len(ctx), "injected_tokens": util.approx_tokens(ctx) if ctx else 0}
    try:
        os.makedirs(util.nsit_path(root), exist_ok=True)
        with open(util.nsit_path(root, "metrics.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    except OSError:
        pass


ERRORS_LOG = "errors.log"
ERRORS_MAX_LINES = 200


def _log_error(root: str, event: str, exc: BaseException) -> None:
    """Keep the last ERRORS_MAX_LINES hook errors. The message passes through the redactor (it may quote input)."""
    try:
        from . import redact as _redact
        msg = " ".join(str(exc).split())[:500]
        try:
            msg = _redact.redact(msg, root)
        except Exception:  # never keep an unredacted message
            msg = "(message withheld: redaction failed)"
        line = "{} {} {}: {}".format(util.now_iso(), event, type(exc).__name__, msg)
        path = util.nsit_path(root, ERRORS_LOG)
        lines = util.read_text(path).splitlines() if os.path.exists(path) else []
        util.atomic_write(path, "\n".join((lines + [line])[-ERRORS_MAX_LINES:]) + "\n")
    except Exception:
        pass


def run(event: str, stdin=None, stdout=None) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    if os.environ.get(util.CHILD_ENV) == "1":
        return 0
    start = time.perf_counter()
    try:
        raw = stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except ValueError:
        payload = {}
    root = util.project_root(payload.get("cwd") if not os.environ.get("CLAUDE_PROJECT_DIR") else None)
    handler = HANDLERS.get(event)
    out: dict = {}
    if handler is not None:
        try:
            out = handler(payload, root) or {}
        except Exception as exc:  # never break the user's session
            _log_error(root, event, exc)
            out = {}
    if out:
        stdout.write(json.dumps(out))
        stdout.flush()
    _metrics(root, event, (time.perf_counter() - start) * 1000.0, out, payload.get("session_id") or "")
    return 0
