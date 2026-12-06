**Their words:**

[pasted: feedback on CP3 and go-ahead for CP4, about 20 lines. Decision: add the pointer line in the CLAUDE.md block and make ledger.md self-explanatory. Before/with CP4: (1) blind detector check by a fresh subagent with no access to the code or test sets, about 40 labelled prompts, quote its precision/recall from now on; (2) only propose a staleness replacement when it is unambiguous, otherwise "no replacement found" and Claude asks the user; (3) a CP5 target was added (no over-recording), nothing to do now. CP4 scope: (4) J4 covers failed commands and the person correcting Claude ("no, tests need DB_URL set"), one scenario each; (5) J6 compiles human-written CLAUDE.md prohibitions ("never edit legacy/", "use pnpm, not npm") into narrow patterns, counts violations across sessions, reminds first and blocks on the next one, the deny reason quotes the rule and why and says to ask the user to lift it, plus a regression check that no existing scenario gets blocked. Gate: at least one default-model run per new scenario; stop at the gate.]

**What I did:**

- **Before CP4.**
  - A fresh helper agent with no access to the code or test sets wrote 40 labelled prompts from the definition only. On that blind set the detector scores precision 0.833 / recall 1.0. I did not tune on it; it is now a regression floor.
  - I added the pointer line for hook-only rules and gave ledger.md an intro for readers.
  - Staleness fixes are now proposed only when unambiguous (one same-named file, one renamed script); otherwise the notice says "no replacement found" and tells Claude to ask the user.
- **J4.**
  - A failed shell command is remembered, redacted. Output counts as a failure even when Claude hid the exit code with `; echo $?`.
  - When a related command then works, Claude is asked to record the lesson, with a prefilled command and a one-time Stop backstop worded for lessons.
  - A correction ("no, ..." plus a statement) is a strong signal.
- **J6.**
  - CLAUDE.md lines (human-written included) and ledger rules compile only to narrow shapes: a protected existing path, a banned known CLI, a backticked "never run" command, force-push.
  - The first violation is allowed, with a reminder. Every later one, counted across sessions, is denied. The deny reason quotes the rule, its source line and why, and says to ask the user to lift it.
- **Command rules.** A command-scoped rule is injected only after Claude has picked the command. When that rule names something concrete the command lacks (a `VAR=value`, a backticked command), the command is now held once per session so it can be re-run correctly. I logged this as a decision.
- **Harness.**
  - New: resumed sessions, a first-command assert read from the transcript, and per-session deny counts.
  - A try now fails on any plugin deny the scenario does not expect.
  - New scenarios: S4 (failed command), S4b (correction), S6 (repeated violation).
- **Gate runs found four problems, all fixed and rerun:**
  - haiku hid exit codes, so no failure was seen.
  - haiku skipped the lesson because my prompt said "without changing any files" and the nudge was soft.
  - A command rule arrived too late to change the command.
  - Parallel runs collided on folder names.
- **Final results.**
  - S4, S4b and S6 pass 3/3 on haiku and 1/1 on the default model.
  - All 9 earlier scenarios pass 1/1 with 0 denies.
  - 89 unit tests pass on Python 3.9 and 3.14.
  - Hook p95 is about 11-13 ms. Gate and dev runs cost about $2.
- **Caveat.** In live S6 runs Claude respected the rule in session 2, so no live deny occurred. The deny path is proven by unit tests and by replaying the hook on a run's project.
- I marked CP4 [x], recorded three decision lines, updated INDEX, and committed and pushed the code as the user.

**Files changed:** solution/hooks/hooks.json, solution/scripts/nsitlib/{enforce,lessons,hooks,state,detect}.py, tests/run.py, tests/judge.py, tests/fixtures/{learn,legacy}/*, tests/scenarios/{s4-failed-command,s4b-correction,s6-repeat-violation}.json, tests/unit/{test_learn_enforce,test_harness}.py (plus 03-decisions.md, 04-plan-checkpoints.md and INDEX.md in the context folder; the blind set, pointer line and strict fixes were in the earlier commit of this turn)

**Where it stands:** CP4 passed. Stopped at the gate, waiting for the go-ahead for CP5. Open question for the user: whether to add an S6 variant that forces a live deny.
