# CP7 part 2: README for readers with no AI background

**Their words:**
[pasted: CP7 part 2 brief, about 15 lines. Rewrite the README for readers with no AI or Claude Code background (a new project rule logged in 03-decisions.md), keeping every technical fact, docs only. Structure: title plus one plain sentence; "The problem"; "What it does for you" as everyday outcomes with one small concrete example; "How it works, in plain words"; a short glossary; Install with one sentence on what a marketplace is; "What it writes, and where" with plain names first; "Under the hood" with the per-job technical table; then model/network calls, memory commands, testing and results, the independent-evaluation placeholder and limitations, all readable by a non-expert. As short as possible, understandable within the first screen. Run ./check, commit, push, give the SHA and stop.]

**What I did:**
- I rewrote README.md in the requested order. The first screen now holds the title sentence, the problem, six everyday outcomes and an example (a decision said in passing on Monday, applied on Thursday with the reason and who asked).
- I added a plain "How it works" paragraph and an 8-word glossary (Claude Code, plugin, session, CLAUDE.md, rule, lesson, hook, ledger), and one sentence on what a marketplace is.
- The file table now leads with plain names (the ledger, the readable log, block rules, working notes...) and then the paths.
- I kept every technical fact: the per-job table moved to "Under the hood", and the hook list, git commands, secret filter, commands, test numbers and limitations are reworded. Jargon (regex, deterministic, frontmatter, supersede, redacted, turns) is explained or replaced. The detector figures are now in words: 83-100% of flags are right, and 95-100% of real decisions are caught (same eval numbers as before).
- The model/network section keeps the same facts, now titled "AI and internet use (model and network calls)".
- ./check: all PASS. No code changes.

**Files changed:** README.md

**Where it stands:** done. The "Independent evaluation" section still waits for their numbers.
