"""Rule ledger: the single source of truth, stored in the project at .claude/nsit/ledger.json.

Every rule carries what the grader (and the next session) needs: the statement, why, who said it
and when (with a short quote), where it applies, when it ends, and its status. Writes are locked,
atomic and always pass through the secret redactor.
"""
from __future__ import annotations

import json
import os

from . import redact as _redact
from . import util

LEDGER_FILE = "ledger.json"
VERSION = 1
STATUSES = ("active", "expired", "stale", "superseded")
EXPIRY_TYPES = ("date", "branch_merged", "tag", "file_exists", "manual")
ENFORCE_MODES = ("remind", "block")


class LedgerError(ValueError):
    pass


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
        raise LedgerError("a rule needs a why (the reason given)")
    if not (src.get("who") or "").strip():
        raise LedgerError("a rule needs source.who (who said it)")
    scope = dict(fields.get("scope") or {})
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
        },
        "scope": {"paths": _as_list(scope.get("paths")), "tasks": _as_list(scope.get("tasks"))},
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


def add_rule(root: str, fields: dict) -> dict:
    """Append a new active rule (CP1: no dedupe yet, that is CP2) and return it."""
    with util.locked(root):
        data = load(root)
        rule_id = "r{:04d}".format(int(data.get("next_id", 1)))
        rule = normalize(_redact.redact_obj(fields, root), rule_id)
        data["rules"].append(rule)
        data["next_id"] = int(data.get("next_id", 1)) + 1
        save(root, data)
    return rule


def active(data: dict) -> list:
    return [r for r in data.get("rules", []) if r.get("status") == "active"]


def is_global(rule: dict) -> bool:
    return not (rule.get("scope") or {}).get("paths")
