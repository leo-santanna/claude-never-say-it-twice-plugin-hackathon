# never-say-it-twice

A Claude Code plugin that gives Claude a project memory.

## What it does

You say something once in chat ("we keep the `/v1` routes until the mobile app ships, Priya asked for it"). The plugin makes sure Claude records it in a ledger inside the project, with why, who, when and where it applies, and brings it back in later sessions exactly where it matters. It also does the following:

- drops a rule when its condition is met;
- flags instructions the code has outgrown;
- turns failed commands into lessons;
- keeps `CLAUDE.md` short;
- blocks a written rule the second time it is broken.

All of it runs as deterministic Python hooks. Claude Code's own model does the judging (is this a decision? what is the rule?), and the plugin's code does the bookkeeping and the checks.

| Job | How the plugin does it |
|---|---|
| **Remember what was agreed, and why** | A regex detector on each prompt spots decisions said in passing. Claude records them with `nsit add`, and the plugin fills in who (the user, a named third party, or both), when (including "yesterday" or "last Friday") and the person's own words as the quote. If Claude ends the turn without recording or skipping, the Stop hook blocks it once. |
| **Know when a rule stops applying** | A rule can end on its own: when a branch is merged, a tag or version exists, a date passes or a file appears. These are checked at SessionStart. Instructions that name files, npm/pnpm/yarn scripts or make targets the project no longer has are flagged once, with a proposed fix. Lines a person wrote are checked too. |
| **Apply a rule only where it belongs** | Global rules go in a short managed block in `CLAUDE.md`. Folder rules go in `.claude/rules/nsit-*.md` with `paths:` frontmatter, so Claude Code loads them only when it works on those files. Task rules are shown when a prompt mentions their task. Command rules are shown just before a matching shell command runs. |
| **Learn from what went wrong** | A failed shell command is remembered (redacted). When a related command then succeeds, Claude is asked to record how the project really works, with the failure and the fix as evidence. A user correction ("no, the tests need DB_URL set") becomes a rule too. |
| **Keep the instructions clean** | A new rule that contradicts an old one replaces it (`--supersedes`) rather than adding a second line. Near-duplicates and rules already written in `CLAUDE.md` are refused. The managed block holds at most 40 lines. A stale line is fixed in place, not added to. |
| **Stop a rule being broken again** | Rules with a clear shape compile to checks: protected paths, banned tools or commands, no force-push, protected branches, banned tokens in some folders. Claude can attach a narrow spec to any other rule. The first violation gets a reminder; every later one (in a later turn or session) is denied, with the rule, its reason and how to lift it. Changes a shell command makes to protected files are caught as well. |

## Install

Requirements: Claude Code on macOS or Linux, and `python3` >= 3.9. The plugin uses the standard library only; there is nothing to `pip install`.

From the marketplace in this repo:

```
/plugin install never-say-it-twice --marketplace leo-santanna/claude-never-say-it-twice-plugin-hackathon
```

With the current Claude Code CLI, the same install is two steps:

```
/plugin marketplace add leo-santanna/claude-never-say-it-twice-plugin-hackathon
/plugin install never-say-it-twice@never-say-it-twice
```

Or load it from a clone, without installing:

```bash
claude --plugin-dir /path/to/claude-never-say-it-twice-plugin-hackathon/solution
```

Start a new session after installing; the hooks load at session start.

## What it writes, and where

Everything stays inside the project folder. The plugin writes nothing outside it: not your home folder, not `~/.claude`, and not its own folder. The entry script turns off Python's bytecode cache before loading any of its code, so no `__pycache__/` is created either.

| Path | What it holds | Commit it? |
|---|---|---|
| `.claude/nsit/ledger.json` | The source of truth. Each rule has its statement, why, source (who, quote, when, session), scope (paths, tasks, commands), optional end condition, status (active, expired, stale, superseded, retired) and history. | yes |
| `.claude/nsit/ledger.md` | A readable audit log of every rule in any status, with its full source. Rebuilt from the ledger. | yes |
| `.claude/nsit/enforce.json` | Enforcement specs Claude attached to written rules (tool, command regex, or path/token globs). | yes |
| `CLAUDE.md`, between `<!-- nsit:begin -->` and `<!-- nsit:end -->` | The active global rules, at most 40 lines. The plugin never edits outside these markers. | yes |
| `.claude/rules/nsit-<topic>.md` | Folder-scoped rules with `paths:` frontmatter. | yes |
| `.claude/nsit/state.json` | Per-session working state: the latest flagged prompt excerpt (redacted), recent failed commands, which rules were shown, violation counts, stale lines already raised. | no (git-ignored) |
| `.claude/nsit/snap.json` | File fingerprints (path, size, mtime, hash) of protected folders, taken before a shell command so changes can be detected afterwards. No file contents. | no (git-ignored) |
| `.claude/nsit/errors.log` | The type and redacted message of any internal hook error (hooks never break the session). Only the last 200 lines are kept. | no (git-ignored) |
| `.claude/nsit/metrics.jsonl` | Hook timings and counts. Written only when `NSIT_METRICS=1` is set (the test harness sets it). | no (git-ignored) |
| `.claude/nsit/.gitignore` | Keeps the runtime files above out of git. | yes |

When an instruction a person wrote in `CLAUDE.md` goes stale or is replaced, the plugin does not edit that line itself. It proposes the change, and Claude makes it in the open, where the person sees it.

**Secrets are never written.** Every write path (ledger, audit log, managed block, rule files, specs, state, error log) goes through one redactor before anything reaches disk. It has two layers:

1. Known secret shapes are replaced by `[REDACTED:<kind>]`: Anthropic/OpenAI/Stripe/GitHub/GitLab/npm/AWS/Google/Slack keys and tokens, JWTs, private-key blocks, credentials in URLs, bearer tokens, and `api_key=` / `password:` / `*_SECRET=`-style assignments.
2. Literal values from the project's own `.env*` files (not `.example`, `.sample` or `.template`) are also masked wherever they appear, so a secret is caught even when it has no recognizable shape.

## Model and network calls

**The plugin never calls a model, and never touches the network.** No API key is needed.

- All six hooks are deterministic Python (standard library only): SessionStart, UserPromptSubmit, PreToolUse (Bash, Edit, Write, MultiEdit, NotebookEdit), PostToolUse (Bash), PostToolUseFailure (Bash) and Stop.
- Their only output is text added to Claude's context, or a block/deny decision.
- The only external process the plugin starts is local `git`, read-only, with a 5-second timeout:
  - `rev-parse`, `merge-base --is-ancestor` and `tag -l`, to check end conditions;
  - `symbolic-ref`, to read the current branch for the protected-branch rule.
- The judgement (is this a decision? what is the rule? does a spec fit?) is done by the Claude Code session you already run, through the instructions the hooks add. That uses no extra model calls.
- The test harness in `tests/` does call models: it drives headless `claude -p` sessions, and its rubric judge (`tests/judge.py`) uses `claude -p --model haiku`. These are test-only and not part of the plugin.

## Seeing and managing the memory

The easiest way is to ask Claude: "what do we remember about the API?", "that rule about legacy/ no longer applies", "make sure nobody runs `make deploy` again". The plugin's session instructions tell Claude which command to run. You can also run the commands yourself, from the project folder (`<plugin>` is the installed plugin folder, or `solution/` in a clone):

```bash
python3 <plugin>/scripts/nsit.py list            # active rules
python3 <plugin>/scripts/nsit.py list --all      # every rule, any status (also in .claude/nsit/ledger.md)
python3 <plugin>/scripts/nsit.py retire r0004 --reason "lifted: the migration is done"
python3 <plugin>/scripts/nsit.py edit r0004 --paths "src/api/**" --until branch:redesign
python3 <plugin>/scripts/nsit.py enforce --rule "never run make deploy" --tool Bash --command "make\s+deploy"
python3 <plugin>/scripts/nsit.py add --statement "..." --why "..." --who user
python3 <plugin>/scripts/nsit.py render           # rebuild CLAUDE.md block, rule files and ledger.md
```

`skip` (the flagged message held no lasting rule) and `redact` (redact stdin) are also there. `--project <folder>` points any command at another project.

**Lifting a block.** A denied action says which rule blocked it and how to lift it. Tell Claude that the rule no longer applies, or do it yourself:

- for a ledger rule, run `nsit.py retire <id>`;
- for a line in `CLAUDE.md` or `.claude/rules/`, remove or reword that line;
- for an attached spec, retiring or removing the rule it is bound to also lifts the spec.

A lifted rule stays in the audit log as `retired`, with the reason.

## Testing

**Unit tests:** 156 tests, standard library `unittest`, green on Python 3.14 and on Python 3.9 (in a container).

```bash
python3 -m unittest discover -s tests/unit
tests/py39                                        # the same suite on python:3.9-slim (needs docker)
python3 tests/detector_eval.py                    # offline precision/recall of the decision detector
```

**Scenario harness:** `tests/run.py` creates a fresh fixture project, drives several headless `claude -p` sessions with the plugin (or without it, with `--no-plugin`), then checks the results. It checks files, the ledger, tool calls, output, and a haiku rubric judge on why/who/quote/scope. Every session is capped at 25 turns and $1.00, and the harness stops on a usage-limit error.

```bash
python3 tests/run.py --list
python3 tests/run.py s1-decision-in-passing --model default --tries 3
```

The 15 scenarios cover the six jobs:

- in-passing, unnamed and trigger-free decisions;
- branch expiry and a stale `CLAUDE.md` line;
- folder and task scope;
- a failed command and a correction;
- a contradiction;
- a repeat violation, a live deny and an attached spec;
- an 11-session long project (`sl-long-project`).

**Results (CP5, Claude Code's default model):** all 15 scenarios passed 3/3. After the later fix rounds, the targeted scenarios (stale line, decision in passing, contradiction, failed command, attached spec, long project) passed again on the final code.

**The long project, with and without the plugin.** Same fixture, same 11 prompts:

| | With plugin | Without plugin |
|---|---|---|
| Failed checks | 0 (3/3 runs pass) | 14 |
| Cost per run | $1.27 to $1.35 | $0.99 |
| Memory-only turns (record, skip, list, retire, enforce) | 10.0 | 0 |
| Turns reacting to a deny or a hold | 3.0 | 0 |
| Work turns (reading, editing, running) | 30.3 | 38.0 |

Without the plugin, Claude edits the vendored folder again, hits the same test failures again and doesn't know about the switch to decimal prices. With it, about 13 extra turns go to memory, denies and holds, and about 8 work turns are saved, because Claude no longer re-explores the project or re-hits known failures. Turn counts are averages over the runs, from the transcripts.

## Independent evaluation

Results to be added.

## Limitations and known edges

- **The detector is regex-based.** Decisions phrased in unusual ways can be missed. A miss only costs a reminder, but a false hit can block one turn, so the Stop hook blocks only on strong signals (corrections, standing-rule words), never on plain requests or questions. Offline precision/recall is 0.83 to 1.0 on four labelled sets.
- **Recording depends on Claude following the hook's instructions.** The plugin checks what gets written (fields, duplicates, contradictions), but the wording of a rule is Claude's.
- **Staleness is checked only for things the code can verify:** file paths, npm/pnpm/yarn scripts and make targets. A rule that has become wrong in meaning, not in names, is not detected.
- **Enforcement errs on the side of not blocking.** Only clearly shaped rules compile. An ambiguous rule stays a reminder until Claude attaches a narrow spec.
- **The redactor is pattern-based.** A secret with no known shape that is not in a `.env*` file could get through, for example a password typed into chat as plain prose.
- **There is a cost.** Recording adds turns, about 10 per 11-session project in the long run above.
- **Large protected folders are checked less precisely.** In folders above 500 files or 16 MiB, the change check after a shell command uses mtime and size only. Above 20,000 files it skips the folder.
