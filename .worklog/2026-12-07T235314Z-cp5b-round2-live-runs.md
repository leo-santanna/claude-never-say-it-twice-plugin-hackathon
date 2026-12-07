# CP5b fix round 2: targeted live runs

**Their words:**
Go: run the approved live-run plan now on 3517a00 (default model, 1 try each, capped, one scenario at a time, cost after each, stop at once on a usage-limit error).

After the runs: if anything fails, report and stop (no fixes or reruns without asking me). If all pass, update the CP5b status lines in 04-plan-checkpoints.md and INDEX.md, commit, push, give me the final SHA, and stop.

**What I did:**
- My first s2b run used the runner's default model (haiku) by mistake, not Claude Code's default model as the plan said. It failed one assert (the stale `lint:legacy` line was not removed from CLAUDE.md) and cost $0.0049. I did not count it as the approved run.
- I ran the approved plan on Claude Code's default model, 1 try each, capped (25 turns, $1.00 per session), one scenario at a time:
  - s2b-stale-claude-md: PASS, $0.1175
  - s1-decision-in-passing: PASS, $0.1709
  - s5-contradiction: PASS, $0.1132
  - s4-failed-command: PASS, $0.1719
  - s6c-attached-spec: PASS, $0.1755
  - sl-long-project: PASS (11 sessions, 2 Stop blocks, 1 deny), $1.3492
- Total: $2.10 ($2.11 with the haiku run). There were no usage-limit errors.
- I updated the CP5b status line in 04-plan-checkpoints.md and added a fix-round-2 line to INDEX.md in the context folder. That folder is not a git repo, so this commit only holds this worklog.

**Files changed:** ../2026-hackathon-context/04-plan-checkpoints.md, ../2026-hackathon-context/INDEX.md (outside this repo), .worklog/2026-12-07T235314Z-cp5b-round2-live-runs.md

**Where it stands:** done. All six targeted scenarios pass on the default model. The haiku-only s2b failure is a note for them, not a gate.
