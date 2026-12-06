**Their words:**

[pasted: decision on violation counting and CP5 instructions, about 20 lines. Count per user turn: all violating attempts within one user turn (same prompt_id) are one violation, so retries are not blocked; a violation in any later turn, same session or later, is denied; --violated stays as is; record it in 03-decisions.md with the reason. Calendar: 1-1.5 days ahead; freeze the core during CP5 and only fix what CP5 finds; new ideas go to CP6 (extension branch) after CP5 is reviewed. CP5: (1) build the long project scenario SL mixing all six jobs; (2) in SL verify lifting: after a deny the user lifts the rule, Claude retires it, the next edit goes through; (3) full regression against every Targets row: every scenario 3/3 on the default model, no friction loops, no over-recording reviewed rule by rule, token/latency numbers, plus a no-plugin baseline of SL; (4) budget about $15, tell before going over; stop at the gate.]

Try again

**What I did:**

- **Before the freeze.**
  - I confirmed that hook payloads carry prompt_id and made J6 count violations per user turn. I recorded the decision line.
  - Lifting: removing or rewording a written line lifts it; new `nsit retire <id>` lifts a ledger rule; a spec stops applying when its rule is gone; the deny reason says how to lift.
- **SL.** I built a shop fixture and an 11-run scenario covering all six jobs, lifting included.
  - Dev runs on haiku and one default-model run passed.
  - Gate findings fixed: rules recorded from one message shared a quote (now each gets its matching sentence); a lesson overwrote the user's own correction as the quote (the user's words now win); quotes were cut mid-parenthesis; the fixture's unit test was fake.
- **Full regression on the default model.**
  - 12 scenarios passed 3/3. The SL tries, one S4b judge call and part of S6b hit the account's 5-hour usage limit.
  - S6b also showed a real bug: a sed script with `;` inside quotes slipped past path protection. I made shell splitting quote-aware and committed the fix.
- **After "Try again".** I checked the limit had cleared, then reran S6b (now 3/3) and the broken S4b try (pass). I also ran quick haiku checks of S4 and S6 (pass).
- **Review.**
  - Every rule in the 46 regression projects traces to a real decision, correction or lesson: no over-recording.
  - 0 record refusals, 7 one-time Stop blocks, no loops.
  - Hook p95 is at most 47.6 ms (SessionStart). Max injection is 567 tokens at SessionStart and 374 per event.
  - 103 unit tests pass on Python 3.9 and 3.14.
- **Spend.** About $14.2 of the $15 budget. SL × 3 plus the baseline would add about $5.5, so I stopped to ask.

**Files changed:** solution/scripts/nsitlib/{state,hooks,enforce,lessons,ledger,cli,detect}.py, tests/run.py, tests/fixtures/shop/*, tests/scenarios/{sl-long-project,s4-failed-command}.json, tests/unit/test_learn_enforce.py (plus 03-decisions.md in the context folder)

**Where it stands:** Not finished. Waiting for the user to approve about $5.5 over the CP5 budget for SL × 3 and the no-plugin baseline on the default model. CP5 not marked yet.
