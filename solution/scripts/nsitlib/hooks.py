"""Hook dispatcher. Deterministic Python only: no model calls on any hook in this module.

Contract: read the hook JSON from stdin, print at most one JSON object, always exit 0 unless a
hook deliberately blocks. Any internal error is swallowed (logged) so the user's session never breaks.
"""
from __future__ import annotations

import json
import os
import sys
import time

from . import util

SESSION_START_TOKENS = 800
EVENT_TOKENS = 400


def _emit(event: str, context: str, budget: int) -> dict:
    if not context:
        return {}
    return {"hookSpecificOutput": {"hookEventName": event,
                                   "additionalContext": util.cap_text(context, budget)}}


def session_start(payload: dict, root: str) -> dict:
    """Keep rendered files in sync with the ledger. Because Claude Code does not reload CLAUDE.md
    after a hook edits it, anything that changed now is also injected directly (capped)."""
    from . import ledger, render  # lazy: keep the no-ledger path cheap

    if not os.path.exists(ledger.ledger_path(root)):
        return {}
    data = ledger.load(root)
    changed = render.render(root, data)
    if "CLAUDE.md" not in changed:
        return {}
    globals_ = [r for r in ledger.active(data) if ledger.is_global(r)]
    if not globals_:
        return {}
    text = "never-say-it-twice: project rules updated since CLAUDE.md was loaded:\n"
    text += "\n".join(render.rule_line(r) for r in globals_)
    return _emit("SessionStart", text, SESSION_START_TOKENS)


HANDLERS = {
    "SessionStart": session_start,
}


def _metrics(root: str, event: str, ms: float, out: dict) -> None:
    if os.environ.get("NSIT_METRICS") != "1":
        return
    ctx = ((out or {}).get("hookSpecificOutput") or {}).get("additionalContext", "")
    rec = {"t": util.now_iso(), "event": event, "ms": round(ms, 2),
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
