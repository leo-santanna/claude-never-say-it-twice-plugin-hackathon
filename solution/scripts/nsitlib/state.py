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
            day, phrase = detect.decided_date(clean, util.today())
            sess.update({"signal_at": now, "quote": quote, "sentences": sents, "nagged": False, "kind": kind,
                         "strength": detect.signal_strength(prompt), "relayed": detect.relayed_names(clean), "joint": detect.joint_names(clean),
                         "decided": day, "decided_phrase": phrase})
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
    if who.lower().startswith("learned"):
        return sid, lesson_evidence(sess, statement)  # a lesson's source is the failure and the fix, never the user's message
    if statement and len(sents) > 1:
        from .ledger import keywords
        want = keywords(statement)
        from .detect import _REASON  # tie: the sentence that carries the reason
        best = max(sents, key=lambda x: (len(want & keywords(x)), _REASON.search(x) is not None))
        if want & keywords(best):
            quote = best
    return sid, quote


def lesson_evidence(sess: dict, statement: str = "") -> str:
    """The evidence for a lesson: the matched failure and fix, else the latest failed command or missing tool seen
    in the session (both recorded only from a real failure signal), else the command that worked with the failure side
    marked as not observed, else '' (the person's request is not evidence, and nothing is invented)."""
    if sess.get("lesson_quote"):
        return sess["lesson_quote"]
    fails, miss = sess.get("failures") or [], sess.get("missing") or []
    if fails:
        return "`{}` failed ({})".format(fails[-1]["cmd"][:80], fails[-1].get("err", "")[:80])
    if miss:
        m = miss[-1]
        return "`{}` is not available here (`{}`: {})".format(m["tool"], m.get("probe", ""), m.get("evidence", "")[:60])
    worked = sess.get("worked") or []
    if worked:
        good = worked[-1]
        if statement:
            from .ledger import keywords
            want = keywords(statement)
            best = max(reversed(worked), key=lambda c: len(want & keywords(c)))
            good = best if want & keywords(best) else good
        return "failure not observed; `{}` worked".format(good[:100])
    return ""


def is_user_words(root: str, session: str, text: str) -> bool:
    """The text is (part of) the person's latest flagged message in that session."""
    sess = load(root)["sessions"].get(session) or {}
    t = " ".join((text or "").split()).strip(" \"'")
    return bool(t) and any(t in " ".join((x or "").split()) for x in [sess.get("quote", "")] + (sess.get("sentences") or []))


def session_info(root: str, session: str) -> dict:
    """What the session's latest flagged message said about who decided and when (for the source fields)."""
    if not session:
        return {}
    sess = load(root)["sessions"].get(session) or {}
    return {k: sess.get(k) for k in ("relayed", "joint", "decided", "decided_phrase", "sentences") if sess.get(k)}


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


def seen_violations(root: str, key: str, turn: str = "") -> int:
    """Violations actually observed by the hooks in other turns (reports via `enforce --violated` excluded)."""
    rec = (load(root).get("violations") or {}).get(key) or {}
    return len([x for x in rec.get("turns", []) if x != (turn or "?") and not str(x).startswith("reported:")])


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


MAX_STALE_KEYS = 300


def _stale_key(f: dict) -> str:
    import hashlib
    where = f.get("where", "").rsplit(":", 1)[0] if f.get("where", "").startswith(("CLAUDE", ".claude")) else f.get("where", "")
    raw = "\x00".join([where, " ".join((f.get("line") or "").split()), f.get("token", ""), f.get("problem", ""),
                        f.get("fix", "")])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def take_new_stale(root: str, findings: list) -> list:
    """Stale findings not raised before. A line is raised at most once until the line itself or what it points at
    changes (the key covers the file, line text, token, problem and proposed fix). Persisted in the project."""
    if not findings:
        return []
    with util.locked(root):
        data = load(root)
        raised = data.setdefault("stale_raised", {})
        new = [f for f in findings if _stale_key(f) not in raised]
        if new:
            for f in new:
                raised[_stale_key(f)] = util.today()
            if len(raised) > MAX_STALE_KEYS:
                data["stale_raised"] = dict(sorted(raised.items(), key=lambda kv: kv[1])[-MAX_STALE_KEYS:])
            save(root, data)
    return new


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
