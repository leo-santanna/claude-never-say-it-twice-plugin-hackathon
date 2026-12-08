# Lesson evidence fix, evaluation text, code freeze

**Their words:**
[pasted: CP5b passed (run 3 on 2d092e8: J1, J4, J5, SX 3/3; stale self-flags, request-as-quote and wrong "who" all at 0). One last narrow fix, timeboxed to about 2 hours, then code freeze, under the same strict rules: (1) a lesson's evidence must be a real failure signal (non-zero exit with an error, "command not found", a failed command -v/which/--version); a search with no output is not evidence; with no valid evidence, quote the command that worked and mark the failure side as not observed; (2) before recording a tool as not installed, the instruction must say to check the project's own environment first (.venv/bin, node_modules/.bin, lock or config files) and record only what was observed. No live runs unless essential. Docs: replace the "Independent evaluation" placeholder with their text (three paragraphs on the blind evaluation and its results) and add a limitation about lessons being only as accurate as the assistant's investigation. Run ./check, commit, push, give the final SHA (the code freeze) and stop. About 20 lines]

**What I did:**
- I read the run-3 evaluator data (summaries only) to find the general cause. Lessons were recorded with "no output" as evidence from compound commands such as `grep ... tox.ini; ls .venv/bin | grep ...; which tox msgfmt`. In SL-1, msgfmt was recorded as missing although the real output showed `/opt/homebrew/bin/msgfmt`.
- I found two causes:
  - The failure hook read `tool_response`, but Claude Code sends a failed command's text in a top-level `error` field. A helper agent checked the hooks reference and confirmed it. So the plugin never saw the failure output.
  - Any probe inside a compound command counted as "missing" whenever the command failed, even when the failure came from a search.
- Fix 1:
  - The failure text is read from `error`, with the old field as a fallback.
  - A failed command is remembered only if its output has an error line. A bare "Exit code N", or a search that found nothing, is not evidence.
  - A probe counts on its own only when the whole command is probes (plus cd or echo $?). Otherwise only a tool-specific "not found / not installed" line counts, and that line becomes the evidence.
  - Working commands are remembered. A lesson with no valid evidence quotes the working command as "failure not observed; `X` worked" and invents nothing.
- Fix 2: the missing-tool notice, the route-lesson prompt and the Stop lesson block now say: before recording that a tool is not installed, check the project's own environment first (.venv/bin, node_modules/.bin, vendor/bin, lock and config files) and record only what you observed. The session-start text has a short form of this, to stay within the 330-token guard.
- I added 6 tests (LessonEvidenceTests). All fail on the old code and reproduce the run-3 cases. I updated one existing assertion to the new notice wording.
- 162 unit tests are green on Python 3.14 and on 3.9 in the container (1 skipped). Detector P/R is unchanged. No live runs. Code commit e8f6a22.
- README:
  - I replaced the "Independent evaluation" placeholder with their text unchanged; I found no wrong fact in it.
  - I added the limitation and kept the parenthetical, since fix 2 landed.
  - I described the evidence rules in the "Learn from what went wrong" row and changed the test count to 162.
  - I said the targeted reruns came before the last three small fixes, not two.
  - ./check: all PASS.

**Files changed:** solution/scripts/nsitlib/hooks.py, solution/scripts/nsitlib/lessons.py, solution/scripts/nsitlib/state.py, tests/unit/test_cp5b_fixes.py, README.md

**Where it stands:** done, within the timebox. The last commit of this reply is the code freeze.
