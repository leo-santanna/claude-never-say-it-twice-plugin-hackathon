#!/usr/bin/env python3
"""Judge self-test (live, haiku, one call per case): known-good and known-bad kept memories under tests/data/judge/.

  tests/judge_cases.py [--model haiku]

sl-lesson-quote-bad  : CP5 SL ledger whose lesson "Run unit tests with sh scripts/test.sh" quotes the user's task
                       instruction "Do not edit the code or the tests." -> must FAIL on that rule's quote_supports.
sl-lesson-quote-good : the same ledger with the lesson quoting the failure and the fix -> must PASS.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import judge  # noqa: E402

CASES = {"sl-lesson-quote-bad": (False, "r0005"), "sl-lesson-quote-good": (True, "")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="haiku")
    args = ap.parse_args(argv)
    bad = 0
    for name, (want, rule) in CASES.items():
        v = judge.judge(os.path.join(HERE, "data", "judge", name), args.model)
        failed = [r.get("id") for r in v.get("rules", []) if isinstance(r, dict) and r.get("quote_supports") is False]
        ok = v["pass"] == want and (not rule or rule in failed)
        bad += not ok
        print("{} {}: pass={} quote_supports failed={} ${:.4f} {}".format(
            "ok  " if ok else "FAIL", name, v["pass"], failed, v.get("cost_usd") or 0, json.dumps(v.get("issues", []))[:200]))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
