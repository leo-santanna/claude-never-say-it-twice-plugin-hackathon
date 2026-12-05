#!/usr/bin/env python3
"""Zero-cost stand-in for `claude -p` used by the harness self-test: answers with CLAUDE.md."""
import json
import os
import sys

text = ""
if os.path.exists("CLAUDE.md"):
    with open("CLAUDE.md", encoding="utf-8") as fh:
        text = fh.read()
print(json.dumps({"type": "result", "is_error": False, "result": text, "num_turns": 1,
                  "total_cost_usd": 0.0, "usage": {"input_tokens": 10, "output_tokens": 5},
                  "session_id": "stub", "argv": sys.argv[1:]}))
