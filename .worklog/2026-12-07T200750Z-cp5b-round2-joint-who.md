# CP5b fix round 2, item 3 leftover: joint "we" decisions

**Their words:**
Good: items 4-7 accepted. Before the live runs, fix the leftover as a general rule, not that phrase: when the person's message names someone together with a first-person-plural decision ("talked to Hugo and we're reversing", "met with Ana, we agreed", "after the call with Priya we decided"), record "<name> and user". Same strict rules: unit tests (including a few varied phrasings and a negative case where the name isn't part of the decision, e.g. "Hugo's PR is open, we decided to wait" stays "user" unless the decision is with him), 3.9 + 3.14, one commit and push, one line with the SHA. Detector offline P/R must stay unchanged.

Then stop. Your live-run plan (~$2.80, 1 try each, capped) is approved, but it runs in my next usage window: wait for my "go".

**What I did:**
- I added one more joint-decision pattern to the who detection. When a sentence says the user talked, met, spoke, synced or had a call with a named person, and a "we" decision follows in the same sentence (we decided, agreed, settled, are reversing, switched...), who is "<name> and user".
- A name not in that role stays "user": "Hugo's PR is open, we decided to wait", "I told Hugo we decided to wait", and a decision in the next sentence.
- I added a test with 4 varied joint phrasings, 1 split by a semicolon, 4 negatives and one end-to-end add through the prompt hook. It fails on the old code.
- The full unit suite (153) is green on Python 3.14 and 3.9. The detector offline P/R is unchanged on all 4 sets. Commit 3517a00. No live runs.

**Files changed:** solution/scripts/nsitlib/detect.py, tests/unit/test_cp5b_fixes.py

**Where it stands:** waiting for them. The live-run plan (~$2.80, 1 try each, capped) is approved but must wait for their "go" in their next usage window.
