# never-say-it-twice

An add-on for Claude Code that gives the AI coding assistant a lasting memory of your project, for anyone who works with it and is tired of repeating themselves.

## The problem

AI coding assistants forget everything when a session ends, so you explain the same things again and again. The notes you write for them go out of date as the code changes, and then they mislead the assistant. And when something goes wrong, the assistant has no memory of it, so it makes the same mistake next time.

## What it does for you

- **Remembers what the team decided, why, and who decided it**, even when it was said in passing.
- **Forgets a rule once it no longer applies**, for example when a piece of work is finished or a date has passed.
- **Notices instructions that went out of date**, such as a note that points to a file that no longer exists, and offers a fix.
- **Remembers what went wrong and how it was fixed**, so the same mistake isn't repeated.
- **Keeps the notes short and tidy**: a new decision replaces the old one instead of contradicting it, and nothing is written twice.
- **Stops a rule from being broken again**: the second time, it blocks the action instead of just reminding.

**Example.** On Monday you mention, in passing: *"Let's keep the old `/v1` web addresses until the mobile app ships; Priya asked for it, because older phones still use them."* On Thursday, in a new session, the assistant starts to remove them. It now sees that rule first, with the reason and who asked for it, and leaves them alone. Once the mobile app ships (say, when its release tag appears in git), the rule ends on its own.

## How it works, in plain words

The plugin watches the conversation and what the assistant does. When you state a decision, it makes sure the assistant writes it down, together with the reason and who decided. The notes are kept in files inside your project. Each time, the assistant is shown only the notes that matter for what it is doing right now: one folder's rules when it works in that folder, one command's rules just before it runs that command. If the assistant is about to break a rule a second time, the plugin can stop the action.

Everything runs on your own machine. The plugin makes no AI or internet calls of its own, and it never saves passwords or keys.

## A few words we use

- **Claude Code**: Anthropic's AI coding assistant, which works in your terminal or editor.
- **Plugin**: an add-on that extends Claude Code; this project is one.
- **Session**: one conversation with the assistant, from start to finish. Without a plugin like this, nothing carries over to the next one.
- **CLAUDE.md**: a plain text file in your project that Claude Code reads at the start of every session; the usual place for project instructions.
- **Rule**: one thing the team decided ("use pnpm, not npm"), stored with its reason, who said it, when, and where it applies.
- **Lesson**: a rule learned from a mistake ("the tests only run with `sh scripts/test.sh`; `npm test` fails here").
- **Hook**: a small program Claude Code runs at fixed moments: when a session starts, when you send a message, before and after the assistant runs a command, and when it finishes a reply.
- **Ledger**: the plugin's notebook of all rules, past and present.

## Install

You need Claude Code on macOS or Linux, and Python 3.9 or newer. Nothing else needs installing.

A **marketplace** is simply a list of plugins that Claude Code can install from; this GitHub repository is one. In Claude Code, type:

```
/plugin install never-say-it-twice --marketplace leo-santanna/claude-never-say-it-twice-plugin-hackathon
```

With the current Claude Code version, the same install is two steps:

```
/plugin marketplace add leo-santanna/claude-never-say-it-twice-plugin-hackathon
/plugin install never-say-it-twice@never-say-it-twice
```

Or try it from a downloaded copy, without installing:

```bash
claude --plugin-dir /path/to/claude-never-say-it-twice-plugin-hackathon/solution
```

Start a new session after installing; the plugin loads when a session starts.

## What it writes, and where

Everything stays inside your project folder. The plugin writes nothing anywhere else: not in your home folder, not in Claude Code's own settings folder (`~/.claude`), and not in its own folder. It even turns off Python's habit of saving compiled copies of its code (`__pycache__/`).

| What | Where | Holds | Share with the team (commit to git)? |
|---|---|---|---|
| The ledger | `.claude/nsit/ledger.json` | The master list of every rule: what it says, why, who said it, their own words, when, where it applies, when it ends, its status (active, expired, stale, replaced, retired) and its history. | yes |
| The readable log | `.claude/nsit/ledger.md` | The same rules, every status, with their full source, written for people. Rebuilt from the ledger. | yes |
| Block rules | `.claude/nsit/enforce.json` | Exact checks the assistant attached to written rules (which command or which files and text are not allowed). | yes |
| The short summary | `CLAUDE.md`, between `<!-- nsit:begin -->` and `<!-- nsit:end -->` | The rules that apply everywhere, at most 40 lines. The plugin never edits outside these markers. | yes |
| Folder rules | `.claude/rules/nsit-<topic>.md` | Rules for one folder, with a header listing the folders, so Claude Code reads them only when it works there. | yes |
| Working notes | `.claude/nsit/state.json` | Per-session notes: an excerpt of the last message that looked like a decision (secrets removed), recent failed commands, which rules were already shown, how often each rule was broken, which out-of-date lines were already raised. | no (kept out of git) |
| File check | `.claude/nsit/snap.json` | A fingerprint of each protected file (name, size, time changed, checksum), taken before a command runs, so changes can be spotted afterwards. No file contents. | no (kept out of git) |
| Error log | `.claude/nsit/errors.log` | The kind and message of any internal error, with secrets removed; the plugin never interrupts your session. Only the last 200 lines are kept. | no (kept out of git) |
| Timings | `.claude/nsit/metrics.jsonl` | How long each step took, and counts. Written only in our test setup (`NSIT_METRICS=1`). | no (kept out of git) |
| Git settings | `.claude/nsit/.gitignore` | Keeps the working files above out of git. | yes |

When a line *you* wrote in `CLAUDE.md` goes out of date or is replaced, the plugin doesn't change it on its own. It proposes the change, and the assistant makes it in the open, where you see it.

**Passwords and keys are never saved.** Everything the plugin writes (each file above) first goes through one filter that hides secrets. It hides them in two ways:

1. It recognises common secret formats and replaces them with `[REDACTED:<kind>]`: keys and tokens from Anthropic, OpenAI, Stripe, GitHub, GitLab, npm, AWS, Google and Slack; login tokens (JWT, "Bearer"); private key files; passwords inside web addresses; and settings such as `api_key=`, `password:` or `*_SECRET=`.
2. It also reads the actual values in your project's `.env` files (not the `.example`, `.sample` or `.template` ones) and hides those wherever they appear, even if they look like ordinary text.

## Beyond the six jobs

- **Protected files are checked after every shell command**, whether it worked or failed. A file nobody may edit is caught even when a script or another program changed it, not only when the assistant edits it directly.
- **Your real `.env` values are hidden** in everything the plugin writes, even when they don't look like keys.
- **Any rule can get an automatic check.** When a rule is too loosely worded for the plugin to turn into a check, the assistant can attach a narrow one (a command or a set of files). The plugin only accepts it if it is narrow enough.
- **An out-of-date line is raised once**, not every session. It comes up again only if the line, or what it points to, changes.
- **It pays for itself.** In the 11-session test project it costs about 30% more and avoids 14 mistakes (see "Testing").

## Under the hood

The plugin is a set of hooks written in Python, using only Python's built-in library. They follow fixed rules in code (no AI), so the same input always gives the same result. Deciding what a message means (is this a decision? what exactly is the rule?) is left to the Claude Code session you are already running, guided by the instructions the hooks add to it.

| Job | How the plugin does it |
|---|---|
| **Remember what was agreed, and why** | A text-pattern check on each message spots decisions said in passing. The assistant records them with `nsit add`, and the plugin fills in who (you, someone you named, or both of you), when (including "yesterday" or "last Friday") and your own words as the quote. If the assistant finishes its reply without recording or dismissing it, the Stop hook sends it back once. |
| **Know when a rule stops applying** | A rule can end on its own: when a git branch is merged, a release tag or version exists, a date passes or a file appears. This is checked when a session starts. Instructions that name files, npm/pnpm/yarn scripts, or make, Taskfile or justfile targets the project no longer has are raised once, with a proposed fix. Lines people wrote are checked too. |
| **Apply a rule only where it belongs** | Rules for everywhere go in a short block in `CLAUDE.md`. Folder rules go in `.claude/rules/nsit-*.md` with a header listing their folders (`paths:`), so Claude Code loads them only for those files. Claude Code does that only when its own file tools open a file, so the plugin also shows a folder's rules (any `.claude/rules` file, including ones people wrote) just before a shell command that reads, changes or deletes files there (`cat src/routes/*.js`, `git rm`, `sed -i`), once per session. Task rules are shown when a message mentions their task. Command rules are shown just before a matching command runs. |
| **Learn from what went wrong** | A failed command is remembered (secrets removed), but only with a real failure signal: an error message, "command not found", or a presence check (`which`, `command -v`, `--version`) that failed on its own. A search that simply found nothing doesn't count, a command that worked never counts as a failure whatever it prints, and the plugin's own commands are ignored. When a related command then works, the assistant is asked to record how the project really works, with the failure and the fix as evidence. If no failure was seen, the lesson quotes the command that worked and says the failure was not observed; nothing is invented. Before recording that a tool is not installed, the assistant is told to check the project's own environment first (`.venv/bin`, `node_modules/.bin`, lock and config files). A correction from you ("no, the tests need DB_URL set") becomes a rule too. |
| **Keep the instructions clean** | A new rule that contradicts an old one replaces it (`--supersedes`) instead of adding a second line. Near-duplicates, and rules already written in `CLAUDE.md`, are refused. The block in `CLAUDE.md` holds at most 40 lines. An out-of-date line is fixed where it is, not added to. |
| **Stop a rule being broken again** | Rules with a clear shape become automatic checks: files nobody may edit, tools or commands not to use, no force-push, branches not to commit to directly, text not allowed in some folders. For any other rule, the assistant can attach a narrow check. The first break gets a reminder; every later one (in a later message or session) is blocked, with the rule, its reason and how to lift it. Changes a command makes to protected files are caught as well. |

## AI and internet use (model and network calls)

**The plugin never calls an AI model and never connects to the internet.** It needs no API key.

- All six hooks follow fixed rules in code, using only Python's built-in library:
  - SessionStart (a session starts);
  - UserPromptSubmit (you send a message);
  - PreToolUse (before the assistant runs a command or edits a file: Bash, Edit, Write, MultiEdit, NotebookEdit);
  - PostToolUse and PostToolUseFailure (after a command works or fails: Bash);
  - Stop (the assistant finishes its reply).
- All they do is add text for the assistant to read, or block an action.
- The only other program the plugin runs is `git`, on your machine, to read information (never to change anything), with a 5-second time limit:
  - `rev-parse`, `merge-base --is-ancestor` and `tag -l`, to check whether a rule's end condition is met;
  - `symbolic-ref`, to see which branch you are on, for "don't commit to this branch" rules.
- Judgement calls (is this a decision? what is the rule? does a check fit?) are made by the Claude Code session you already run, following the hooks' instructions. That adds no AI calls of its own.
- Only our test tools in `tests/` call AI models: they run Claude Code without a screen (`claude -p`), and a grader (`tests/judge.py`) uses the small Haiku model (`claude -p --model haiku`). They are for testing only and are not part of the plugin.

## Seeing and managing the memory

The easiest way is to ask the assistant: "what do we remember about the API?", "that rule about legacy/ no longer applies", "make sure nobody runs `make deploy` again". The plugin tells it which command to run. You can also run the commands yourself from your project folder (`<plugin>` is where the plugin is installed, or `solution/` in a downloaded copy):

```bash
python3 <plugin>/scripts/nsit.py list            # rules in force
python3 <plugin>/scripts/nsit.py list --all      # every rule, any status (also in .claude/nsit/ledger.md)
python3 <plugin>/scripts/nsit.py retire r0004 --reason "lifted: the migration is done"
python3 <plugin>/scripts/nsit.py edit r0004 --paths "src/api/**" --until branch:redesign
python3 <plugin>/scripts/nsit.py enforce --rule "never run make deploy" --tool Bash --command "make\s+deploy"
python3 <plugin>/scripts/nsit.py add --statement "..." --why "..." --who user
python3 <plugin>/scripts/nsit.py render           # rebuild the CLAUDE.md block, folder rules and ledger.md
```

Also available: `skip` (the last flagged message held no lasting rule) and `redact` (hide secrets in text you pipe in). `--project <folder>` points any command at another project.

**Lifting a block.** A blocked action says which rule blocked it and how to lift it. Tell the assistant the rule no longer applies, or do it yourself:

- for a rule in the ledger, run `nsit.py retire <id>`;
- for a line in `CLAUDE.md` or `.claude/rules/`, remove or reword that line;
- a check the assistant attached is lifted along with the rule it belongs to.

A lifted rule stays in the readable log as `retired`, with the reason.

## Testing

**Unit tests** check each piece of the code on its own. There are 171, and they pass on Python 3.14 and on Python 3.9 (in a container).

```bash
python3 -m unittest discover -s tests/unit
tests/py39                                        # the same tests on Python 3.9 (needs docker)
python3 tests/detector_eval.py                    # how well the decision spotter does on labelled examples
```

**Scenario tests** check the whole thing with the real assistant. `tests/run.py` creates a fresh sample project and runs several real Claude Code sessions on it, with the plugin (or without it, using `--no-plugin`). Then it checks the files, the ledger, the commands run and the replies, and has a Haiku grader check each rule's reason, who, quote and scope. Every session is capped at 25 steps and $1.00, and the run stops at once if the account's usage limit is reached.

```bash
python3 tests/run.py --list
python3 tests/run.py s1-decision-in-passing --model default --tries 3
```

The 15 scenarios cover the six jobs:

- decisions said in passing, without naming who, and without trigger words;
- a rule that ends when a branch is merged, and an out-of-date `CLAUDE.md` line;
- folder rules and task rules;
- a failed command and a correction;
- a decision that contradicts an older one;
- a rule broken again, a live block, and a check the assistant attached;
- a long project over 11 sessions (`sl-long-project`).

**Results** (Claude Code's default model): in the full test round, all 15 scenarios passed 3 times out of 3. After the later fixes, the scenarios they touched (out-of-date line, decision in passing, contradiction, failed command, attached check, long project) were rerun once each and all passed. That rerun used the code just before the last small fixes (secrets removed from the error log, no `__pycache__`, stricter evidence for lessons, folder rules before shell commands, no false failures), which are covered by unit tests. The failed-command and folder-rule scenarios were then run once more on the newer code, and passed.

**The long project, with and without the plugin.** Same sample project, same 11 messages:

| | With plugin | Without plugin |
|---|---|---|
| Failed checks | 0 (3 of 3 runs pass) | 14 |
| Cost per run | $1.27 to $1.35 | $0.99 |
| Steps spent on memory (record, skip, list, retire, enforce) | 10.0 | 0 |
| Steps spent reacting to a block or a held command | 3.0 | 0 |
| Steps spent on the work itself (reading, editing, running) | 30.3 | 38.0 |

In short: the plugin costs about 30% more per run, and in exchange the 14 mistakes made without it don't happen.

Without the plugin, the assistant edits the folder it was told not to touch again, hits the same test failures again, and doesn't know prices switched to decimals. With it, about 13 extra steps go to memory and blocks, and about 8 work steps are saved, because the assistant no longer re-explores the project or repeats known failures. Step counts are averages over the runs, counted from the session records.

## Independent evaluation

To test the plugin the way the judges will, a separate Claude session that had never seen this code wrote its own tests from the challenge brief alone. It ran them on a project the plugin had never seen (an open-source Python library), with the plugin installed from this repository and nothing else loaded. Each test ran 3 times, over three rounds; after each round we fixed what it found, and the last round re-ran the tests those fixes touched.

Final results: remembering a decision with who and why, 3 of 3. A rule ending by itself, and an out-of-date note fixed, 3 of 3. A rule applied only in its folder, 3 of 3. Learning from what went wrong, 3 of 3. Replacing a contradicted decision, 3 of 3. Blocking a rule broken again, 3 of 3. A fake secret mentioned in chat was never saved, 3 of 3. A longer five-session project passed every check that came up; one step was never attempted by the assistant, so the block could not be tested there.

What these rounds caught and we fixed: an out-of-date note raised in almost every session (62 of 65, now 0); reasons that only repeated the rule (now recorded as 'not stated' or clearly marked as inferred); who decided recorded inconsistently (now always the person named, or 'user'); and extra steps after plain questions (5 sessions, now 2).

## Limitations

- **Spotting decisions uses text patterns, not understanding.** Unusual wording can be missed. A miss only costs a reminder, while a false alarm would interrupt you, so the plugin only insists on clear cases (corrections, words like "always", "never", "from now on"), never on plain requests or questions. On four sets of labelled examples, it is right 83% to 100% of the time when it flags something, and catches 95% to 100% of the real decisions.
- **Recording depends on the assistant following instructions.** The plugin checks what gets written (all fields present, no duplicates, no contradictions), but the wording of a rule is the assistant's.
- **Out-of-date checks only cover what code can verify:** file names, npm/pnpm/yarn scripts, and make, Taskfile and justfile targets. A rule that is still correctly worded but no longer true is not detected.
- **Blocking errs on the side of caution.** Only clearly shaped rules become automatic checks. An ambiguous rule stays a reminder until the assistant attaches a narrow check.
- **A lesson is only as accurate as the assistant's own investigation:** if it concludes something wrong (for example, that a tool is missing when it isn't), that conclusion can be recorded.
- **The secret filter works by recognising formats.** A secret in no known format that isn't in a `.env` file could slip through, for example a password typed into the chat as ordinary words.
- **There is a cost.** Recording takes extra steps: about 10 over the 11-session project above.
- **Very large protected folders are checked less precisely.** Above 500 files or 16 MB, the check after a command compares only file size and time changed. Above 20,000 files it skips the folder.
