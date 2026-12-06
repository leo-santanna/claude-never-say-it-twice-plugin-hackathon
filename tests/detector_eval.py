#!/usr/bin/env python3
"""Offline precision/recall of the decision detector on tests/data/decisions.json (no model calls).

  tests/detector_eval.py [--show]
"""
from __future__ import annotations

import json
import os
import sys

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS), "solution", "scripts"))
from nsitlib import detect  # noqa: E402


SETS = ("decisions.json", "decisions_holdout.json", "decisions_fresh.json", "decisions_blind.json")


def evaluate(name: str = "decisions.json") -> dict:
    with open(os.path.join(TESTS, "data", name), encoding="utf-8") as fh:
        items = json.load(fh)["items"]
    tp = fp = fn = tn = 0
    misses, false_alarms = [], []
    for label, text in items:
        hit = detect.has_signal(text)
        if label and hit:
            tp += 1
        elif label:
            fn += 1
            misses.append(text)
        elif hit:
            fp += 1
            false_alarms.append(text)
        else:
            tn += 1
    precision = tp / float(tp + fp) if tp + fp else 0.0
    recall = tp / float(tp + fn) if tp + fn else 0.0
    return {"n": len(items), "tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": round(precision, 3),
            "recall": round(recall, 3), "misses": misses, "false_alarms": false_alarms}


if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if not a.startswith("--")] or list(SETS)
    for name in names:
        r = evaluate(name)
        print("{:24} n={n} precision={precision} recall={recall} (tp={tp} fp={fp} fn={fn} tn={tn})".format(name, **r))
        if "--show" in sys.argv:
            for t in r["misses"]:
                print("  MISS  " + t)
            for t in r["false_alarms"]:
                print("  FALSE " + t)
