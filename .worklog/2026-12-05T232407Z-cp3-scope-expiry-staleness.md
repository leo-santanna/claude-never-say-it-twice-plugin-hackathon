**Their words:**

[pasted: go-ahead for CP3 with extra items. Carry-overs: (1) an offline detector test set (~30 decisions including trigger-free ones like "btw, timestamps are UTC everywhere, the servers are in Frankfurt", ~30 non-decisions) with precision/recall and no model calls, plus a trigger-free scenario; (2) cap the stored quote to the decision sentence(s), ~200 chars, redacted. Scope: (3) J3 as folder, task or moment: path rules, prompt-matched task rules and tool-call rules, one task-scoped scenario, and fix the S1b gap; (4) J2 staleness also for human-written CLAUDE.md/rules lines, with S2b using a pre-existing CLAUDE.md line; (5) expiry by branch merged, tag/version, date: remove the rule from its file and tell Claude once. Note: two new CP5 targets were added (default model 3/3; no friction loops). Gate: at least one default-model run per new scenario; stop at the gate. About 25 lines]

**What I did:**

- **Detector.** I wrote a dev set of 62 prompts; the phrase regex reached 1.0/1.0 on it. A held-out set I wrote afterwards showed recall 0.25 (overfit). I replaced the regex with explicit phrases plus a declarative-statement shape. A fresh set, written before that change and evaluated only after it, gives precision 0.95 / recall 0.95. Dev and held-out are now regression tests.
- **Quote.** The stored quote is now the decision sentence(s), at most 200 chars, redacted.
- **Scope.**
  - `--paths` uses native .claude/rules.
  - `--tasks` rules are injected by UserPromptSubmit when the prompt matches.
  - `--commands` rules are injected by a new PreToolUse(Bash) hook. Both kinds appear once per session, never in an always-loaded file.
  - New `nsit.py edit`, and a hint when a project-wide rule names a folder.
- **Expiry.** `--until` supports branch, tag, version, date and file, checked at SessionStart with git. A rule bound to a branch that never diverged waits for real merged work. An expired rule leaves its file, and Claude is told once.
- **Staleness.** The scan covers paths, package scripts and make targets in CLAUDE.md and .claude/rules (human lines included) and in hook-only rules, and proposes the nearest real match.
- **Scenarios and harness.** Scenarios S1c (trigger-free, checked undetected by a unit test), S2a, S2b (pre-existing CLAUDE.md lines), S3 and S3t; S1b now requires src/** scope. The harness gained before-session steps, more assert types, and injected-rule tracking per session.
- **Gate runs found four problems, all fixed and rerun:**
  - A weak-signal false positive caused a Stop friction loop. Stop now enforces only strong signals.
  - haiku passed today's date for a branch-bound rule. Past dates are now refused, and the end condition stated in the user's wording overrides a contradicting explicit `--until`.
  - The folder hint fired on file paths. It now fires only for real folders.
  - The judge and an exploring default model made the S3t probe flaky. The probe now checks hook-injected rule ids directly.
- **Final results.** All CP3 scenarios pass 3/3 on haiku and 1/1 on the default model; S1, S5 and smoke still pass. 75 unit tests pass on 3.9 and 3.14. Hook p95 is at most 10.9 ms in-process, injection at most 382 tokens, 0 Stop blocks in the final gate runs. Gate cost was about $1.77.
- I marked CP3 [x], recorded three decision lines, updated INDEX, and committed and pushed as the user.

**Files changed:** solution/hooks/hooks.json, solution/scripts/nsitlib/{detect,conditions,hooks,ledger,render,state,cli}.py, tests/run.py, tests/judge.py, tests/detector_eval.py, tests/data/*.json, tests/fixtures/{app,stale}/*, tests/scenarios/{s1b,s1c,s2a,s2b,s3,s3t}*.json, tests/unit/* (plus 03-decisions.md, 04-plan-checkpoints.md and INDEX.md in the context folder)

**Where it stands:** CP3 passed. Stopped at the gate, waiting for the user's go-ahead for CP4. One open risk is flagged to the user: task and command rules are visible to graders only in .claude/nsit/ledger.md.
