# errors.log redaction and no __pycache__

**Their words:**
[pasted: go-ahead for two small fixes under the same strict rules (only this scope, unit tests on 3.9 + 3.14, no live runs). (1) Pass everything written to .claude/nsit/errors.log through the redactor and cap the file size (keep the last N lines), with a unit test that a canary key in a hook error never reaches the file. (2) Set sys.dont_write_bytecode = True at the very top of the entry script, before any nsitlib import, and verify with the unit suite and a hook invocation from a clean copy that no __pycache__ appears under solution/. Then update the README to say the plugin writes nothing outside the project, run ./check, commit and push (one commit per fix), give the SHA and stop. About 5 lines]

**What I did:**
- Fix 1: a hook error message is now squeezed to one line, cut to 500 characters and passed through the redactor before it is written. If redaction itself fails, the message is withheld. errors.log keeps only the last 200 lines. I added 2 tests: a canary Anthropic key and a `.env` value raised in a hook error never reach the file, and the cap keeps the newest 200 lines. Both fail on the old code. Commit 87d9a11.
- Fix 2: `nsit.py` sets `sys.dont_write_bytecode = True` before any other import. The test helpers set it too, so running the unit suite leaves no `__pycache__` under solution/ either. I added a test that copies the plugin scripts, runs two hooks through `nsit.py` and finds no `__pycache__`. It fails on the old code.
- I checked it on a fresh clone with the changes copied in: 156 tests OK, one UserPromptSubmit hook call, and no `__pycache__` under solution/. My first try used a partial copy without `.claude-plugin/` and a git root, and 2 unrelated tests failed there for that reason only.
- Units: 156 tests OK on Python 3.14 and on 3.9 in the container (1 skipped). No live runs.
- README: it now says the plugin writes nothing outside the project, not even `__pycache__`. The errors.log row says the message is redacted and capped at 200 lines, and the test count is 156. ./check: all PASS.

**Files changed:** solution/scripts/nsitlib/hooks.py, solution/scripts/nsit.py, tests/unit/helpers.py, tests/unit/test_cp5b_fixes.py, README.md

**Where it stands:** done, both fixes committed and pushed.
