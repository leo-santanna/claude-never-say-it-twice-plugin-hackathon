"""Rule ledger: the single source of truth, stored in the project at .claude/nsit/ledger.json.

Every rule carries what the grader (and the next session) needs: the statement, why, who said it
and when (with a short quote), where it applies, when it ends, and its status. Writes are locked,
atomic and always pass through the secret redactor.
"""
from __future__ import annotations

import difflib
import json
import os
import re

from . import redact as _redact
from . import util

LEDGER_FILE = "ledger.json"
VERSION = 1
STATUSES = ("active", "expired", "stale", "superseded", "retired")
EXPIRY_TYPES = ("date", "branch_merged", "tag", "version", "file_exists", "manual")
ENFORCE_MODES = ("remind", "block")


NOT_STATED = "not stated"
_NO_REASON = {"", "none", "n/a", "na", "-", "not given", "no reason", "no reason given", "unknown", "not stated"}


class LedgerError(ValueError):
    pass


def fill_source(fields: dict, sid: str, quote: str, info: dict) -> list:
    """Who, when and why from the user's own words (deterministic). Returns notes for the add output.

    who:  '<Name> and user' when the user decided with a named person, '<Name> (relayed by user)' when the message
          names someone else as deciding, else 'user'; lessons keep 'learned ...'.
          A name the conversation does not contain (git config, a guess) is never kept.
    when: source.when is when it was recorded; source.decided is the date the user gave ('yesterday').
    why:  a why that only restates the rule becomes the reason the user stated, else 'not stated'."""
    from . import detect
    notes = []
    src = fields["source"]
    text = " ".join(x for x in (src.get("quote") or "", quote, " ".join(info.get("sentences") or [])) if x)
    given = (src.get("who") or "").strip()
    if not given.lower().startswith("learned") and sid:
        names = detect.relayed_names(text) + [n for n in info.get("relayed") or [] if n not in text]
        joint = set(detect.joint_names(text)) | set(info.get("joint") or [])
        who = "user" if not names else detect.resolve_who(given, " ".join(
            ("{} and I decided" if n in joint else "{} said").format(n) for n in names))
        if who != given:
            notes.append("who: {} (from the user's message{})".format(
                who, "" if who != "user" or not given or given == "user" else "; '{}' is not named there".format(given)))
        src["who"] = who
    elif not given:
        src["who"] = "user"
    today = util.today()
    day, phrase = detect.decided_date(src.get("quote") or quote, today)
    if not day and info.get("decided"):
        day, phrase = info["decided"], info.get("decided_phrase", "")
    when = (src.get("when") or "")[:10]
    if not day and re.match(r"^\d{4}-\d{2}-\d{2}$", when) and when <= today:
        day, phrase = when, ""
    if day:
        src["decided"], src["decided_phrase"] = day, phrase
        if day != today:
            notes.append("decided: {}{} (recorded {})".format(day, " ('{}')".format(phrase) if phrase else "", today))
    src["when"] = util.now_iso()
    why = " ".join((fields.get("why") or "").split())
    if why.lower().strip(" .") in _NO_REASON or detect.restates(why, fields.get("statement") or ""):
        reason = detect.stated_reason(text)
        new = reason if reason and not detect.restates(reason, fields.get("statement") or "") else NOT_STATED
        if why.lower().strip(" .") != new:
            notes.append("why: {} ({})".format(new, "the reason the user gave" if new != NOT_STATED else
                                               "no reason was given; a why must not restate the rule"))
        fields["why"] = new
    trimmed = _drop_restated_reason(fields.get("statement") or "", fields.get("why") or "")
    if trimmed != (fields.get("statement") or ""):
        fields["statement"] = trimmed
        notes.append("statement: the reason is kept in why only")
    return notes


def _drop_restated_reason(statement: str, why: str) -> str:
    """'vendor/ may be edited directly; it is no longer synced from upstream' + why 'we stopped syncing vendor/
    from upstream' -> 'vendor/ may be edited directly.' (the rule only; the reason lives in why)."""
    if not why or why == NOT_STATED:
        return statement
    parts = re.split(r"(?<=\w)\s*(?:;|,\s*(?:because|since|as)\b|\s+(?:because|since)\b|\s+-\s+)\s*", statement.rstrip(". "))
    if len(parts) < 2:
        return statement
    stems = lambda t: {w[:4] for w in keywords(t)}
    wk = stems(why)
    rule_word = re.compile(r"(?i)\b(?:never|always|must|should|shall|forbidden|banned|allowed|only|don'?t|do\s+not|"
                           r"may|use|avoid|require[sd]?|need|keep|prefer|instead)\b")
    keep = [parts[0]] + [p for p in parts[1:] if rule_word.search(p)
                         or not (len(stems(p)) >= 2 and len(stems(p) - wk) <= 1)]
    if len(keep) == len(parts):
        return statement
    out = "; ".join(keep).strip()
    return out + "." if statement.rstrip().endswith(".") else out


def ledger_path(root: str) -> str:
    return util.nsit_path(root, LEDGER_FILE)


def empty() -> dict:
    return {"version": VERSION, "next_id": 1, "rules": []}


def load(root: str) -> dict:
    text = util.read_text(ledger_path(root))
    if not text.strip():
        return empty()
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise LedgerError("ledger.json is not valid JSON: {}".format(exc))
    data.setdefault("version", VERSION)
    data.setdefault("rules", [])
    data.setdefault("next_id", len(data["rules"]) + 1)
    return data


def save(root: str, data: dict) -> bool:
    """Redact and write the ledger. Returns True if the file changed."""
    clean = _redact.redact_obj(data, root)
    text = json.dumps(clean, indent=2, ensure_ascii=False, sort_keys=False) + "\n"
    return util.atomic_write(ledger_path(root), text)


def _as_list(value) -> list:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    return [v for v in value if v]


def normalize(fields: dict, rule_id: str) -> dict:
    """Validate user/model supplied fields and fill defaults. Raises LedgerError."""
    statement = (fields.get("statement") or "").strip()
    why = (fields.get("why") or "").strip()
    src = dict(fields.get("source") or {})
    if not statement:
        raise LedgerError("a rule needs a statement")
    if not why:
        why = NOT_STATED
    if not (src.get("who") or "").strip():
        raise LedgerError("a rule needs source.who (who said it)")
    scope = dict(fields.get("scope") or {})
    scope = {"paths": _as_list(scope.get("paths")), "tasks": _as_list(scope.get("tasks")),
             "commands": _as_list(scope.get("commands"))}
    if scope["paths"] and (scope["tasks"] or scope["commands"]):
        raise LedgerError("a rule is scoped either to folders (--paths) or to a task/command (--tasks/--commands), "
                          "not both: record two rules if needed")
    expires = fields.get("expires") or None
    if expires:
        expires = dict(expires)
        if expires.get("type") not in EXPIRY_TYPES:
            raise LedgerError("expires.type must be one of {}".format(", ".join(EXPIRY_TYPES)))
    enforce = fields.get("enforce") or None
    if enforce:
        enforce = dict(enforce)
        if not enforce.get("pattern"):
            raise LedgerError("enforce needs a pattern")
        enforce.setdefault("tool", "Bash")
        enforce.setdefault("mode", "remind")
        if enforce["mode"] not in ENFORCE_MODES:
            raise LedgerError("enforce.mode must be remind or block")
    anchors = dict(fields.get("anchors") or {})
    now = util.now_iso()
    return {
        "id": rule_id,
        "statement": statement,
        "why": why,
        "topic": (fields.get("topic") or "").strip().lower(),
        "source": {
            "who": src.get("who", "").strip(),
            "when": src.get("when") or now,
            "session": src.get("session") or os.environ.get("CLAUDE_CODE_SESSION_ID", ""),
            "quote": (src.get("quote") or "").strip(),
            "decided": src.get("decided") or "",
            "decided_phrase": src.get("decided_phrase") or "",
        },
        "scope": scope,
        "expires": expires,
        "anchors": {
            "paths": _as_list(anchors.get("paths")),
            "commands": _as_list(anchors.get("commands")),
            "symbols": _as_list(anchors.get("symbols")),
        },
        "enforce": enforce,
        "violations": 0,
        "status": "active",
        "status_reason": "",
        "supersedes": _as_list(fields.get("supersedes")),
        "superseded_by": "",
        "created": now,
        "updated": now,
    }


_STOP = set("""a an the and or but if then so to of in on at for from by with without into onto as is are be
been was were it its this that these those we you i our your they them their he she his her not no never
always dont don't do does did use using used should must shall will would can could please now from
also any all every each new old only just more less than instead rather here there project code file files
going forward on anymore any more let's lets via per""".split())
_WORD = re.compile(r"[a-z0-9][a-z0-9_.+#-]*")
DUPLICATE_RATIO = 0.85
RELATED_JACCARD = 0.2


def keywords(text: str) -> set:
    return {w.strip(".") for w in _WORD.findall((text or "").lower())
            if len(w.strip(".")) >= 3 and w.strip(".") not in _STOP}


def _scope_key(rule: dict) -> tuple:
    sc = rule.get("scope") or {}
    return tuple(tuple(sorted(sc.get(k) or [])) for k in ("paths", "tasks", "commands"))


def _norm(text: str) -> str:
    return " ".join(_WORD.findall((text or "").lower()))


def find_duplicate(data: dict, rule: dict):
    """An active rule with the same scope that says the same thing (near-identical wording)."""
    target = _norm(rule["statement"])
    for r in active(data):
        if _scope_key(r) != _scope_key(rule):
            continue
        if difflib.SequenceMatcher(None, _norm(r["statement"]), target).ratio() >= DUPLICATE_RATIO:
            return r
    return None


_SPAN = re.compile(r"`([^`\n]+)`")


def _cmd_key(span: str) -> tuple:
    """`bash scripts/x.sh --y` -> ('scripts/x.sh',); `npm run lint` -> ('npm', 'run'): what identifies a command."""
    toks = re.sub(r"^\s*(?:(?:bash|sh|zsh)\s+)?(?:\./)?", "", span).split()
    if not toks:
        return ()
    return (toks[0],) if "/" in toks[0] or "." in toks[0] else tuple(toks[:2])


def _lesson_written(statement: str, lines: list) -> tuple:
    """A lesson 'Use `good`, not `bad`' whose working command an instruction line already gives (and that line no
    longer names the failed one): the stale line was fixed, so the lesson would say the same thing twice."""
    spans = _SPAN.findall(statement)
    good = _cmd_key(spans[0]) if spans else ()
    bad = [_cmd_key(x) for x in spans[1:]]
    if not good:
        return ()
    for source, line in lines:
        keys = [_cmd_key(x) for x in _SPAN.findall(line)]
        if any(k[:len(good)] == good for k in keys) and not any(b and b in keys for b in bad):
            return source, line.strip()
    return ()


def written_duplicate(root: str, statement: str, who: str = "") -> tuple:
    """(source, line) of a human-written instruction line that already says this, else ()."""
    from . import enforce
    target = _norm(statement)
    lines = enforce.instruction_lines(root)
    for source, line in lines:
        text = enforce.norm_text(line)
        if len(text) > 12 and difflib.SequenceMatcher(None, _norm(text), target).ratio() >= DUPLICATE_RATIO:
            return source, text
    if who.lower().startswith("learned"):
        return _lesson_written(statement, lines)
    return ()


def related(data: dict, text: str, limit: int = 5, exclude=()) -> list:
    """Active rules sharing enough keywords with text, best first (deterministic, no model)."""
    words = keywords(text)
    if not words:
        return []
    scored = []
    for r in active(data):
        if r["id"] in exclude:
            continue
        rw = keywords(r["statement"] + " " + r.get("topic", ""))
        if not rw:
            continue
        inter = words & rw
        jac = len(inter) / float(len(words | rw))
        if inter and jac >= RELATED_JACCARD:
            scored.append((jac, r["id"], r))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [r for _, _, r in scored[:limit]]


def _supersede(data: dict, ids: list, new: dict) -> list:
    done = []
    for r in data["rules"]:
        if r["id"] in ids and r.get("status") == "active":
            r["status"] = "superseded"
            r["superseded_by"] = new["id"]
            r["status_reason"] = "replaced by {} on {}: {}".format(new["id"], new["created"][:10], new["statement"])
            r["updated"] = new["created"]
            done.append(r["id"])
    return done


class AddResult(object):
    def __init__(self, status: str, rule: dict, replaced=None, conflicts=None, notes=None):
        self.status = status  # added | duplicate | conflict
        self.notes = notes or []
        self.rule = rule
        self.replaced = replaced or []
        self.conflicts = conflicts or []


def add_rule(root: str, fields: dict, also: bool = False) -> AddResult:
    """Add a rule while keeping the ledger clean (J5).

    - near-duplicate of an active rule in the same scope -> not added (status "duplicate")
    - `supersedes` ids, or an active rule with the same `topic` and scope -> those are replaced
    - otherwise, related active rules (keyword overlap) -> not added (status "conflict") unless
      `also` is set: the caller must say whether the new rule replaces them or applies alongside.
    Source defaults: who = "user"; session and quote from the current session's state.
    """
    from . import state as _state

    with util.locked(root):
        data = load(root)
        fields = _redact.redact_obj(dict(fields), root)
        src = dict(fields.get("source") or {})
        if not (src.get("who") or "").strip():
            src["who"] = "user"
        sid, quote = _state.latest_quote(root, src.get("session") or os.environ.get("CLAUDE_CODE_SESSION_ID", ""),
                                        fields.get("statement", ""), src.get("who", ""))
        if not src.get("session"):
            src["session"] = sid
        learned = (src.get("who") or "").lower().startswith("learned")
        if not (src.get("quote") or "").strip() or (learned and quote and _state.is_user_words(root, sid, src["quote"])):
            src["quote"] = quote  # a lesson quotes its evidence, not the person's request
        fields["source"] = src
        notes = fill_source(fields, sid, quote, _state.session_info(root, sid))
        rule_id = "r{:04d}".format(int(data.get("next_id", 1)))
        rule = normalize(fields, rule_id)

        dup = find_duplicate(data, rule)
        if dup is not None:
            return AddResult("duplicate", dup)
        written = written_duplicate(root, rule["statement"], rule["source"].get("who", ""))
        if written:  # already a line in CLAUDE.md / rules files: one surface per rule (J5)
            return AddResult("duplicate", {"id": written[0], "statement": written[1]})

        unknown = [i for i in rule["supersedes"] if not any(r["id"] == i for r in data["rules"])]
        if unknown:
            raise LedgerError("supersedes names unknown rule ids: {}".format(", ".join(unknown)))
        targets = list(rule["supersedes"])
        if rule["topic"]:
            targets += [r["id"] for r in active(data) if r.get("topic") == rule["topic"]
                        and _scope_key(r) == _scope_key(rule) and r["id"] not in targets]
        if not targets and not also:
            conflicts = related(data, rule["statement"] + " " + rule["topic"])
            if conflicts:
                return AddResult("conflict", rule, conflicts=conflicts)
        from . import conditions
        worded = conditions.infer_until(rule["statement"] + " " + rule["source"].get("quote", ""))
        given = rule.get("expires")
        if given and given.get("type") == "date" and given.get("value", "") <= util.today():
            if not worded:
                raise LedgerError("--until date {} is not in the future; give the real end condition "
                                  "(branch:, tag:, version:, a later date) or leave --until out".format(given["value"]))
            given = None
        if worded and (not given or (given.get("type") != worded["type"] and worded["type"] != "date")):
            rule["expires"] = worded  # the user's own wording ("until the redesign branch is merged") wins
        if rule.get("expires"):
            rule["expires"] = conditions.baseline(root, rule["expires"])
        rule["supersedes"] = targets
        replaced = _supersede(data, targets, rule)
        data["rules"].append(rule)
        data["next_id"] = int(data.get("next_id", 1)) + 1
        save(root, data)
    _state.note_write(root)
    return AddResult("added", rule, replaced=replaced, notes=notes)


def active(data: dict) -> list:
    return [r for r in data.get("rules", []) if r.get("status") == "active"]


def kind(rule: dict) -> str:
    """Which surface carries the rule: global (CLAUDE.md), path (.claude/rules), task/command (hooks)."""
    sc = rule.get("scope") or {}
    if sc.get("paths"):
        return "path"
    if sc.get("tasks"):
        return "task"
    if sc.get("commands"):
        return "command"
    return "global"


def is_global(rule: dict) -> bool:
    return kind(rule) == "global"


def _match_any(patterns: list, text: str) -> bool:
    low = " ".join((text or "").lower().split())
    for p in patterns:
        p = (p or "").strip()
        if not p:
            continue
        if len(p) > 2 and p.startswith("/") and p.endswith("/"):
            try:
                if re.search(p[1:-1], text or "", re.I):
                    return True
            except re.error:
                continue
        elif re.search(r"(?<![a-z0-9])" + re.escape(" ".join(p.lower().split())), low):
            return True
    return False


# Words too common to tie a prompt to a task's area on their own.
_GENERIC_TASK = {"run", "runs", "running", "test", "tests", "testing", "build", "check", "checks", "fix", "make",
                 "update", "add", "use", "start", "setup", "code", "file", "files", "project", "change", "changes"}


def _stems(text: str) -> set:
    return {w[:6] for w in keywords(text) if len(w) >= 5 and w not in _GENERIC_TASK}


def _lesson_area(rule: dict, prompt: str) -> bool:
    """A learned lesson also comes up for a closely related prompt: one that shares a specific word stem with the
    lesson's task ("run the translation tests" ~ task "compile translations"). Deterministic; lessons only."""
    if not (rule.get("source") or {}).get("who", "").lower().startswith("learned"):
        return False
    return bool(_stems(" ".join(rule["scope"]["tasks"])) & _stems(prompt))


def task_rules(data: dict, prompt: str) -> list:
    """Active task-scoped rules whose task keywords appear in the prompt (prefix match: migration~migrations), plus
    learned lessons whose task shares a specific word stem with the prompt."""
    return [r for r in active(data) if kind(r) == "task"
            and (_match_any(r["scope"]["tasks"], prompt) or _lesson_area(r, prompt))]


def command_rules(data: dict, command: str) -> list:
    """Active command-scoped rules whose pattern matches a shell command (substring or /regex/)."""
    return [r for r in active(data) if kind(r) == "command" and _match_any(r["scope"]["commands"], command)]


def retire_rule(root: str, rule_id: str, reason: str) -> dict:
    """The user lifted a rule: it leaves every instruction surface and stops being enforced (kept in the audit log)."""
    with util.locked(root):
        data = load(root)
        hit = next((r for r in data["rules"] if r["id"] == rule_id and r.get("status") == "active"), None)
        if hit is None:
            raise LedgerError("no active rule {}".format(rule_id))
        hit.update({"status": "retired", "status_reason": reason or "lifted by the user", "updated": util.now_iso()})
        save(root, data)
    from . import render, state
    render.render(root, data)
    state.note_write(root)
    return hit


def edit_rule(root: str, rule_id: str, changes: dict) -> dict:
    """Change scope/expiry/topic of an active rule in place (e.g. narrow a rule to its folder)."""
    from . import conditions
    with util.locked(root):
        data = load(root)
        rule = next((r for r in data["rules"] if r["id"] == rule_id), None)
        if rule is None:
            raise LedgerError("no rule {}".format(rule_id))
        fields = {k: rule[k] for k in ("statement", "why", "topic", "source", "scope", "expires", "anchors",
                                       "enforce", "supersedes")}
        for key in ("paths", "tasks", "commands"):
            if key in changes:
                fields["scope"] = dict(fields["scope"], **{key: changes[key]})
        if "expires" in changes:
            fields["expires"] = changes["expires"] or None
        if "topic" in changes:
            fields["topic"] = changes["topic"]
        new = normalize(_redact.redact_obj(fields, root), rule_id)
        if new.get("expires") and new["expires"] != rule.get("expires"):
            new["expires"] = conditions.baseline(root, new["expires"])
        for k in ("scope", "expires", "topic"):
            rule[k] = new[k]
        rule["updated"] = util.now_iso()
        save(root, data)
    return rule
