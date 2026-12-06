"""J4: learn from what went wrong. Deterministic, no model.

A Bash command fails (PostToolUseFailure) -> remember it with a short, redacted error.
A related command then succeeds (PostToolUse) -> ask Claude to record how the project really works
("run X, not Y, because <error>"), and arm the Stop backstop once so the lesson is not lost.
User corrections ("no, the tests need DB_URL set") go through the normal decision capture.
"""
from __future__ import annotations

import re

from . import redact as _redact
from . import state as _state
from . import util

MAX_FAILURES = 5
ERR_CHARS = 160
_TRIVIAL = re.compile(r"^\s*(?:ls|cat|head|tail|grep|rg|find|echo|printf|cd|pwd|which|type|wc|file|stat|sort|uniq|"
                      r"git\s+(?:status|log|diff|show|branch)|sed\s+-n|true|false|clear|env|printenv|for\b|do\b|done\b|"
                      r"while\b|if\b|then\b|else\b|fi\b|\[|test\s+-|exit\b|\w+=\S*\s*$)")
_INTENT = {"test", "tests", "spec", "build", "lint", "start", "dev", "serve", "server", "migrate", "migration", "deploy",
           "install", "check", "format", "fmt", "typecheck", "compile", "run", "bundle", "seed", "e2e", "integration",
           "unit"}
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")


_FAILED = re.compile(r"(?im)^\s*(?:npm\s+ERR!|error:|fatal:|traceback\b|\w*error:\s|.*\b(?:ECONNREFUSED|command not found|"
                     r"no such file or directory)\b|.*\b(?:exit(?:\s+code|\s+status)?\s*[=:]?\s*[1-9]\d*)\s*$|.*\b[1-9]\d*\s+failed\b|"
                     r"(?:FAIL|FAILED)\b)")


def looks_failed(output: str) -> bool:
    """A command whose exit status was hidden (`cmd; echo $?`, `|| true`) but whose output shows it failed."""
    return bool(output) and _FAILED.search(output[-4000:]) is not None


def _segs(cmd: str) -> list:
    from .enforce import _segments
    return [x.strip() for x in _segments(cmd)]


def _core(cmd: str) -> str:
    """The command without read-only/navigation segments: `cat README.md && npm test | tail` -> `npm test`."""
    return " ".join(x for x in _segs(cmd) if not _TRIVIAL.search(x))


def _trivial(cmd: str) -> bool:
    """Only read-only/navigation segments (`cat x && ls`); `cat package.json && npm test` is not trivial."""
    return bool(_segs(cmd)) and not _core(cmd)


def _words(cmd: str) -> set:
    out = set()
    for t in _TOKEN.findall(cmd.lower()):
        out.update(p for p in re.split(r"[_-]", t) if p)
    return out


def _head(cmd: str) -> str:
    parts = [p for p in re.split(r"\s+", cmd.strip()) if p and "=" not in p.split("/")[0]]
    return parts[0] if parts else ""


def clip(text: str, n: int) -> str:
    """Shorten at a word boundary without leaving an unclosed bracket or backtick."""
    text = " ".join((text or "").split())
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0]
    for o, c in (("(", ")"), ("[", "]")):
        while cut.count(o) > cut.count(c) and o in cut:
            cut = cut[:cut.rindex(o)].rstrip()
    if cut.count("`") % 2:
        cut = cut[:cut.rindex("`")].rstrip()
    return cut + "..."


def clean_command(cmd: str) -> str:
    """The command as a person would type it: drop output plumbing like `2>&1`, `| tail -50`, `; echo $?`."""
    c = " ".join((cmd or "").split())
    c = re.split(r"\s*(?:;|&&)\s*echo\b", c)[0]
    c = re.sub(r"\s*\|\|\s*true\s*$", "", c)
    c = re.sub(r"\s*\|\s*(?:tail|head|cat|less)\b[^|;&]*$", "", c)
    c = re.sub(r"\s*\d?>&\d", "", c)
    return c.strip()


def related(failed: str, ok: str) -> bool:
    """Same tool, or the same intent word (test/build/lint/...), and not the very same command."""
    failed, ok = _core(failed), _core(ok)
    if not failed or not ok or " ".join(failed.split()) == " ".join(ok.split()):
        return False
    if _head(failed) and _head(failed) == _head(ok):
        return True
    return bool((_words(failed) & _words(ok)) & _INTENT)


def short_error(text: str, root: str) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    pick = next((ln for ln in lines if re.search(r"(?i)error|failed|not found|missing|refused|denied|cannot|no such", ln)),
                lines[0] if lines else "")
    pick = _redact.redact(pick, root)
    return pick if len(pick) <= ERR_CHARS else pick[: ERR_CHARS - 3] + "..."


def note_failure(root: str, session: str, command: str, error: str) -> None:
    if not command or _trivial(command):
        return
    with util.locked(root):
        data = _state.load(root)
        sess = data["sessions"].setdefault(session, {"seen": util.now_iso()})
        fails = sess.get("failures", [])
        fails.append({"cmd": _redact.redact(command, root)[:300], "err": short_error(error, root), "t": util.now_iso()})
        sess["failures"] = fails[-MAX_FAILURES:]
        _state.save(root, data)


def match_success(root: str, session: str, command: str) -> dict:
    """If this successful command resolves an earlier failure in the session, pop and return it, and arm the
    Stop backstop (strong signal) with the lesson as its quote."""
    if not command or _trivial(command):
        return {}
    data = _state.load(root)
    sess = data["sessions"].get(session) or {}
    fails = sess.get("failures") or []
    hit = next((f for f in reversed(fails) if related(f["cmd"], command)), None)
    if not hit:
        return {}
    with util.locked(root):
        data = _state.load(root)
        sess = data["sessions"].setdefault(session, {"seen": util.now_iso()})
        sess["failures"] = [f for f in sess.get("failures", []) if f["cmd"] != hit["cmd"]]
        lesson = "`{}` failed ({}); `{}` worked".format(clip(clean_command(hit["cmd"]), 80), clip(hit["err"], 80),
                                                        clip(clean_command(_redact.redact(command, root)), 80))
        sess["lesson_quote"] = lesson
        # a pending user correction ("No, the tests need DB_URL set") is the better source: keep its quote and state.
        # Any other pending instruction ("Do not edit the tests") is not the source of the lesson.
        user_pending = sess.get("signal_at") and sess.get("kind", "") == "correction" and \
            sess.get("strength") == "strong" and data.get("last_write", "") < sess["signal_at"]
        if user_pending:
            data["current_session"] = session
            _state.save(root, data)
            return hit
        sess.update({"signal_at": util.now_iso(), "strength": "strong", "nagged": False, "kind": "lesson",
                     "quote": lesson})
        data["current_session"] = session
        _state.save(root, data)
    return hit
