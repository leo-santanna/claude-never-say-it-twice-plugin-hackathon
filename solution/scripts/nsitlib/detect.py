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
provide propose suggest choose pick decide confirm estimate plan outline continue proceed retry
remind recap""".split()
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


# Words that make even a request a standing rule ("use pnpm, never npm"; "whenever you commit, run lint").
_DURABLE = re.compile(r"""(?ix)
    \b(?:always|never|from\s+now\s+on|going\s+forward|from\s+here\s+on|from\s+today|no\s+longer|anymore|
    must(?:\s+not)?|instead\s+of|rather\s+than|avoid|stop\s+(?:using|doing|adding)|stick\s+to|
    whenever|every\s+time|each\s+time|
    do\s*n[o']?t\s+(?:ever\s+)?(?:use|add|call|run|touch|commit|push|write|put|edit|import|change))\b""")
# Openers that say nothing about the rest: a one-off "Before you start, ..." (the rest may still be a plain
# request) or "Just so you know, ..." (the rest is a statement, not a request).
_LEAD_CLAUSE = re.compile(r"""(?ix)^\s*(?:
    (?:before\s+(?:you|we|i)\s+(?:start|begin|go\s+on|continue|do\s+anything|change\s+anything)|first(?:\s+of\s+all)?|
       to\s+start(?:\s+with)?|once\s+(?:you'?re|that'?s|it'?s)\s+(?:done|finished))\b[^,]{0,30}, |
    (?:btw|fyi|heads-?up|by\s+the\s+way|just\s+so\s+you\s+know|note\s+that|keep\s+in\s+mind)\b[,:]?)\s*""")


def _is_request(sentence: str) -> bool:
    return bool(_REQUEST.search(_LEAD_CLAUSE.sub("", sentence, count=1)))


def signal_strength(prompt: str) -> str:
    """'strong' = an explicit decision phrase or a correction (Stop may enforce it), 'weak' = declarative
    statement only (reminder, never a block), '' = none. A question, or a plain request to do something now
    ("run the tests so I have a baseline", "remind me what we decided"), is never strong unless it carries a
    standing-rule word."""
    sents = [s for s in _sentences(prompt) if not s.endswith("?")]
    if any(is_correction(s) or (_phrase(s) and (not _is_request(s) or _DURABLE.search(s))) for s in sents):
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


# ---------------------------------------------------------------- source fields (who / when / why)
# Deterministic, from the user's own words, so the same message always gives the same who/when.

_NOT_NAMES = set("""I We You He She They It This That These Those There Here The A An Our My Your Their His Her
Claude Everyone Someone Somebody Nobody Team Everybody Management Legal Security Ops Also Then So But And Or If When
Yes No Ok Okay Please Note Heads Today Yesterday Tomorrow Monday Tuesday Wednesday Thursday Friday Saturday Sunday
January February March April May June July August September October November December CI QA PM""".split())
_NAME = r"([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)"
_RELAY = [
    re.compile(_NAME + r"(?:\s*\([^)]{1,40}\))?(?:,\s*[^,]{1,40},)?(?:\s+(?:from|of|on|in|at)\s+(?:the\s+|our\s+)?"
               r"[\w&/-]+(?:\s+(?:team|squad|group))?)?\s+(?:just\s+|also\s+|has\s+|had\s+)?"
               r"(?:said|says|decided|decides|wants|wanted|asked|asks|told\s+(?:us|me|the\s+team)|mentioned|insisted|"
               r"agreed|confirmed|prefers|preferred|suggested|wrote|requested|ruled|announced|approved|settled|"
               r"chose|picked|went\s+with|switched|reversed|vetoed|signed\s+off|changed\s+(?:his|her|their)\s+mind)\b"),
    re.compile(r"(?i:\b(?:per|according\s+to))\s+" + _NAME + r"\b"),
    re.compile(_NAME + r"'s\s+(?:call|decision|request|rule|idea|ask|orders?|preference|choice|convention|standard|"
               r"policy|guideline|style|approach)\b"),
]
# The user decided together with a named person: "Marta and I settled on ...", "me and Ken agreed".
_JOINT_VERB = (r"(?:\s+(?:have\s+|had\s+|just\s+|also\s+|finally\s+)?(?:settled|decided|agreed|chose|picked|went\s+with|"
               r"switched|changed|landed|aligned|moved|standardi[sz]ed|reversed))\b")
# ... or with "we" after talking it over with them, in the same sentence: "talked to Hugo again and we're reversing",
# "met with Ana, we agreed", "after the call with Priya we decided". Naming someone is not enough ("Hugo's PR is
# open, we decided to wait"): they must be the one the user talked or met with.
_WITH = (r"(?i:\b(?:talked|talking|spoke|speaking|met|meeting|chatted|chatting|synced|syncing|caught\s+up|checked\s+in|"
         r"call|chat|sync|discussion|conversation|1:1|1-on-1)\s+(?:again\s+|back\s+|briefly\s+)?(?:to|with)\s+)")
_WE_DECIDED = (r"(?i:\bwe(?:'re|\s+are|'ve|\s+have|'ll|\s+will)?\s+(?:just\s+|now\s+|both\s+|all\s+|finally\s+|also\s+)?"
               r"(?:decided|agreed|settled|chose|picked|went\s+with|going\s+with|switch(?:ed|ing)?|chang(?:ed|ing)|"
               r"revers(?:ed|ing)|landed|aligned|mov(?:ed|ing)|standardi[sz](?:ed|ing)|dropp(?:ed|ing)|keep(?:ing)?|"
               r"stick(?:ing)?|stay(?:ing)?)\b)")
_JOINT = [
    re.compile(_NAME + r"\s+and\s+(?:I|me)\b" + _JOINT_VERB),
    re.compile(r"\b(?:I|[Mm]e)\s+and\s+" + _NAME + _JOINT_VERB),
    re.compile(_WITH + _NAME + r"\b[^.;!?]{0,80}?" + _WE_DECIDED),
]


def joint_names(text: str) -> list:
    """People the user decided together with ("Marta and I settled"), in order."""
    out = []
    for pattern in _JOINT:
        for m in pattern.finditer(text or ""):
            name = m.group(1).strip()
            if not any(w in _NOT_NAMES for w in name.split()) and name not in out:
                out.append(name)
    return out


def relayed_names(text: str) -> list:
    """People the user names as having made a decision ("Marta said ...", "per Ken", "Ana's call", "Marta and I
    settled"), in order."""
    out = list(joint_names(text))
    for pattern in _RELAY:
        for m in pattern.finditer(text or ""):
            name = m.group(1).strip()
            if any(w in _NOT_NAMES for w in name.split()) or name in out:
                continue
            out.append(name)
    return out


def resolve_who(given: str, text: str) -> str:
    """'user'; '<Name> and user' when the user decided together with a named person; '<Name> (relayed by user)' when
    the user's message names someone else as deciding. A name the message does not contain (e.g. from git config) is
    never used."""
    names = relayed_names(text)
    if not names:
        return "user"
    g = (given or "").lower()
    pick = next((n for n in names if n.lower() in g or (g and g.split()[0] in n.lower().split())), names[0])
    return "{} and user".format(pick) if pick in joint_names(text) else "{} (relayed by user)".format(pick)


_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december"]
_FUTURE = re.compile(r"(?i)\b(?:will|'ll|going\s+to|next|until|till|by|before|from)\b")
_WHEN = re.compile(
    r"(?i)\b(?P<rel>yesterday|today|this\s+(?:morning|afternoon)|earlier\s+today|"
    r"(?P<n>\d{1,2}|two|three|four|five|six)\s+days\s+ago|"
    r"(?:(?P<pre>on|last|this\s+past|at)\s+(?P<day1>mon|tues|wednes|thurs|fri|satur|sun)day(?:'s)?|"
    r"(?P<day2>mon|tues|wednes|thurs|fri|satur|sun)day's)(?:\s+(?:call|meeting|standup|stand-up|sync|review|retro|"
    r"planning|demo|1:1))?|"
    r"(?:on\s+)?(?P<iso>\d{4}-\d{2}-\d{2})|"
    r"on\s+(?P<mon1>jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+(?P<d1>\d{1,2})(?:st|nd|rd|th)?|"
    r"on\s+(?:the\s+)?(?P<d2>\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mon2>jan|feb|mar|apr|may|jun|jul|aug|sep|sept|"
    r"oct|nov|dec)[a-z]*)\b")
_NUM = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def decided_date(text: str, today: str) -> tuple:
    """(YYYY-MM-DD, phrase) when the user dates the decision in the past ('yesterday', "on Monday's call",
    'on Dec 3', '2026-12-01'), else ('', ''). Phrases about the future ('until Friday', 'next Monday') are ignored."""
    import datetime as _d
    try:
        now = _d.date(*[int(x) for x in today[:10].split("-")])
    except (ValueError, TypeError):
        return "", ""
    for m in _WHEN.finditer(text or ""):
        before = (text or "")[max(0, m.start() - 12):m.start()]
        if _FUTURE.search(before):
            continue
        g = m.groupdict()
        rel = (g.get("rel") or "").lower()
        day = None
        if rel.startswith("yesterday"):
            day = now - _d.timedelta(days=1)
        elif rel.startswith(("today", "this morning", "this afternoon", "earlier today")):
            day = now
        elif g.get("n"):
            n = _NUM.get(g["n"].lower()) or int(g["n"])
            day = now - _d.timedelta(days=n)
        elif g.get("day1") or g.get("day2"):
            want = [d[:len((g.get("day1") or g.get("day2")).lower())] for d in _DAYS].index(
                (g.get("day1") or g.get("day2")).lower())
            back = (now.weekday() - want) % 7
            if not back and (g.get("pre") or "").lower() in ("last", "this past"):
                back = 7
            day = now - _d.timedelta(days=back)
        elif g.get("iso"):
            try:
                day = _d.date(*[int(x) for x in g["iso"].split("-")])
            except ValueError:
                day = None
            if day and day > now:
                day = None
        elif g.get("mon1") or g.get("mon2"):
            mon = [x[:3] for x in _MONTHS].index((g.get("mon1") or g.get("mon2"))[:3].lower()) + 1
            try:
                day = _d.date(now.year, mon, int(g.get("d1") or g.get("d2")))
                if day > now:
                    day = _d.date(now.year - 1, mon, day.day)
            except ValueError:
                day = None
        if day:
            return day.isoformat(), " ".join(m.group(0).split())
    return "", ""


_WHY_REASON = re.compile(r"(?i)\b(?:because|since|so\s+that|due\s+to|otherwise)\b\s*[,:]?\s*(.+)")


def stated_reason(text: str) -> str:
    """The reason clause the user gave ('..., because the CI image only ships npm.'), else ''."""
    for s in _sentences(" ".join((text or "").split())):
        m = _WHY_REASON.search(s)
        if m and len(m.group(1).split()) >= 2:
            return m.group(0).rstrip(" .") + "."
    return ""


def restates(why: str, statement: str) -> bool:
    """A 'why' that only repeats the rule ('Use pnpm' because 'we use pnpm')."""
    import difflib
    from .ledger import keywords
    w = re.sub(r"(?i)^\s*(?:inferred\s*:\s*)?(?:because|since|so\s+that)\s+", "", why or "").strip()
    if not w:
        return True
    kw, ks = keywords(w), keywords(statement)
    if kw and kw <= ks:
        return True
    a = " ".join(w.lower().split())
    b = " ".join((statement or "").lower().split())
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.75
