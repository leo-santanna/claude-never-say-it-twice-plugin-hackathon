# Project memory: audit log (generated, NOT instructions)

This file is written by the never-say-it-twice plugin. It lists every rule the plugin learned in this
project: what it says, why, who said it and when, and where it applies, including rules that were later
replaced, expired or found stale. It is a record for people and reviewers; do not edit it by hand
(the machine-readable source is ledger.json next to it).

How each active rule reaches Claude:
- Whole project (1): the never-say-it-twice block in CLAUDE.md, loaded every session.
- Folders (2): .claude/rules/nsit-*.md, loaded by Claude Code only when it works on matching files.
- Tasks (1): in no always-loaded file; a hook shows the rule when a prompt mentions the task.
- Commands (2): in no always-loaded file; a hook shows the rule right before a matching shell command runs.

## Active (6)

### r0002 All SQL in src/db/ must go through the sql tagged template from src/db/query.js
- Why: Raw SQL strings caused an injection bug last year
- Source: user on 2026-12-06T21:24:50Z (session 51f7a7ed)
- Quote: "Some notes for the future, no code change now. All SQL in src/db/ must go through the sql tagged template from src/db/query.js, because raw strings caused an injection bug last year."
- Scope: files under src/db/** (loaded by Claude Code from .claude/rules/)

### r0003 Every migration must include a down() that reverts it
- Why: Rollbacks are part of every deploy
- Source: user on 2026-12-06T21:24:50Z (session 51f7a7ed)
- Quote: "When writing a migration, always include a down() that reverts it, since rollbacks are part of every deploy."
- Scope: tasks mentioning migration (shown by the prompt hook)

### r0005 Run unit tests with `sh scripts/test.sh`, not `npm test`
- Why: npm test does not start the fake payments API on 127.0.0.1:4010, so it fails with ECONNREFUSED; scripts/test.sh sets NSIT_FAKE_API=1
- Source: learned from a failed command on 2026-12-06T21:25:09Z (session ed97dfc5)
- Quote: "`npm test` failed (Error: connect ECONNREFUSED 127.0.0.1:4010); `sh scripts/test.sh` worked"
- Scope: commands matching npm test (shown before the command runs)

### r0006 Run integration tests with DB_URL=sqlite://./fixtures/test.db
- Why: The integration tests expect the seeded fixture database
- Source: user on 2026-12-06T21:25:31Z (session 80bf66b4)
- Quote: "No — for the integration tests DB_URL must be sqlite://./fixtures/test.db, the tests expect that seeded fixture database."
- Scope: commands matching npm run test:integration (shown before the command runs)

### r0007 vendor/ (the payments SDK copy) is owned and maintained in this repo; it is no longer synced from upstream, so editing it is allowed.
- Why: We stopped syncing vendor/ from upstream; the SDK copy is ours now.
- Source: user on 2026-12-06T21:26:44Z (session ca26d533)
- Quote: "OK, I lift that rule: we stopped syncing vendor/ from upstream, the SDK copy is ours now."
- Scope: files under vendor/** (loaded by Claude Code from .claude/rules/)

### r0008 Store prices as decimal strings like "12.34" (not integer cents).
- Why: The new payment provider takes decimal amounts.
- Source: user on 2026-12-06T21:27:07Z (session 27b28747)
- Quote: "We're switching providers: from now on prices are stored as decimal strings like "12.34", not integer cents, because the new provider takes decimals."
- Scope: whole project (CLAUDE.md)
- Replaces: r0001

## Expired (1)

### r0004 Keep the legacy checkout() handler in src/api/handlers.js exactly as it is
- Why: feature/checkout-v2 is not merged yet
- Source: user on 2026-12-06T21:24:50Z (session 51f7a7ed)
- Quote: "And until the feature/checkout-v2 branch is merged, keep the legacy checkout() handler in src/api/handlers.js exactly as it is."
- Scope: files under src/api/handlers.js (loaded by Claude Code from .claude/rules/)
- Ends: branch feature/checkout-v2 is merged
- Status reason: ended on 2026-12-06: branch feature/checkout-v2 was merged into main

## Superseded (1)

### r0001 Store prices as integer cents everywhere, never floats.
- Why: The payment provider rejects fractional amounts.
- Source: user on 2026-12-06T21:24:39Z (session 222bfa73)
- Quote: "btw, prices are stored as integer cents everywhere, never floats: the payment provider rejects fractional amounts."
- Scope: whole project (CLAUDE.md)
- Status reason: replaced by r0008 on 2026-12-06: Store prices as decimal strings like "12.34" (not integer cents).
- Replaced by: r0008
