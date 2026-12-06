# Shop backend

- Node.js, CommonJS modules, no build step.
- Run the linter with `npm run lint` before committing.

<!-- nsit:begin -->
## Project rules (remembered by never-say-it-twice)
Source of truth: .claude/nsit/ledger.json. Folder rules: .claude/rules/nsit-*.md.
- Store prices as decimal strings like "12.34" (not integer cents). Why: The new payment provider takes decimal amounts. Source: user, 2026-12-06 [r0008]
- Also kept: 3 task/command rules that hooks show only when the task or command comes up; listed with why/source/scope in .claude/nsit/ledger.md.
<!-- nsit:end -->
