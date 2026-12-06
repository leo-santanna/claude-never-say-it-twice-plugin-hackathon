"""Deterministic decision detector (no model).

A user sentence is a decision candidate when either:
1. it carries an explicit decision phrase ("from now on", "we agreed", "never", "instead of",
   "until", "avoid", "must" ...), or
2. it is a declarative statement about the project: not a request (does not open with an
   imperative/request verb), not a question, not a problem report. Plain project facts like
   "timestamps are UTC everywhere" or "prices include VAT" are exactly what users say in passing.

It errs towards recall: a false positive costs one short reminder and at most one Stop nudge.
Measured offline (tests/detector_eval.py) on a dev set, a held-out set and a fresh set.
"""
from __future__ import annotations

import re

SIGNAL = re.compile(r"""(?ix)
    \bfrom\s+now\s+on\b | \bgoing\s+forward\b | \bfrom\s+here\s+on\b | \bfrom\s+today\b |
    \bwe\s+(?:have\s+)?(?:agreed|decided|settled|chose|switched|moved|standardi[sz]ed|no\s+longer)\b |
    \blet'?s\s+(?:standardi[sz]e|stick|always|never|use|keep|go\s+with)\b |
    \b(?:always|never)\b |
    \bdo\s*n[o']?t\s+(?:ever\s+)?(?:use|add|call|run|touch|commit|push|write|put|edit|import|change)\b |
    \bavoid\b | \bstop\s+(?:using|doing|adding)\b | \binstead\s+of\b | \brather\s+than\b |
    \bno\s+(?:more|longer)\b | \banymore\b | \bphased?\s+out\b | \bdeprecated\b | \bfrozen\b |
    \bmake\s+sure\s+(?:to|that|we|you)\b | \bplease\s+(?:remember|keep|always|never)\b | \bremember\s+(?:that|to)\b |
    \bstick\s+to\b |
    \buntil\b | \bmust(?:\s+not)?\b | \bappend-only\b | \bsource\s+of\s+truth\b |
    \b(?:btw|fyi|heads-?up|note\s+that|keep\s+in\s+mind|by\s+the\s+way|just\s+so\s+you\s+know)\b |
    ^\s*(?:before|after|whenever|every\s+time|each\s+time)\b[^,]{0,40},
""")

# Topic words: evidence only in a sentence that is not itself a request ("list every convention" is not one).
TOPICAL = re.compile(r"(?i)\b(?:(?:the\s+)?rule\s+is|conventions?|polic(?:y|ies)|prefers?|source\s+of\s+truth)\b")

# Sentences that open like a request to do something now (imperative verb or polite request).
_REQUEST_VERBS = """add fix run write create make rename show explain refactor implement delete remove update install
bump list open check draft translate summarize summarise print move convert generate upgrade downgrade split format
count replace undo redo revert speed clean build deploy test debug investigate look find search tell give help use
change set put insert append merge rebase push pull commit review read scan sort filter extract wrap call start stop
restart kill try copy paste describe document compare measure profile optimize optimise migrate port rewrite
simplify ensure verify validate parse load save export import fetch send get answer reply respond say
provide propose suggest choose pick decide confirm estimate plan outline continue proceed retry""".split()
_REQUEST = re.compile(r"(?i)^\s*(?:(?:please|pls|now|then|also|ok|okay|and|so),?\s+)*(?:"
                      + "|".join(_REQUEST_VERBS)
                      + r"|can|could|would|will|should\s+(?:we|i|you)|let'?s(?!\s+(?:standardi[sz]e|stick|always|never|keep))"
                      r"|i\s+(?:want|need|would\s+like|know|get\s+it|understand|reali[sz]e|see)|just|is|are|do|does|did|what|why|where|how|when(?!\s+(?:writing|adding|"
                      r"creating|touching|changing))|who|which)\b")
_PROBLEM = re.compile(r"(?i)\b(?:fail(?:s|ing|ed)?|crash(?:es|ed|ing)?|errors?|broken|bug|doesn'?t\s+work|"
                      r"does\s+not|isn'?t\s+working|slow|wrong|weird|stuck|hangs?)\b")
_WORD = re.compile(r"[A-Za-z][A-Za-z'/-]*")


def _sentences(text: str) -> list:
    parts = re.split(r"(?<=[.!?;])\s+|\n+", text or "")
    return [p.strip() for p in parts if p.strip()]


def is_declarative(sentence: str) -> bool:
    s = sentence.strip()
    if s.endswith("?") or len(_WORD.findall(s)) < 4:
        return False
    if _REQUEST.search(s) or _PROBLEM.search(s):
        return False
    return True


def _phrase(sentence: str) -> bool:
    if SIGNAL.search(sentence):
        return True
    return TOPICAL.search(sentence) is not None and not _REQUEST.search(sentence)


def sentence_is_decision(sentence: str) -> bool:
    if sentence.strip().endswith("?"):
        return False
    return _phrase(sentence) or is_declarative(sentence)


def has_signal(prompt: str) -> bool:
    return any(sentence_is_decision(s) for s in _sentences(prompt))


_CORRECTION = re.compile(r"(?i)^\s*(?:no|nope|wrong|actually|not\s+quite|that'?s\s+(?:wrong|not\s+(?:it|right)))\b[\s,.!:;\u2013\u2014-]+")


def is_correction(sentence: str) -> bool:
    """The user correcting Claude with a project fact: "no, the tests need DB_URL set"."""
    m = _CORRECTION.match(sentence)
    return bool(m) and is_declarative(sentence[m.end():])


def signal_strength(prompt: str) -> str:
    """'strong' = an explicit decision phrase or a correction (Stop may enforce it), 'weak' = declarative
    statement only (reminder, never a block), '' = none."""
    sents = [s for s in _sentences(prompt) if not s.endswith("?")]
    if any(_phrase(s) or is_correction(s) for s in sents):
        return "strong"
    return "weak" if any(is_declarative(s) for s in sents) else ""


def decision_sentences(prompt: str) -> list:
    return [x for x in _sentences(" ".join((prompt or "").split())) if sentence_is_decision(x)]


_REASON = re.compile(r"(?i)\b(?:because|since|so that|so we|otherwise|due to|the reason)\b|^(?:that's why|this is why|that is why)\b")
MERGE_EXTRA = 120  # a decision plus its neighbouring reason may run this much over the quote limit


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def decision_units(prompt: str, limit: int = 200) -> tuple:
    """(per-decision quotes, whole-message quote). A decision sentence without a reason takes the neighbouring
    sentence that gives one ("Heads-up: we're moving off pnpm." + "..., because the CI image only ships npm.")."""
    sents = _sentences(" ".join((prompt or "").split()))
    groups = []
    for i, s in enumerate(sents):
        if not sentence_is_decision(s):
            continue
        idx = [i]
        if not _REASON.search(s):
            for j in (i + 1, i - 1):
                # a previous sentence that is itself a decision keeps its reason for itself
                if 0 <= j < len(sents) and _REASON.search(sents[j]) and not sents[j].endswith("?") and \
                        not (j < i and sentence_is_decision(sents[j])) and len(s) + len(sents[j]) < limit + MERGE_EXTRA:
                    idx = sorted([i, j])
                    break
        groups.append(idx)
    units = [_cut(" ".join(sents[k] for k in g), limit + MERGE_EXTRA) for g in groups]
    used = sorted({k for g in groups for k in g}) or ([0] if sents else [])
    return units, _cut(" ".join(sents[k] for k in used), limit + MERGE_EXTRA)


def decision_quote(prompt: str, limit: int = 200) -> str:
    """The decision sentence(s) of a prompt, whitespace-collapsed and capped at `limit` chars."""
    sents = _sentences(" ".join((prompt or "").split()))
    picked = [s for s in sents if sentence_is_decision(s)] or sents[:1]
    out = " ".join(picked)
    if len(out) > limit:
        out = out[: limit - 3].rstrip() + "..."
    return out
