"""Transient per-project state (not instructions, not committed): which session last saw a decision
signal, and when the ledger was last written. Lives at .claude/nsit/state.json (git-ignored).

Everything stored here passes through the redactor (it holds a prompt excerpt).
"""
from __future__ import annotations

import json
import os

from . import redact as _redact
from . import util

STATE_FILE = "state.json"
IGNORE_FILE = ".gitignore"
IGNORED = ("state.json", "snap.json", "metrics.jsonl", "errors.log", ".lock", ".nsit-*")
QUOTE_CHARS = 200
MAX_SESSIONS = 20


def _path(root: str) -> str:
    return util.nsit_path(root, STATE_FILE)


def ensure_gitignore(root: str) -> None:
    util.atomic_write(util.nsit_path(root, IGNORE_FILE),
                      "# never-say-it-twice runtime files (the ledger itself is meant to be committed)\n"
                      + "\n".join(IGNORED) + "\n")


def load(root: str) -> dict:
    try:
        data = json.loads(util.read_text(_path(root)) or "{}")
    except ValueError:
        data = {}
    data.setdefault("sessions", {})
    data.setdefault("last_write", "")
    data.setdefault("current_session", "")
    return data


def save(root: str, data: dict) -> None:
    sessions = data.get("sessions", {})
    if len(sessions) > MAX_SESSIONS:  # keep the newest only
        keep = sorted(sessions.items(), key=lambda kv: kv[1].get("seen", ""), reverse=True)[:MAX_SESSIONS]
        data["sessions"] = dict(keep)
    ensure_gitignore(root)
    util.atomic_write(_path(root), json.dumps(_redact.redact_obj(data, root), indent=1) + "\n")


def note_prompt(root: str, session: str, prompt: str, signal: bool) -> None:
    with util.locked(root):
        data = load(root)
        now = util.now_iso()
        data["current_session"] = session
        sess = data["sessions"].setdefault(session, {})
        sess["seen"] = now
        if signal:
            from . import detect
            clean = _redact.redact(prompt, root)
            sents, quote = detect.decision_units(clean, QUOTE_CHARS)
            sents = sents[:8]
            kind = "correction" if any(detect.is_correction(x) for x in detect._sentences(" ".join(clean.split()))) else ""
            sess.update({"signal_at": now, "quote": quote, "sentences": sents, "nagged": False, "kind": kind,
                         "strength": detect.signal_strength(prompt)})
        save(root, data)


def note_write(root: str) -> None:
    """Called after any ledger write or explicit skip: clears pending signals."""
    with util.locked(root):
        data = load(root)
        data["last_write"] = util.now_iso()
        save(root, data)


def pending(root: str, session: str) -> dict:
    """The session's signal if it is newer than the last ledger write and not yet nagged, else {}."""
    data = load(root)
    sess = data["sessions"].get(session) or {}
    if not sess.get("signal_at") or sess.get("nagged") or sess.get("strength", "strong") != "strong":
        return {}
    if data.get("last_write", "") >= sess["signal_at"]:
        return {}
    return sess


def mark_nagged(root: str, session: str) -> None:
    with util.locked(root):
        data = load(root)
        if session in data["sessions"]:
            data["sessions"][session]["nagged"] = True
            save(root, data)


def latest_quote(root: str, session: str = "", statement: str = "", who: str = "") -> tuple:
    """(session_id, quote) of the given session's latest signal (default: the session that last sent a
    flagged prompt), for filling source defaults. With several decisions in one message, the quote is the
    sentence that best matches the statement."""
    data = load(root)
    sid = session if session in data["sessions"] else (session or data.get("current_session", ""))
    sess = data["sessions"].get(sid) or {}
    quote, sents = sess.get("quote", ""), sess.get("sentences") or []
    if who.lower().startswith("learned") and sess.get("lesson_quote"):
        return sid, sess["lesson_quote"]  # a lesson's source is the failure and the fix, not the user's message
    if statement and len(sents) > 1:
        from .ledger import keywords
        want = keywords(statement)
        from .detect import _REASON  # tie: the sentence that carries the reason
        best = max(sents, key=lambda x: (len(want & keywords(x)), _REASON.search(x) is not None))
        if want & keywords(best):
            quote = best
    return sid, quote


def take_unshown(root: str, session: str, ids: list) -> list:
    """Return the ids not yet shown in this session and mark them shown (once per session per rule)."""
    if not ids:
        return []
    with util.locked(root):
        data = load(root)
        sess = data["sessions"].setdefault(session, {"seen": util.now_iso()})
        shown = set(sess.get("shown", []))
        new = [i for i in ids if i not in shown]
        if new:
            sess["shown"] = sorted(shown | set(new))
            save(root, data)
    return new


def count_violation(root: str, key: str, rule: dict, turn: str = "") -> tuple:
    """Record a violation of an enforced rule in this user turn (prompt_id). Returns (prior, first_in_turn): prior =
    how many OTHER turns (in any session) or reports already broke it. All attempts within one turn are one violation,
    so retries of the same request are not blocked; any later turn is."""
    with util.locked(root):
        data = load(root)
        v = data.setdefault("violations", {})
        rec = v.setdefault(key, {"count": 0, "rule": rule.get("rule", ""), "source": rule.get("source", "")})
        turns = rec.setdefault("turns", [])
        tid = turn or "?"
        first = tid not in turns
        if first:
            turns.append(tid)
            rec["turns"] = turns[-50:]
        rec["count"] = int(rec.get("count", 0)) + 1
        rec["last"] = util.now_iso()
        save(root, data)
    return len([x for x in turns if x != tid]), first


def mark_violated(root: str, key: str, rule: dict) -> int:
    """A broken rule reported by Claude or the user: the count becomes at least 1 (next violation is denied)."""
    with util.locked(root):
        data = load(root)
        v = data.setdefault("violations", {})
        rec = v.setdefault(key, {"count": 0, "rule": rule.get("rule", ""), "source": rule.get("source", "")})
        rec["count"] = max(1, int(rec.get("count", 0)))
        rec.setdefault("turns", []).append("reported:" + util.now_iso())
        rec["last"] = util.now_iso()
        save(root, data)
    return rec["count"]


def violation_counts(root: str) -> dict:
    return {k: v.get("count", 0) for k, v in (load(root).get("violations") or {}).items()}


def take_missed_lessons(root: str) -> list:
    """Lessons (failed command -> working command) flagged in earlier sessions but never recorded or skipped.
    Returned once, then marked as surfaced."""
    if not os.path.exists(util.nsit_path(root, "state.json")):
        return []
    with util.locked(root):
        data = load(root)
        out = []
        for sess in data["sessions"].values():
            if sess.get("kind") == "lesson" and sess.get("signal_at") and not sess.get("surfaced") and \
                    data.get("last_write", "") < sess["signal_at"]:
                out.append(sess.get("quote", ""))
                sess["surfaced"] = True
        if out:
            save(root, data)
    return [q for q in out if q][:3]
