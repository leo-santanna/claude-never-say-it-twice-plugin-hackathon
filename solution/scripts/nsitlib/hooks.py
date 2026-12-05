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

# Phrases that usually mark a durable decision, convention or correction (English).
SIGNAL = re.compile(r"""(?ix)
    \bfrom\s+now\s+on\b | \bgoing\s+forward\b | \bfrom\s+here\s+on\b | \bfrom\s+today\b |
    \bwe\s+(?:have\s+)?(?:agreed|decided|settled|chose|switched|moved|standardi[sz]ed)\b |
    \b(?:\w+\s+)?(?:agreed|decided)\s+(?:that|to|on)\b |
    \b(?:always|never)\b | \bdo\s*n[o']?t\s+(?:ever\s+)?(?:use|add|call|run|touch|commit|push|write|put|edit)\b |
    \bstop\s+(?:using|doing|adding)\b | \binstead\s+of\b | \brather\s+than\b |
    \bno\s+(?:more|longer)\b | \bnot\s+anymore\b | \banymore\b |
    \bmake\s+sure\s+(?:to|that|we|you)\b | \bplease\s+remember\b | \bremember\s+(?:that|to)\b |
    \b(?:the\s+)?rule\s+is\b | \bconvention\b | \bpolicy\b | \bprefer\b |
    \buntil\b | \bmust(?:\s+not)?\b | \bonly\s+use\b | \bwe\s+use\b | \bwe\s+don'?t\b
""")


def has_signal(prompt: str) -> bool:
    return bool(prompt) and SIGNAL.search(prompt) is not None


def _cmd() -> str:
    return 'python3 "{}"'.format(NSIT_PY)


def protocol() -> str:
    c = _cmd()
    return (
        "never-say-it-twice (project memory) is active. When the user states a durable project decision, "
        "convention or correction (often in passing), record it before you finish, with the reason they gave:\n"
        '  {c} add --statement "<the rule only, imperative>" --why "<the reason given>" --who "<the person the '
        'message names as deciding/asking, else exactly: user>" [--topic <short-kebab-topic>] [--paths "<glob,glob>" '
        'only if it applies to some folders] [--supersedes <id> if it replaces a rule]\n'
        "Exit 3 = related rules exist: rerun with --supersedes <id> if the new rule replaces them, or --also if both "
        "apply. Do not record secrets, one-off task details or things already in CLAUDE.md. "
        "Rules listed in CLAUDE.md under 'Project rules' carry why/source: follow them."
    ).format(c=c)


def _emit(event: str, context: str, budget: int) -> dict:
    if not context:
        return {}
    return {"hookSpecificOutput": {"hookEventName": event,
                                   "additionalContext": util.cap_text(context, budget)}}


def session_start(payload: dict, root: str) -> dict:
    """Capture protocol, plus rules changed since CLAUDE.md was loaded (Claude Code does not reload
    CLAUDE.md after a hook edits it, so those are injected directly)."""
    from . import ledger, render

    parts = [protocol()]
    if os.path.exists(ledger.ledger_path(root)):
        data = ledger.load(root)
        changed = render.render(root, data)
        globals_ = [r for r in ledger.active(data) if ledger.is_global(r)]
        if "CLAUDE.md" in changed and globals_:
            parts.append("Project rules updated since CLAUDE.md was loaded:\n"
                         + "\n".join(render.rule_line(r) for r in globals_))
    return _emit("SessionStart", "\n\n".join(parts), SESSION_START_TOKENS)


def user_prompt_submit(payload: dict, root: str) -> dict:
    prompt = payload.get("prompt") or ""
    signal = has_signal(prompt)
    if not signal:  # nothing written for ordinary prompts: no files appear until there is a decision
        return {}
    from . import state
    state.note_prompt(root, payload.get("session_id") or "", prompt, signal)
    from . import ledger, render
    text = ("never-say-it-twice: this message may state a project decision or convention. If it does, record "
            "it before finishing ({} add ..., see the protocol; quote and session are filled in automatically).".format(_cmd()))
    if os.path.exists(ledger.ledger_path(root)):
        rel = ledger.related(ledger.load(root), prompt, limit=4)
        if rel:
            text += "\nRelated active rules (use --supersedes <id> if the new decision replaces one):\n"
            text += "\n".join(render.rule_line(r) for r in rel)
    return _emit("UserPromptSubmit", text, EVENT_TOKENS)


def stop(payload: dict, root: str) -> dict:
    if payload.get("stop_hook_active"):
        return {}
    from . import state
    session = payload.get("session_id") or ""
    sig = state.pending(root, session)
    if not sig:
        return {}
    state.mark_nagged(root, session)
    reason = ("never-say-it-twice: the user's message looked like a project decision but nothing was recorded:\n"
              '  "{q}"\nIf it states a durable rule for this project, record it now with its reason:\n'
              '  {c} add --statement "..." --why "..." --who "..." [--topic ...] [--paths ...] [--supersedes <id>]\n'
              "If it does not, run: {c} skip\nThen finish your answer as before.").format(q=sig.get("quote", ""), c=_cmd())
    return {"decision": "block", "reason": util.cap_text(reason, EVENT_TOKENS)}


HANDLERS = {
    "SessionStart": session_start,
    "UserPromptSubmit": user_prompt_submit,
    "Stop": stop,
}


def _injected(out: dict) -> str:
    out = out or {}
    return ((out.get("hookSpecificOutput") or {}).get("additionalContext", "")) or out.get("reason", "")


def _metrics(root: str, event: str, ms: float, out: dict) -> None:
    if os.environ.get("NSIT_METRICS") != "1":
        return
    ctx = _injected(out)
    rec = {"t": util.now_iso(), "event": event, "ms": round(ms, 2), "blocked": (out or {}).get("decision") == "block",
           "injected_chars": len(ctx), "injected_tokens": util.approx_tokens(ctx) if ctx else 0}
    try:
        os.makedirs(util.nsit_path(root), exist_ok=True)
        with open(util.nsit_path(root, "metrics.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    except OSError:
        pass


def _log_error(root: str, event: str, exc: BaseException) -> None:
    try:
        os.makedirs(util.nsit_path(root), exist_ok=True)
        with open(util.nsit_path(root, "errors.log"), "a", encoding="utf-8") as fh:
            fh.write("{} {} {}: {}\n".format(util.now_iso(), event, type(exc).__name__, exc))
    except OSError:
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
    _metrics(root, event, (time.perf_counter() - start) * 1000.0, out)
    return 0
