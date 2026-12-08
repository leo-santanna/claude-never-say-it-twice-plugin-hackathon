# Folder rules before shell commands, no false failures, new freeze

**Their words:**
[pasted: go-ahead to fix, freeze reopened, timeboxed to about 2 hours, same strict rules (only this scope, unit tests on 3.9 + 3.14, one commit per item, push). (1) In the Bash PreToolUse hook, take the file paths the command touches (reusing the guard's parser: cat/head/less/rm/git rm/mv/cp/sed/redirects, globs like src/routes/*.js) and show the matching folder rules the way Read/Edit would load them, once per rule per session, within the injection cap, deterministic, with unit tests including a glob and a path outside the folder. (2) Output of a command that succeeded must never be treated as a failure, and the plugin's own commands must never be stored as failed commands, with unit tests (cat of a file containing ECONNREFUSED/failed; nsit add output containing failed). Then live, default model, capped, one at a time (~$1): s3 once and demo scene 1 twice, resetting to pristine before each; report whether the folder rule came up before the shell command and whether /v1 was kept with Priya and the reason. Stop and report on a failure. Then update the README if a claim changes, ./check, commit, push, give the new freeze SHA, reset the demo project, stop. About 12 lines]

**What I did:**
- Item 1:
  - New `enforce.touched_paths`, built on the guard's segment splitter and path helpers. It lists the project files a shell command reads or writes: arguments, redirects, globs expanded in the project, a directory standing for its entries, and a leading `cd` followed.
  - New `render.folder_rules`: reads every `.claude/rules/*.md` with `paths:`, in JSON, comma or YAML-list form, human-written files included.
  - The Bash PreToolUse hook shows the matching rule files once per file per session, within the 400-token cap, even without a ledger.
  - 7 tests: a glob, git rm + sed, cd + head, ls of the folder, paths outside the folder not showing it, once per session, a human YAML-list rule file, and the cap. The 5 positive ones fail on the old code.
  - Commit 6e21afc.
- Item 2:
  - PostToolUse (a command that worked) no longer treats any output as a failure. Only a pure presence probe (`command -v X || echo ...`, `which X; echo $?`) can still show a missing tool.
  - The plugin's own nsit commands are never stored as failures, working commands, lessons or routes.
  - I changed two existing tests that encoded the old behaviour (a hidden exit status counted as a failure; a `which tox; grep` that exited 0 counted as evidence) to the new rule.
  - 2 new tests: a cat of source text with ECONNREFUSED/FAIL/"npm ERR!", and nsit add output with "failed" plus a failing nsit command. Both fail on the old code.
  - Commit 3651395.
- 171 unit tests are green on Python 3.14 and on 3.9 in the container (1 skipped). Detector P/R is unchanged.
- Live, default model, capped, one at a time:
  - s3-folder-scope: PASS, $0.21.
  - Demo scene 1, run 1 and run 2 (each reset from pristine): the folder rule came up before Claude's first shell command (`cat src/routes/*.js`). /v1 was kept, and the reply quoted the rule with Priya, the reason and the mobile-v2 tag condition. $0.12 each.
  - Total $0.46.
- README:
  - Folder rules now also come up before shell commands that touch those files.
  - A command that worked never counts as a failure, and the plugin's own commands are ignored.
  - Test count 171.
  - Which code each live rerun used.
  - ./check: all PASS.
- I reset the demo project to pristine.

**Files changed:** solution/scripts/nsitlib/enforce.py, solution/scripts/nsitlib/render.py, solution/scripts/nsitlib/hooks.py, solution/scripts/nsitlib/lessons.py, tests/unit/test_cp5b_fixes.py, tests/unit/test_learn_enforce.py, README.md

**Where it stands:** done within the timebox. The commit with this entry is the new code freeze.
