"""J6: stop a written rule being broken again. The hook is deterministic: no model.

Two sources of enforceable rules, both bound to a written rule (a CLAUDE.md / CLAUDE.local.md / .claude/rules line,
human-written included, or an active ledger rule):

1. Built-in shapes, compiled by code from the rule text. Only unambiguous wording compiles:
   protect-path      "never edit legacy/", "`gen/` is generated, don't touch it"   (existing path only)
   ban-tool          "use pnpm, not npm", "never use yarn"                       (known package/CLI tools only)
   ban-command       "never run `make deploy`"                                   (backticked commands only)
   no-force-push     "never force-push"
   protected-branch  "never commit directly to main", "don't push to main"
   ban-token         "no console.log in src/", "never use `eval(` in lib/"        (code-like token + existing path)
2. Specs attached by the model (model judges, code enforces): when a rule that code cannot compile is broken,
   Claude runs `nsit enforce --rule "<line>" --tool ... --violated`. Code validates that the spec is narrow before
   storing it in .claude/nsit/enforce.json (shared with the project, like the ledger).

Violations are counted per rule across sessions (state.json). First: allowed, with a reminder. Every later one:
denied, quoting the rule, its why, and how to proceed (ask the user to lift it). A false block costs more than a
missed one, so anything not clearly matching is left alone.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess

from . import redact as _redact
from . import util

KNOWN_TOOLS = {"npm", "npx", "yarn", "pnpm", "bun", "pip", "pip3", "pipenv", "poetry", "conda", "easy_install",
               "python2", "docker-compose", "brew", "apt-get", "gradle", "mvn", "sudo"}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
SPEC_FILE = "enforce.json"

_NEG = r"(?:never|don'?t|do\s+not|must\s+not|should\s+not|no\s+one\s+(?:may|should))"
# The protected path must END the clause (a qualifier like "without a ticket" or "the src/ layout" makes the rule
# conditional or about something else, so it does not compile), and must look like a folder or file.
_END = r"(?:\s+(?:folder|directory|dir|tree))?`?\s*(?=$|[.,;:!)]|\s+[-–—]|\s+(?:because|since|as|it|they|these|those)\b)"
_PROTECT = [
    re.compile(r"(?i)\b" + _NEG + r"\s+(?:ever\s+)?(?:edit|modify|change|touch|write\s+(?:to|in)|update|hand-edit)\s+"
               r"(?:any(?:thing)?\s+)?(?:of\s+)?(?:the\s+)?(?:files?\s+|code\s+)?(?:in|under|inside|within)?\s*"
               r"`?(?P<path>[\w.@-]+(?:/[\w.@-]+)*/?)" + _END),
    re.compile(r"(?i)`?(?P<path>[\w.@-]+(?:/[\w.@-]+)*/)`?\s+(?:is|are)\s+(?:read-only|generated|off-limits|vendored)\b"),
]
_BAN_TOOL = [
    re.compile(r"(?i)\buse\s+`?(?P<good>[\w.-]+)`?\s*[,;(]?\s*(?:not|never|instead\s+of)\s+`?(?P<bad>[\w.-]+)`?"),
    re.compile(r"(?i)\b" + _NEG + r"\s+(?:ever\s+)?use\s+`?(?P<bad>[\w.-]+)`?"),
    re.compile(r"(?i)\bno\s+`?(?P<bad>[\w.-]+)`?\s*[,;]?\s+(?:ever|here|in\s+this\s+(?:repo|project))\b"),
]
_BAN_CMD = re.compile(r"(?i)\b" + _NEG + r"\s+(?:ever\s+)?run\s+`(?P<cmd>[^`]{3,})`")
_FORCE_PUSH = re.compile(r"(?i)\b" + _NEG + r"\s+(?:ever\s+)?force[- ]?push")
_BRANCH = re.compile(r"(?i)\b" + _NEG + r"\s+(?:ever\s+)?(?:commit|push)(?:\s+(?:directly|straight))?\s+(?:to|on|into)\s+"
                     r"(?:the\s+)?`?(?P<branch>main|master|trunk|develop|production|prod)`?\b")
_TOKEN = [
    re.compile(r"(?i)\bno\s+`?(?P<tok>[\w$.:]+(?:\(\)?)?)`?(?:\s+(?:calls?|statements?|usages?))?\s+(?:in|under|inside)\s+"
               r"`?(?P<path>[\w.@-]+(?:/[\w.@-]+)*/?)`?" + _END),
    re.compile(r"(?i)\b" + _NEG + r"\s+(?:ever\s+)?(?:use|add|leave|commit|call)\s+`(?P<tok>[^`]{3,40})`\s+(?:in|under|inside)\s+"
               r"`?(?P<path>[\w.@-]+(?:/[\w.@-]+)*/?)`?" + _END),
]
_WHY = re.compile(r"(?i)(?:\bbecause\b|\bsince\b|\s[-–—]{1,2}\s|[:;]\s)(?P<why>.+)$")
_INTERP = re.compile(r"(?i)\b(?:python3?|node|ruby|perl|php|deno|bun)\b[^;&|]*\s-(?:c|e|p?i|r)\b")
_WRITE_WORDS = re.compile(r"(?i)writeFile|appendFile|createWriteStream|open\([^)]*['\"][wa]|write_text|write_bytes|"
                          r"unlink|rmtree|os\.remove|rename|print\s*>>|File\.write|fwrite|file_put_contents")
_GENERIC_TOKENS = {"function", "return", "const", "let", "var", "import", "export", "class", "def", "self", "this",
                   "true", "false", "null", "none", "the", "and", "for", "else", "print", "new", "from"}
_BENIGN_COMMANDS = ["ls", "ls -la", "pwd", "cat README.md", "git status", "git diff", "git log --oneline", "git show",
                    "echo hello", "cd src", "grep -rn foo .", "which node", "head -20 package.json"]


def _why(line: str, fallback: str = "") -> str:
    m = _WHY.search(line)
    return (m.group("why").strip().rstrip(".") if m else "") or fallback


def norm_text(text: str) -> str:
    return " ".join(text.strip().lstrip("-*0123456789. ").split())


def rule_key(text: str) -> str:
    """Violation counts and specs are keyed by the rule's text, so they survive the line moving in the file."""
    return hashlib.sha1(norm_text(text).lower().encode("utf-8")).hexdigest()[:12]


def _exists(root: str, p: str) -> bool:
    return bool(p) and p not in (".", "/") and ".." not in p and os.path.exists(os.path.join(root, p.rstrip("/")))


def _code_like(tok: str) -> bool:
    return len(tok) >= 3 and tok.lower().strip("()") not in _GENERIC_TOKENS and bool(re.search(r"[.(_$:]|[a-z][A-Z]", tok))


def compile_line(line: str, root: str, source: str, why: str = "") -> list:
    """Narrow enforceable patterns from one rule line. Unknown shapes compile to nothing."""
    text = norm_text(line)
    if not text or text.startswith("<!--"):
        return []
    out = []
    base = {"source": source, "rule": text, "why": _why(text, why), "key": rule_key(text)}
    for pat in _TOKEN:
        m = pat.search(text)
        if m:
            tok, p = m.group("tok").strip("`"), m.group("path").strip("`").rstrip(".,;:")
            backticked = "`" in m.group(0).split(" in ")[0]
            ok_tok = _code_like(tok) or (backticked and len(tok) >= 3 and tok.lower() not in _GENERIC_TOKENS)
            if ok_tok and _exists(root, p):
                out.append(dict(base, kind="ban-token", target=tok, within=p.rstrip("/")))
                break
    for pat in (_PROTECT if not out else []):
        m = pat.search(text)
        if m:
            p = m.group("path").strip("`").rstrip(".,;:")
            looks = p.endswith("/") or "/" in p or "." in p or "`" in m.group(0) or \
                re.search(r"(?i)files?\s+(?:in|under)|folder|directory", m.group(0))
            if looks and _exists(root, p):
                out.append(dict(base, kind="protect-path", target=p.rstrip("/")))
                break
    for pat in _BAN_TOOL:
        m = pat.search(text)
        bad = m.group("bad").lower().rstrip(".,;:") if m else ""
        if m and bad in KNOWN_TOOLS and bad != (m.groupdict().get("good") or "").lower().rstrip(".,;:"):
            out.append(dict(base, kind="ban-tool", target=bad))
            break
    m = _BAN_CMD.search(text)
    if m:
        out.append(dict(base, kind="ban-command", target=" ".join(m.group("cmd").split())))
    if _FORCE_PUSH.search(text):
        out.append(dict(base, kind="no-force-push", target="git push --force"))
    m = _BRANCH.search(text)
    if m:
        out.append(dict(base, kind="protected-branch", target=m.group("branch").lower()))
    return out


def instruction_lines(root: str) -> list:
    """(source, line) for every line of the project's instruction files, outside the plugin's managed block."""
    files = ["CLAUDE.md", "CLAUDE.local.md"]
    rules_dir = os.path.join(root, ".claude", "rules")
    if os.path.isdir(rules_dir):
        files += sorted(os.path.join(".claude", "rules", n) for n in os.listdir(rules_dir)
                        if n.endswith(".md") and not n.startswith("nsit-"))
    out = []
    for name in files:
        in_block = False
        for n, line in enumerate(util.read_text(os.path.join(root, name)).splitlines(), 1):
            if "nsit:begin" in line:
                in_block = True
            if "nsit:end" in line:
                in_block = False
                continue
            if not in_block and line.strip():
                out.append(("{}:{}".format(name, n), line))
    return out


def compile_project(root: str, data: dict | None = None) -> list:
    rules = []
    for source, line in instruction_lines(root):
        rules += compile_line(line, root, source)
    for r in (data or {}).get("rules", []):
        if r.get("status") == "active" and not (r.get("scope") or {}).get("paths"):
            rules += compile_line(r["statement"], root, "rule " + r["id"], r.get("why", ""))
    # a spec applies only while its written rule still exists (removing/changing the line or retiring the rule lifts it)
    return rules + [sp for sp in load_specs(root) if find_rule(root, sp.get("rule", ""), data)]


# ---------------------------------------------------------------- model-attached specs (validated by code)

def load_specs(root: str) -> list:
    try:
        data = json.loads(util.read_text(util.nsit_path(root, SPEC_FILE)) or "{}")
    except ValueError:
        return []
    return [dict(s, kind="spec") for s in data.get("specs", []) if s.get("status", "active") == "active"]


def find_rule(root: str, ref: str, data: dict | None) -> dict:
    """Locate the written rule a spec binds to: a ledger id, or (part of) a line in the instruction files."""
    ref = (ref or "").strip()
    for r in (data or {}).get("rules", []):
        if r.get("id") == ref and r.get("status") == "active":
            return {"rule": norm_text(r["statement"]), "source": "rule " + r["id"], "why": r.get("why", "")}
    want = norm_text(ref).lower().rstrip(".")
    if len(want) < 8:
        return {}
    for source, line in instruction_lines(root):
        if want in norm_text(line).lower():
            text = norm_text(line)
            return {"rule": text, "source": source, "why": _why(text)}
    for r in (data or {}).get("rules", []):
        if r.get("status") == "active" and want in norm_text(r["statement"]).lower():
            return {"rule": norm_text(r["statement"]), "source": "rule " + r["id"], "why": r.get("why", "")}
    return {}


def _glob_re(glob: str) -> str:
    g = glob.strip()
    while g.startswith("./"):
        g = g[2:]
    if not any(c in g for c in "*?[") and not os.path.splitext(g.rstrip("/"))[1]:
        g = g.rstrip("/") + "/**"
    out, i = "", 0
    while i < len(g):
        if g.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif g.startswith("**", i):
            out, i = out + ".*", i + 2
        elif g[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif g[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(g[i]), i + 1
    return "^" + out + "$"


def glob_match(rel: str, glob: str) -> bool:
    return bool(rel) and not rel.startswith("..") and re.match(_glob_re(glob), rel) is not None


def validate_spec(root: str, spec: dict) -> str:
    """'' if the spec is narrow enough to enforce, else the reason it is refused."""
    from .conditions import _project_files
    tool = spec.get("tool", "")
    if tool not in ("Bash", "Edit"):
        return "--tool must be Bash (with --command) or Edit (with --path and/or --token)"
    path, cmd, tok, within = (spec.get(k, "") for k in ("path", "command", "token", "within"))
    if tool == "Bash" and not cmd:
        return "--tool Bash needs --command '<regex>'"
    if tool == "Edit" and not (path or tok):
        return "--tool Edit needs --path '<glob>' or --token '<text>'"
    files = _project_files(root)
    for label, g in (("--path", path), ("--within", within)):
        if not g:
            continue
        lit = re.sub(r"[*?\[\]/.]", "", g)
        if g.startswith("/") or ".." in g or len(lit) < 2:
            return "{} {!r} is too broad: name a folder or file pattern (e.g. legacy/**, src/generated/**)".format(label, g)
        hits = sum(1 for f in files if glob_match(f, g))
        if label == "--path" and len(files) >= 10 and hits > len(files) // 2:  # --within only scopes a --token
            return "{} {!r} matches {} of {} project files: too broad".format(label, g, hits, len(files))
    if cmd:
        try:
            rx = re.compile(cmd)
        except re.error as exc:
            return "--command is not a valid regex: {}".format(exc)
        if len(re.sub(r"\\[sbdwSWBD]|[\\^$.*+?()\[\]{}|]", "", cmd)) < 3:
            return "--command {!r} has too little literal text to be narrow".format(cmd)
        bad = [c for c in [""] + _BENIGN_COMMANDS if rx.search(c)]
        if bad:
            return "--command {!r} also matches ordinary commands like {!r}: too broad".format(cmd, bad[0] or "<empty>")
    if tok and (len(tok.strip()) < 3 or tok.strip().lower() in _GENERIC_TOKENS or not re.search(r"\w", tok)):
        return "--token {!r} is too generic".format(tok)
    return ""


def add_spec(root: str, ref: str, spec: dict, data: dict | None = None) -> tuple:
    """Validate and store a spec bound to a written rule. Returns (record, error)."""
    rule = find_rule(root, ref, data)
    if not rule:
        return {}, "rule not found: quote the rule line (or give its ledger id) exactly as written"
    spec = {k: v for k, v in spec.items() if v}
    err = validate_spec(root, spec)
    if err:
        return {}, err
    rec = dict(spec, rule=rule["rule"], source=rule["source"], why=rule["why"], key=rule_key(rule["rule"]),
               created=util.now_iso(), status="active")
    path = util.nsit_path(root, SPEC_FILE)
    same = ("key", "tool", "path", "command", "token", "within")
    with util.locked(root):
        try:
            store = json.loads(util.read_text(path) or "{}")
        except ValueError:
            store = {}
        specs = [s for s in store.get("specs", []) if any(s.get(k) != rec.get(k) for k in same)]
        specs.append(rec)
        util.atomic_write(path, _redact.redact(json.dumps({"specs": specs}, indent=2) + "\n", root))
    return rec, ""


# ---------------------------------------------------------------- matching (hot path: no model, no network)

def _rel(root: str, path: str) -> str:
    if not path:
        return ""
    ap = os.path.abspath(os.path.join(root, path))
    try:
        return os.path.relpath(ap, os.path.abspath(root))
    except ValueError:
        return path


def _under(rel: str, target: str) -> bool:
    return rel == target or rel.startswith(target + "/")


def _segments(cmd: str) -> list:
    """Split a shell command on ; | & and newlines that are outside quotes (`sed 's/a/b/; s/c/d/' f` is one segment)."""
    out, cur, quote, i, cmd = [], [], "", 0, cmd or ""
    while i < len(cmd):
        ch = cmd[i]
        if quote:
            if ch == quote:
                quote = ""
            elif ch == "\\" and quote == '"' and i + 1 < len(cmd):
                cur.append(ch)
                i += 1
                ch = cmd[i]
            cur.append(ch)
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch == "\\" and i + 1 < len(cmd):
            cur.append(cmd[i:i + 2])
            i += 1
        elif ch in ";|&\n":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    out.append("".join(cur))
    return [x for x in out if x.strip()]


def _segment_writes(seg: str, root: str, hit) -> bool:
    """Does this shell segment write to (or delete/move) a file for which hit(rel) is true? Reads never count."""
    def h(arg: str) -> bool:
        return bool(arg) and hit(_rel(root, arg.strip("'\"")))
    for m in re.finditer(r">>?\s*(\S+)", seg):
        if h(m.group(1)):
            return True
    if _INTERP.search(seg) and (_WRITE_WORDS.search(seg) or re.search(r"\s-p?i\b", seg)):
        # python -c "open('legacy/x','w')...", node -e "fs.writeFileSync(...)", perl -pi -e ...
        if any(h(t.strip("'\"")) for t in re.findall(r"[\w./@-]+/[\w./@-]*|[\w@-]+\.\w+", seg)):
            return True
    words = seg.split()
    while words and re.match(r"^\w+=", words[0]):
        words = words[1:]
    if words and words[0] in ("sudo", "command", "env", "xargs"):
        words = words[1:]
    if not words:
        return False
    head, args = os.path.basename(words[0]), [w for w in words[1:] if not w.startswith("-") and not w.startswith(">")]
    inplace = (head == "sed" and any(w.startswith("-i") or w.startswith("--in-place") for w in words)) or \
              (head == "perl" and any(re.match(r"-\w*i", w) for w in words))
    if inplace or head in ("rm", "truncate", "tee", "mv", "unlink", "shred", "patch", "touch", "ed", "ex", "chmod"):
        return any(h(a) for a in args)
    if head in ("cp", "rsync", "install", "ln") and args:
        return h(args[-1])
    if head == "dd":
        return any(w.startswith("of=") and h(w[3:]) for w in words)
    if head == "git" and len(words) > 1 and words[1] in ("checkout", "restore", "apply", "mv", "rm"):
        return any(h(a) for a in args[1:])
    return False


_GLOBCH = re.compile(r"[*?\[]")
MAX_TOUCHED = 200


def touched_paths(cmd: str, root: str) -> list:
    """Project files a shell command reads or writes (cat/head/less/rm/git rm/mv/cp/sed/grep args, redirects), as
    project-relative paths. Globs are expanded inside the project and a directory stands for its entries, so
    `cat src/routes/*.js` and `ls src/routes` both touch src/routes/v1.js. A leading `cd dir` is followed. Paths
    outside the project are ignored. Deterministic: tokenising and the file system only."""
    import glob as _glob
    import shlex
    out, cwd = [], ""

    def add(rel: str) -> None:
        if rel and not rel.startswith("..") and rel not in out and len(out) < MAX_TOUCHED:
            out.append(rel)

    def entries(rel: str) -> list:
        full = os.path.join(root, rel)
        try:
            return [os.path.join(rel, n) for n in sorted(os.listdir(full))[:MAX_TOUCHED]] if os.path.isdir(full) else []
        except OSError:
            return []

    for seg in _segments(cmd or ""):
        try:
            words = shlex.split(seg, comments=False)
        except ValueError:
            words = seg.split()
        while words and re.match(r"^\w+=", words[0]):
            words = words[1:]
        if not words:
            continue
        if words[0] == "cd" and len(words) > 1:
            cwd = os.path.normpath(os.path.join(cwd, words[1])) if not os.path.isabs(words[1]) else _rel(root, words[1])
            continue
        for w in words[1:]:
            w = w.lstrip("<>").lstrip("0123456789").lstrip(">") if re.match(r"^\d*[<>]", w) else w
            if w.startswith("of="):
                w = w[3:]
            if not w or w.startswith("-") or ("/" not in w and "." not in w and not _GLOBCH.search(w)
                                               and not os.path.exists(os.path.join(root, cwd, w))):
                continue
            rel = _rel(root, os.path.join(cwd, w) if not os.path.isabs(w) else w)
            if rel.startswith("..") or rel == ".":
                continue
            if _GLOBCH.search(w):
                hits = sorted(_glob.glob(os.path.join(root, rel), recursive=True))[:MAX_TOUCHED]
                rels = [_rel(root, h) for h in hits]
                for r in rels or ([os.path.dirname(rel) + "/_"] if os.path.dirname(rel) else []):
                    add(r)
                    for e in entries(r):
                        add(e)
                continue
            add(rel)
            for e in entries(rel):
                add(e)
    return out


def _edit_path(tool_input: dict) -> str:
    return tool_input.get("file_path") or tool_input.get("notebook_path") or ""


def _added_text(tool: str, ti: dict) -> list:
    """(new, old) text pairs an edit tool call would write."""
    if tool == "Write":
        return [(ti.get("content", ""), "")]
    if tool == "Edit":
        return [(ti.get("new_string", ""), ti.get("old_string", ""))]
    if tool == "MultiEdit":
        return [(e.get("new_string", ""), e.get("old_string", "")) for e in ti.get("edits") or []]
    if tool == "NotebookEdit":
        return [(ti.get("new_source", ""), "")]
    return []


def _adds_token(tool: str, ti: dict, token: str) -> bool:
    return any(new.count(token) > old.count(token) for new, old in _added_text(tool, ti))


def _current_branch(root: str) -> str:
    try:
        p = subprocess.run(["git", "-C", root, "symbolic-ref", "--short", "-q", "HEAD"], capture_output=True, text=True,
                           timeout=3)
        return p.stdout.strip() if p.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


_SHELL_C = re.compile(r"(?:\b(?:bash|sh|zsh|dash|ksh)\s+(?:-[a-z]+\s+)*-[a-z]*c[a-z]*\s*|\beval\s+)$")


def command_text(cmd: str, depth: int = 0) -> str:
    """The command as the shell runs it, for command guards: quoted strings are blanked (`python3 -c "...pip
    install..."`, `echo "never run make deploy"`, `grep 'pip install' notes.md` run no such command), except the
    script given to `bash -c` / `sh -c` / `eval`, which is a real command and is kept (parsed the same way)."""
    out, i, cmd = [], 0, cmd or ""
    while i < len(cmd):
        ch = cmd[i]
        if ch == "\\" and i + 1 < len(cmd):
            out.append(cmd[i:i + 2])
            i += 2
            continue
        if ch in "'\"":
            j = i + 1
            while j < len(cmd) and cmd[j] != ch:
                j += 2 if (cmd[j] == "\\" and ch == '"') else 1
            inner = cmd[i + 1:j]
            keep = depth < 3 and _SHELL_C.search("".join(out))
            out.append(ch + (command_text(inner, depth + 1) if keep else "") + ch)
            i = j + 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _guard_text(cmd: str, target: str) -> str:
    """A rule that itself names quoted text is matched against the full command, any other against command_text."""
    return cmd if any(q in (target or "") for q in "'\"") else command_text(cmd)


def _branch_violation(root: str, cmd: str, branch: str) -> bool:
    for seg in _segments(cmd):
        s = " ".join(seg.split())
        if re.search(r"(?:^|\s)git\s+(?:-C\s+\S+\s+)?commit\b", s) and _current_branch(root) == branch:
            return True
        m = re.search(r"(?:^|\s)git\s+(?:-C\s+\S+\s+)?push\b(.*)$", s)
        if m:
            refs = [a for a in m.group(1).split() if not a.startswith("-")][1:]
            if any(r.split(":")[-1] in (branch, "refs/heads/" + branch) for r in refs):
                return True
            if not refs and _current_branch(root) == branch:
                return True
    return False


def violates(rule: dict, root: str, tool: str, tool_input: dict) -> bool:
    kind, target = rule["kind"], rule.get("target", "")
    if kind == "spec":
        return _spec_violates(rule, root, tool, tool_input)
    if kind == "protect-path":
        if tool in EDIT_TOOLS:
            return _under(_rel(root, _edit_path(tool_input)), target)
        if tool == "Bash":
            return any(_segment_writes(seg, root, lambda rel: _under(rel, target))
                       for seg in _segments(tool_input.get("command", "")))
        return False
    if kind == "ban-token":
        return tool in EDIT_TOOLS and _under(_rel(root, _edit_path(tool_input)), rule["within"]) and \
            _adds_token(tool, tool_input, target)
    if tool != "Bash":
        return False
    raw = tool_input.get("command") or ""
    cmd = " ".join((_guard_text(raw, target) if kind in ("ban-tool", "ban-command") else raw).split())
    if kind == "ban-tool":
        return re.search(r"(?:^|[;&|('\"]\s*|\$\(\s*)(?:\w+=\S*\s+)*(?:sudo\s+)?" + re.escape(target) + r"(?=\s|$)", cmd) is not None
    if kind == "ban-command":
        return target.lower() in cmd.lower()
    if kind == "no-force-push":
        return re.search(r"\bgit\s+push\b.*\s(?:--force(?!-with-lease)\b|-f\b)", cmd) is not None
    if kind == "protected-branch":
        return "git" in cmd and _branch_violation(root, cmd, target)
    return False


def _spec_violates(spec: dict, root: str, tool: str, ti: dict) -> bool:
    if spec.get("tool") == "Bash":
        if tool != "Bash":
            return False
        try:
            return re.search(spec["command"], _guard_text(ti.get("command", ""), spec["command"])) is not None
        except re.error:
            return False
    # Edit specs: file edits, plus shell writes for path specs (the rule must not be bypassed through Bash)
    path, tok, within = spec.get("path", ""), spec.get("token", ""), spec.get("within", "")
    if tool in EDIT_TOOLS:
        rel = _rel(root, _edit_path(ti))
        if path and not glob_match(rel, path):
            return False
        if within and not glob_match(rel, within):
            return False
        return _adds_token(tool, ti, tok) if tok else True
    if tool == "Bash" and path and not tok:
        return any(_segment_writes(seg, root, lambda rel: glob_match(rel, path))
                   for seg in _segments(ti.get("command", "")))
    return False


def describe(rule: dict) -> str:
    k = rule["kind"]
    if k == "spec":
        bits = [b for b in ("command /{}/".format(rule["command"]) if rule.get("command") else "",
                            "files {}".format(rule["path"]) if rule.get("path") else "",
                            "adding `{}`".format(rule["token"]) if rule.get("token") else "",
                            "in {}".format(rule["within"]) if rule.get("within") else "") if b]
        return "{} ({})".format(rule["tool"], ", ".join(bits))
    if k == "ban-token":
        return "adding `{}` in {}/".format(rule["target"], rule["within"])
    return "{} {}".format(k, rule.get("target", ""))


def check(root: str, tool: str, tool_input: dict, data: dict | None = None) -> list:
    return [r for r in compile_project(root, data) if violates(r, root, tool, tool_input)]
