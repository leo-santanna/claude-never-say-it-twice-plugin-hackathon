# CP5: stricter judge, guard cap, overhead, confirmation run

**Their words:**

> Approved: one confirmation SL try on the default model (~$1.3). Before running it:
>
> 1. Judge strictness: the judge passed a quote that doesn't support its rule, 3 times. Make it also check that the quote actually supports the statement and the why (same haiku call, no extra cost). Re-judge the 3 earlier SL ledgers offline: they must now fail on that lesson. Add that as a judge test.
> 2. Guard cost on large trees: hashing every protected file on every Bash command won't scale (e.g. a protected vendor/ with thousands of files). Add a cap: above N files or M total bytes, fall back to mtime+size only. Unit test it on a generated large tree and report the p95 there.
> 3. Overhead breakdown: from the existing SL logs (no new runs), say where the ~30% extra turns come from: record commands, deny, hold, Stop block, anything else. One short table.
>
> Then run the single SL confirmation try. If it passes with the new quote assert and the stricter judge, mark CP5 [x], update INDEX.md, commit, push and stop. If it fails, report and stop: no reruns without asking me.

**What I did:**

- **Judge.** The rubric has a new check, `quote_supports`. Any failed check now fails the verdict, even when the model says "pass": true.
  - I re-judged the 3 earlier SL ledgers with haiku, about $0.03 each. All 3 now fail on r0005.
  - I added judge fixtures for a bad and a good quote, plus `tests/judge_cases.py`, a live haiku check of both.
  - That check's first call on the bad fixture returned an empty reply that cost $0.40. A repeat call failed it correctly at $0.03. The judge now reports subtype and turns when a reply has no JSON.
  - I added a zero-cost unit test with a mocked reply.
- **Guard cap.** Above 500 files or 16 MiB in a protected target, the guard compares mtime and size only, with no hashing. Above 20,000 files it skips the target.
  - Test on a generated `vendor/` of 5,000 files: hook p95 is 88.7 ms locally and 153 ms in the Python 3.9 container.
  - At the cap (500 files, 14.6 MiB, hashed), hook p95 is 68 ms.
- **Overhead.** I classified the turns in the existing SL transcripts. No new runs.
- **Confirmation run.** I ran SL once on the default model: PASS, $1.34.
  - The lesson quote is now "`npm test` failed (ECONNREFUSED ...); `sh scripts/test.sh` worked".
  - The stricter judge passed.
- I marked CP5 [x] in 04-plan-checkpoints.md, updated INDEX.md, committed and pushed.

**Files changed:**

- tests/judge.py, tests/judge_cases.py (new), tests/data/judge/ (new)
- tests/unit/test_harness.py, tests/unit/test_guard.py
- solution/scripts/nsitlib/guard.py
- ../2026-hackathon-context/04-plan-checkpoints.md, ../2026-hackathon-context/INDEX.md

**Where it stands:** CP5 is done and I've stopped. CP5b comes next, from the strategy session.
