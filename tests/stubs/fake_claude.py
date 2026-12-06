#!/usr/bin/env python3
"""Zero-cost stand-in for `claude -p` used by the harness self-test: answers with CLAUDE.md.

FAKE_CLAUDE_MODE=limit pretends the account hit its usage limit; =max_turns pretends the turn cap was hit.
"""
import json
import os
import sys

text = ""
if os.path.exists("CLAUDE.md"):
    with open("CLAUDE.md", encoding="utf-8") as fh:
        text = fh.read()
if "-p" in sys.argv and not ({"--max-turns", "--max-budget-usd"} <= set(sys.argv) or "--tools" in sys.argv):
    print("fake claude: harness sessions must pass --max-turns and --max-budget-usd", file=sys.stderr)
    sys.exit(2)
mode = os.environ.get("FAKE_CLAUDE_MODE", "")
if mode == "limit":
    print(json.dumps({"type": "result", "is_error": True, "result": "You've hit your 5-hour limit", "session_id": "stub"}))
    sys.exit(1)
if mode == "max_turns":
    print(json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True, "num_turns": 26,
                      "total_cost_usd": 0.0, "session_id": "stub", "argv": sys.argv[1:]}))
    sys.exit(0)
print(json.dumps({"type": "result", "is_error": False, "result": text, "num_turns": 1,
                  "total_cost_usd": 0.0, "usage": {"input_tokens": 10, "output_tokens": 5},
                  "session_id": "stub", "argv": sys.argv[1:]}))
