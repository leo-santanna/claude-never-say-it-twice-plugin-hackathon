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


_OWN = re.compile(r"nsit\.py\b|\$NSIT\b|(?:^|[;&|(]\s*)nsit\s+(?:add|skip|list|retire|edit|enforce|render|redact|hook)\b")


def own_command(cmd: str) -> bool:
    """The plugin's own CLI (nsit add/skip/list/...): never a failure, a lesson or a route."""
    return bool(_OWN.search(cmd or ""))


def _trivial(cmd: str) -> bool:
    """Only read-only/navigation segments (`cat x && ls`); `cat package.json && npm test` is not trivial.
    The plugin's own commands count as trivial: they are never failures, lessons or routes."""
    return own_command(cmd) or (bool(_segs(cmd)) and not _core(cmd))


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


def _plumbing(c: str) -> str:
    c = re.sub(r"\s*\|\|\s*true\s*$", "", c)
    c = re.sub(r"\s*\|\s*(?:tail|head|cat|less)\b[^|;&]*$", "", c)
    c = re.sub(r"\s*\d?>&\d", "", c)
    return c.strip()


def clean_command(cmd: str) -> str:
    """The command as a person would type it: drop output plumbing (`2>&1`, `| tail -50`, `; echo $?`) and
    read-only/navigation steps (`cat x; echo ---; npm test` -> `npm test`)."""
    c = re.sub(r"\s*\d?>&\d", "", " ".join((cmd or "").split()))
    try:
        segs = [_plumbing(x) for x in _segs(c)]
    except Exception:  # never let display cleanup break a hook
        segs = []
    core = [x for x in segs if x and not _TRIVIAL.search(x)]
    if core:
        return " && ".join(core)
    return _plumbing(re.split(r"\s*(?:;|&&)\s*echo\b", c)[0])


def related(failed: str, ok: str) -> bool:
    """Same tool, or the same intent word (test/build/lint/...), and not the very same command."""
    failed, ok = _core(failed), _core(ok)
    if not failed or not ok or " ".join(failed.split()) == " ".join(ok.split()):
        return False
    if _head(failed) and _head(failed) == _head(ok):
        return True
    return bool((_words(failed) & _words(ok)) & _INTENT)


_EXIT_LINE = re.compile(r"(?i)^\s*(?:exit code|exit status)\s*\d+\s*$")
_ERROR_LINE = re.compile(r"(?i)\berror\b|\w+Error\b|npm ERR!|\bfail(?:ed|ure|s|ing)?\b|\bfault\b|\bpanic\b|\bFAIL\b|not found|not installed|"
                         r"no such file|missing|refused|denied|cannot|can't|could not|couldn't|unable to|timed? ?out|"
                         r"traceback|fatal|unknown (?:command|option)|unrecognized|invalid|usage:|exception|abort")
_SEARCH = re.compile(r"^\s*(?:grep|egrep|fgrep|rg|ag|ack|find|fd|locate|ls)\b")


def _output_lines(text: str) -> list:
    """Non-empty output lines without Claude Code's bare 'Exit code N' header."""
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip() and not _EXIT_LINE.search(ln)]


def error_signal(text: str) -> str:
    """The first line of the output that reports an error, else '' (an exit status alone is not evidence: grep, rg
    and find exit non-zero when they simply find nothing)."""
    return next((ln for ln in _output_lines(text) if _ERROR_LINE.search(ln)
                 and not re.search(r"console\.\w+\(|\bthrow\b|\bcatch\b", ln)), "")


def short_error(text: str, root: str) -> str:
    lines = _output_lines(text)
    strong = r"^(?:\w*Error\b|npm ERR!|FAIL|fatal:|error:)|ECONNREFUSED|command not found|No such file|Traceback"
    pick = next((ln for ln in lines if re.search(strong, ln)), "") or \
        next((ln for ln in lines if re.search(r"(?i)error|failed|not found|missing|refused|denied|cannot|no such", ln)
              and not re.search(r"console\.\w+\(|\bthrow\b|\bcatch\b", ln)), lines[0] if lines else "")
    pick = _redact.redact(pick, root)
    return pick if len(pick) <= ERR_CHARS else pick[: ERR_CHARS - 3] + "..."


def note_failure(root: str, session: str, command: str, error: str) -> None:
    """Remember a failed command only with a real failure signal: an error in its output. A search that printed
    nothing, or a bare non-zero exit, is not evidence of how the project works."""
    if not command or _trivial(command) or not error_signal(error):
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


# ---------------------------------------------------------------- missing tool / replaced route (no failure needed)

_PROBE = re.compile(r"(?:^|[;&|(]\s*|\bthen\s+|\bdo\s+)(?:command\s+-v|which|type(?:\s+-[ptP])?|hash|whereis)\s+"
                    r"([A-Za-z0-9_.+-]+)")
_LOCAL_BIN = re.compile(r"(?:^|[;&|(]\s*)(?:ls|test\s+-[ex]|\[\s+-[ex])\s+(?:-\w+\s+)?(?:\./)?(?:node_modules/\.bin|"
                        r"\.?venv/bin|vendor/bin)/([\w.+-]+)")
_VERSION = re.compile(r"(?:^|[;&|(]\s*)([A-Za-z][A-Za-z0-9_.+-]*)\s+(?:--version|-V|version)\b")
_MISSING_OUT = [re.compile(x) for x in (
    r"(?im)command not found:\s*([\w.+-]+)",
    r"(?im)^(?:\S+:\s*)?(?:line \d+:\s*)?([\w.+-]+):\s*(?:command\s+)?not found",
    r"(?im)\bno ([\w.+-]+) in \(",
    r"(?im)\b([\w.+-]+)\s+(?:is\s+)?(?:not\s+(?:installed|available|found|on\s+(?:the\s+)?PATH)|missing|unavailable)\b")]
_NOT_TOOLS = {"it", "this", "that", "file", "command", "module", "package", "script", "the", "is", "which", "type",
              "bash", "zsh", "sh", "line", "error", "echo", "hash"}
_NO_ROUTE = re.compile(r"^\s*(?:(?:git|mkdir|cp|mv|rm|touch|chmod|ln|cd|export|source)\b|\.\s)")  # `. env.sh`, not `.venv/bin/x`


def probed_tools(command: str) -> list:
    out = []
    for m in list(_PROBE.finditer(command or "")) + list(_LOCAL_BIN.finditer(command or "")) + \
            list(_VERSION.finditer(command or "")):
        t = m.group(1)
        if t not in out and t.lower() not in _NOT_TOOLS:
            out.append(t)
    return out


def missing_tools(command: str, output: str, failed: bool) -> list:
    """Tools this command showed to be absent: 'command not found', 'X is not installed', or a presence probe
    (`command -v X`, `which X`, `X --version`) that failed or printed nothing for X."""
    command, output = command or "", output or ""
    found = []
    if not failed and not _pure_probe(command):
        return []  # a command that worked proves nothing missing by what it prints (a file it showed, a search hit)
    for m in (m for p in _MISSING_OUT for m in p.finditer(output[-4000:])):
        t = m.group(1)
        if t and t.lower() not in _NOT_TOOLS and re.search(r"(?<![\w.-])" + re.escape(t) + r"(?![\w-])", command):
            found.append(t)
    probes = probed_tools(command) if _pure_probe(command) else []  # in a compound command the exit may be a search's
    status = re.search(r"(?m)^\s*([0-9]{1,3})\s*$", output.strip().splitlines()[-1]) if output.strip() else None
    hidden_fail = bool(status and status.group(1) != "0" and re.search(r"echo\s+\$\?", command))
    if probes and (failed or hidden_fail):
        for t in probes:
            if not re.search(r"(?m)^\S*/" + re.escape(t) + r"\s*$|^" + re.escape(t) + r" is /", output) and \
                    not re.search(r"(?i)\b" + re.escape(t) + r"\b[^\n]{0,20}\bv?\d+\.\d+", output):
                found.append(t)
    return list(dict.fromkeys(found))


_PROBE_SEG = re.compile(r"^\s*(?:(?:command\s+-v|which|type(?:\s+-[ptP])?|hash|whereis)\s+\S|(?:ls|test\s+-[ex]|\[\s+-[ex])\s+"
                        r"(?:-\w+\s+)?(?:\./)?(?:node_modules/\.bin|\.?venv/bin|vendor/bin)/[\w.+-]+|[A-Za-z][\w.+-]*\s+(?:--version|-V|version)\b)")
_PROBE_GLUE = re.compile(r"^\s*(?:cd\b|echo\b|printf\b|true\b|:\s*$|$)")


def _pure_probe(command: str) -> bool:
    """Every segment is a presence probe (`command -v X`, `which X`, `X --version`, `ls .venv/bin/X`) or glue
    (`cd`, `echo $?`): only then does a failed exit or empty output say the probed tool is absent."""
    segs = _segs(command or "")
    return bool(segs) and all(_PROBE_SEG.search(s) or _PROBE_GLUE.search(s) for s in segs) and \
        any(_PROBE_SEG.search(s) for s in segs)


def _tool_evidence(tool: str, command: str, output: str) -> str:
    """The output line that shows the tool is absent, else what the failed probe did."""
    line = next((ln for ln in _output_lines(output) if re.search(r"(?<![\w.-])" + re.escape(tool) + r"(?![\w-])", ln)
                 and re.search(r"(?i)not found|not installed|no such file|not available|unavailable|missing|no \S+ in \(", ln)), "")
    return line[:ERR_CHARS] if line else "the probe failed and printed nothing"


def note_success(root: str, session: str, command: str) -> None:
    """Remember the last few working, non-trivial commands: the 'worked' side of a lesson with no observed failure."""
    if not command or _trivial(command):
        return
    with util.locked(root):
        data = _state.load(root)
        sess = data["sessions"].setdefault(session, {"seen": util.now_iso()})
        ok = [c for c in sess.get("worked", []) if c != command]
        sess["worked"] = (ok + [clip(clean_command(_redact.redact(command, root)), 120)])[-MAX_FAILURES:]
        _state.save(root, data)


def note_missing(root: str, session: str, command: str, output: str, failed: bool) -> list:
    """Remember tools found missing in this session (with the evidence). Returns the newly noted ones."""
    tools = [] if own_command(command) else missing_tools(command, output, failed)
    if not tools:
        return []
    with util.locked(root):
        data = _state.load(root)
        sess = data["sessions"].setdefault(session, {"seen": util.now_iso()})
        miss = sess.get("missing", [])
        known = {m["tool"] for m in miss}
        new = [t for t in tools if t not in known]
        for t in new:
            miss.append({"tool": t, "probe": clip(clean_command(_redact.redact(command, root)), 80),
                         "evidence": _redact.redact(_tool_evidence(t, command, output), root), "open": True})
        sess["missing"] = miss[-MAX_FAILURES:]
        if new:
            _state.save(root, data)
    return new


def match_route(root: str, session: str, command: str) -> dict:
    """After a tool was found missing, the next working command that does not use it is likely the route that
    replaced it: arm the lesson (Stop backstop) with the evidence as its quote. Returns the missing-tool record."""
    if not command or _trivial(command) or _NO_ROUTE.search(command) or probed_tools(command):
        return {}
    data = _state.load(root)
    sess = data["sessions"].get(session) or {}
    pend = [m for m in sess.get("missing") or [] if m.get("open")
            and not re.search(r"(?<![\w.-])" + re.escape(m["tool"]) + r"(?![\w-])", command)]
    if not pend:
        return {}
    hit = pend[-1]
    with util.locked(root):
        data = _state.load(root)
        sess = data["sessions"].setdefault(session, {"seen": util.now_iso()})
        for m in sess.get("missing", []):
            if m["tool"] == hit["tool"]:
                m["open"] = False
        good = clip(clean_command(_redact.redact(command, root)), 80)
        lesson = "`{}` is not available here (`{}`: {}); `{}` worked instead".format(
            hit["tool"], hit["probe"], clip(hit["evidence"], 60), good)
        sess["lesson_quote"] = lesson
        armed = sess.get("kind") == "lesson" and sess.get("signal_at") and data.get("last_write", "") < sess["signal_at"]
        if not armed:
            sess.update({"signal_at": util.now_iso(), "strength": "strong", "nagged": False, "kind": "lesson",
                         "quote": lesson})
        data["current_session"] = session
        _state.save(root, data)
    return dict(hit, good=good, lesson=lesson)
