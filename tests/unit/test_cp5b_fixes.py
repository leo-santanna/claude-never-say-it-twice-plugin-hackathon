"""CP5b fix round: stale-line nagging, lessons without a failure, why/who/when from the user's words, one proposal,
honest block wording."""
from __future__ import annotations

import json
import os
import subprocess
import sys

from helpers import NSIT, ProjectCase, sample_rule
from nsitlib import conditions, detect, enforce, ledger, lessons, render, state, util


def hook(event, payload):
    p = subprocess.run([sys.executable, NSIT, "hook", event], input=json.dumps(payload),
                       capture_output=True, text=True, timeout=20)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout) if p.stdout else {}


def ctx(out):
    hso = (out or {}).get("hookSpecificOutput") or {}
    return hso.get("additionalContext", "") or hso.get("permissionDecisionReason", "") or (out or {}).get("reason", "")


PKG = json.dumps({"name": "x", "scripts": {"lint": "eslint .", "test": "node test.js"}})


class StaleNaggingTests(ProjectCase):
    def setUp(self):
        super().setUp()
        self.write("package.json", PKG)
        self.write("src/index.js", "")

    def tokens(self, text):
        ctx_ = {"scripts": conditions._scripts(self.root), "make": None, "task": conditions._task_targets(self.root),
                "just": None, "files": conditions._project_files(self.root)}
        return [f["token"] for f in conditions.scan_text(self.root, text, "CLAUDE.md", ctx_)]

    def test_conditional_or_optional_lines_are_not_flagged(self):
        for line in ("- Format with `scripts/fmt.sh` if installed.",
                     "- Optional: run `npm run lint:legacy` before pushing.",
                     "- Use `tools/check.py` when present.",
                     "- If `docs/build.sh` is available, build the docs with it.",
                     "- Run `npm run e2e` if you have the browsers set up."):
            self.assertEqual(self.tokens(line), [], line)
        self.assertEqual(self.tokens("- Run `npm run lint:legacy` before pushing."), ["npm run lint:legacy"])

    def test_missing_external_tools_and_prose_are_not_stale(self):
        for line in ("- Lint with `node_modules/.bin/eslint src`.",
                     "- Tests: `.venv/bin/pytest -q`.",
                     "- Type-check with `pnpm tsc --noEmit`.",
                     "- Reads and/or writes go through the client/server layer.",
                     "- Rebase on `origin/main` first.",
                     "- See github.com/acme/tooling for the CI image.",
                     "- Build output goes to `dist/app.js`."):
            self.assertEqual(self.tokens(line), [], line)
        # real project anchors still are
        self.assertEqual(self.tokens("- Helpers live in `src/utils/format.js`."), ["src/utils/format.js"])
        self.assertEqual(self.tokens("- Deploy with `scripts/deploy.sh`."), ["scripts/deploy.sh"])

    def test_task_targets_are_anchors(self):
        self.write("Taskfile.yml", "version: '3'\ntasks:\n  build:\n    cmds: [go build]\n  test:\n    cmds: [go test]\n")
        self.assertEqual(self.tokens("- Run `task lint` before pushing."), ["task lint"])
        self.assertEqual(self.tokens("- Run `task test` before pushing."), [])

    def test_raised_once_per_line_across_sessions_until_line_or_anchor_changes(self):
        self.write("CLAUDE.md", "# Notes\n- Run `npm run lint:legacy` before committing.\n- Keep it small.\n")
        start = lambda sid: ctx(hook("SessionStart", {"cwd": self.root, "session_id": sid, "source": "startup"}))
        first = start("s1")
        self.assertIn("lint:legacy", first)
        self.assertIn("propose ONE exact change", first)
        for sid in ("s2", "s3", "s4"):  # unanswered: not raised again
            self.assertNotIn("lint:legacy", start(sid))
            self.assertNotIn("Possibly stale", start(sid))
        # the anchor changes (new scripts): the problem text changes, so it is raised again, once
        self.write("package.json", json.dumps({"scripts": {"lint": "eslint .", "check": "tsc"}}))
        self.assertIn("lint:legacy", start("s5"))
        self.assertNotIn("lint:legacy", start("s6"))
        # the line changes (still wrong): raised again
        self.write("CLAUDE.md", "# Notes\n- Always run `npm run lint:legacy` before committing.\n")
        self.assertIn("lint:legacy", start("s7"))
        self.assertNotIn("lint:legacy", start("s8"))


class ManagedBlockStaleTests(ProjectCase):
    """CP5b round 2, item 1: the plugin's own block and folder-rule files are never raised as stale; globs are
    patterns, not paths."""

    def test_own_block_pointer_is_never_stale(self):
        os.makedirs(os.path.join(self.root, ".claude", "rules"))
        block = render.claude_block([sample_rule(statement="Read legacy/gone.js before editing.")], hook_rules=1)
        self.write("CLAUDE.md", "# P\n\n" + block)
        self.write(".claude/rules/nsit-src.md", "---\npaths:\n  - src/**\n---\n- See src/missing.js\n")
        self.assertEqual(conditions.scan_staleness(self.root), [])
        out = hook("SessionStart", {"cwd": self.root, "session_id": "s", "source": "startup"})
        self.assertNotIn("stale", ctx(out).lower())

    def test_lines_outside_the_block_are_still_checked(self):
        self.write("CLAUDE.md", "# P\n\n- Run `scripts/gone.sh` first.\n\n" + render.claude_block([]))
        (f,) = conditions.scan_staleness(self.root)
        self.assertEqual((f["token"], f["where"]), ("scripts/gone.sh", "CLAUDE.md:3"))

    def test_globs_are_patterns(self):
        for d in (".claude/rules", "src", "tests", "cfg"):
            os.makedirs(os.path.join(self.root, d))
        ctx_ = {"scripts": None, "make": None, "task": None, "just": None, "files": []}
        text = "- Rules live in `.claude/rules/nsit-*.md` and `src/**/x.ts`; tests in tests/*.spec.js and cfg/{a,b}.json."
        self.assertEqual(conditions.scan_text(self.root, text, "CLAUDE.md", ctx_), [])


class FixedLineLessonTests(ProjectCase):
    """CP5b round 2, item 6: once the stale CLAUDE.md line is fixed, the same fact is not also kept as a lesson."""

    def lesson(self, stmt):
        return ledger.add_rule(self.root, {"statement": stmt, "why": "the old script was moved",
                                           "source": {"who": "learned in this project", "quote": "x failed"}})

    def test_lesson_not_kept_when_the_line_now_gives_the_command(self):
        stmt = "Refresh translation catalogs with `bash scripts/i18n/refresh-catalogs.sh`, not `scripts/update-translations.sh`"
        self.write("CLAUDE.md", "# P\n\n- Refresh translation catalogs: `scripts/update-translations.sh`\n")
        self.assertEqual(self.lesson(stmt).status, "added")  # line still stale: the lesson is useful
        self.write("CLAUDE.md", "# P\n\n- Refresh translation catalogs: `scripts/i18n/refresh-catalogs.sh`\n")
        ledger.save(self.root, {"rules": [], "next_id": 1})
        res = self.lesson("Use `scripts/i18n/refresh-catalogs.sh`, not `scripts/update-translations.sh`, to refresh catalogs")
        self.assertEqual((res.status, res.rule["id"]), ("duplicate", "CLAUDE.md:3"))
        p = subprocess.run([sys.executable, NSIT, "--project", self.root, "add", "--statement", stmt, "--why", "moved",
                            "--who", "learned in this project"], capture_output=True, text=True)
        self.assertIn("already written in CLAUDE.md:3", p.stdout)

    def test_other_commands_and_user_rules_unaffected(self):
        self.write("CLAUDE.md", "# P\n\n- Lint with `npm run lint`.\n")
        self.assertEqual(self.lesson("Run `npm test -- --runInBand`, not `npm test`").status, "added")
        r = ledger.add_rule(self.root, {"statement": "Always run `npm run lint` before pushing.", "why": "CI is slow",
                                        "source": {"who": "user", "quote": "always lint before pushing"}}, also=True)
        self.assertEqual(r.status, "added")


class CommandGuardTextTests(ProjectCase):
    """CP5b round 2, item 7: command guards match the command that runs, not quoted text or `python -c` code."""

    def bash(self, cmd):
        return {"command": cmd}

    def test_spec_and_ban_command_ignore_quoted_text_but_not_shell_c(self):
        spec = {"kind": "spec", "tool": "Bash", "command": r"\bpip3?\s+install\b"}
        ban = {"kind": "ban-command", "target": "make deploy"}
        tool = {"kind": "ban-tool", "target": "npm"}
        quiet = ["python3 -c \"import re; print(re.search(r'pip install', 'pip install hypothesis'))\"",
                 "grep -n 'pip install' README.md", "echo \"never run make deploy or npm\"",
                 "git commit -m 'docs: no pip install, no make deploy'"]
        loud = ["pip install hypothesis", ".venv/bin/pip install -e .", "bash -c \"pip install x\"",
                "sh -lc 'cd a && pip install -r r.txt'", "eval \"pip install y\""]
        for c in quiet:
            for r in (spec, ban, tool):
                self.assertFalse(enforce.violates(r, self.root, "Bash", self.bash(c)), (r["kind"], c))
        for c in loud:
            self.assertTrue(enforce.violates(spec, self.root, "Bash", self.bash(c)), c)
        self.assertTrue(enforce.violates(ban, self.root, "Bash", self.bash("cd x && make deploy")))
        self.assertTrue(enforce.violates(tool, self.root, "Bash", self.bash("sh -c 'npm i'")))

    def test_rule_that_names_quoted_text_still_matches_it(self):
        spec = {"kind": "spec", "tool": "Bash", "command": r"commit -m \"wip\""}
        self.assertTrue(enforce.violates(spec, self.root, "Bash", self.bash('git commit -m "wip"')))


class LessonReachTests(ProjectCase):
    """CP5b round 2, item 5: a task lesson reaches the next session through the hook for a closely related prompt."""

    def setUp(self):
        super().setUp()
        self.lesson = ledger.add_rule(self.root, {
            "statement": "Compile translations with `.venv/bin/pybabel compile -d src/x/locale`, not `tox -e compile`",
            "why": "tox is not installed here", "scope": {"tasks": ["compile translations"]},
            "source": {"who": "learned in this project", "quote": "`tox` not found; pybabel worked"}}).rule
        self.user_rule = ledger.add_rule(self.root, {
            "statement": "Bump the changelog when releasing", "why": "release notes come from it",
            "scope": {"tasks": ["release"]}, "source": {"who": "user", "quote": "bump the changelog on release"}}).rule

    def shown(self, prompt, sid):
        return ctx(hook("UserPromptSubmit", {"cwd": self.root, "session_id": sid, "prompt": prompt}))

    def test_related_prompt_gets_the_lesson_once(self):
        out = self.shown("Before I start on the Dutch strings, run the translation tests so I have a baseline.", "n1")
        self.assertIn(".venv/bin/pybabel", out)
        self.assertEqual(self.shown("Run the translation tests again.", "n1"), "")  # once per session

    def test_unrelated_or_generic_prompts_do_not(self):
        for n, p in enumerate(["Run the tests so I have a baseline.", "Fix the date parser.",
                               "Write a short summary of the release process."]):
            self.assertNotIn("pybabel", self.shown(p, "u{}".format(n)), p)
        data = ledger.load(self.root)
        self.assertEqual(ledger.task_rules(data, "Prepare the releasing checklist."), [])  # user rules: task words only
        self.assertEqual([r["id"] for r in ledger.task_rules(data, "Do the release.")], [self.user_rule["id"]])


class StopCheckTests(ProjectCase):
    """CP5b round 2, item 2: no end-of-turn block on plain requests or questions about past decisions; when it
    does block, nothing-to-record means finish silently."""

    def stop_after(self, prompt):
        base = {"cwd": self.root, "session_id": "s", "prompt_id": "p1"}
        hook("UserPromptSubmit", dict(base, prompt=prompt))
        return hook("Stop", dict(base, stop_hook_active=False))

    def test_requests_and_recall_questions_do_not_block(self):
        for p in ["Run the tests so I have a baseline.",
                  "Before you start, run the tests so I have a baseline.",
                  "Remind me what we decided about the date format and who decided it.",
                  "Remind me what we decided and who.",
                  "Can you check what we agreed on for logging?"]:
            self.assertNotEqual(detect.signal_strength(p), "strong", p)
            self.assertEqual(self.stop_after(p), {}, p)

    def test_rules_inside_requests_still_block_and_say_finish_silently(self):
        for p in ["Use pnpm, never npm.", "Before you commit, run lint.", "Just so you know, we deploy on Fridays only."]:
            self.assertEqual(detect.signal_strength(p), "strong", p)
        out = self.stop_after("Use pnpm, never npm.")
        self.assertEqual(out.get("decision"), "block")
        self.assertIn("finish silently", out["reason"])
        self.assertIn("never mention this memory check to the user", out["reason"])


class RouteLessonTests(ProjectCase):
    def post(self, cmd, out="", sid="s", failed=False):
        if failed:
            return hook("PostToolUseFailure", {"cwd": self.root, "session_id": sid, "tool_name": "Bash",
                                               "tool_input": {"command": cmd}, "tool_response": out})
        return hook("PostToolUse", {"cwd": self.root, "session_id": sid, "tool_name": "Bash",
                                    "tool_input": {"command": cmd}, "tool_response": {"stdout": out}})

    def test_missing_tool_detection(self):
        m = lessons.missing_tools
        self.assertEqual(m("command -v ruff", "", True), ["ruff"])
        self.assertEqual(m("which poetry 2>/dev/null; echo $?", "1", False), ["poetry"])
        self.assertEqual(m('command -v ruff || echo "ruff not installed"', "ruff not installed", False), ["ruff"])
        self.assertEqual(m("pnpm test", "zsh: command not found: pnpm", True), ["pnpm"])
        self.assertEqual(m("ls node_modules/.bin/eslint", "No such file or directory", True), ["eslint"])
        self.assertEqual(m("which node", "/usr/local/bin/node", False), [])
        self.assertEqual(m("node --version", "v20.11.0", False), [])
        self.assertEqual(m("npm test", "3 passing", False), [])

    def test_probe_then_other_route_arms_lesson_without_any_failed_command(self):
        state.ensure_gitignore(self.root)
        note = self.post('command -v ruff || echo "ruff not installed"', "ruff not installed")
        self.assertIn("`ruff` looks unavailable from this command", ctx(note))
        self.assertIn("check the project's own environment first", ctx(note))
        self.assertEqual(self.post("git status"), {})  # not a route
        out = ctx(self.post("python3 -m flake8 src"))
        self.assertIn("`ruff` is not available here", out)
        self.assertIn("python3 -m flake8 src", out)
        self.assertIn('--who "learned in this project"', out)
        stop = hook("Stop", {"cwd": self.root, "session_id": "s"})
        self.assertEqual(stop.get("decision"), "block")
        self.assertIn("did not work", stop["reason"])
        # the lesson's quote is the evidence, not the user's task
        r = ledger.add_rule(self.root, {"statement": "Use `python3 -m flake8`, not `ruff`",
                                        "why": "the docs say ruff, but ruff is not installed here",
                                        "source": {"who": "learned in this project", "session": "s"}}).rule
        self.assertIn("ruff", r["source"]["quote"])
        self.assertIn("flake8", r["source"]["quote"])
        self.assertEqual(r["source"]["who"], "learned in this project")

    def test_lesson_quote_is_evidence_not_the_request(self):
        # CP5b round 2, item 4: the J4 sequence; the working route starts with `.venv/bin/` (not the `.` builtin)
        state.ensure_gitignore(self.root)
        req = "The i18n tests are all being skipped on my machine. From now on keep them running."
        hook("UserPromptSubmit", {"cwd": self.root, "session_id": "s", "prompt": req})
        self.post("which tox", "tox not found", failed=True)
        out = ctx(self.post(".venv/bin/pybabel --quiet compile --directory src/x/locale && echo OK", "OK"))
        self.assertIn(".venv/bin/pybabel", out)
        for given in ("", "The i18n tests are all being skipped on my machine."):
            r = ledger.add_rule(self.root, {"statement": "Compile translations with `.venv/bin/pybabel {}`".format(
                len(given)), "why": "tox is not installed here", "source": {
                "who": "learned in this project", "session": "s", "quote": given}}, also=True).rule
            self.assertIn("tox", r["source"]["quote"])
            self.assertIn("pybabel", r["source"]["quote"])
            self.assertNotIn("skipped", r["source"]["quote"])

    def test_lesson_without_any_evidence_does_not_quote_the_request(self):
        hook("UserPromptSubmit", {"cwd": self.root, "session_id": "s2",
                                  "prompt": "From now on, the i18n tests must not be skipped."})
        self.assertEqual(state.latest_quote(self.root, "s2", "x", "learned in this project")[1], "")

    def test_command_not_found_failure_then_other_tool(self):
        state.ensure_gitignore(self.root)
        self.post("pnpm test", "zsh: command not found: pnpm", failed=True)
        out = ctx(self.post("npm test", "3 passing"))
        self.assertIn("pnpm", out)
        self.assertIn("npm test", out)

    def test_skip_clears_route_lesson(self):
        state.ensure_gitignore(self.root)
        self.post("command -v docker", "", failed=True)
        self.post("make build")
        subprocess.run([sys.executable, NSIT, "skip"], capture_output=True, text=True)
        self.assertEqual(hook("Stop", {"cwd": self.root, "session_id": "s"}), {})


class SourceFieldTests(ProjectCase):
    def prompt(self, text, sid="s1"):
        os.environ["CLAUDE_CODE_SESSION_ID"] = sid
        hook("UserPromptSubmit", {"cwd": self.root, "session_id": sid, "prompt": text})

    def add(self, **over):
        fields = {"statement": "Use npm for everything.", "why": "We use npm.", "source": {"who": "Leo Example"}}
        fields.update(over)
        return ledger.add_rule(self.root, fields, also=True)

    def test_why_never_restates_the_rule(self):
        self.prompt("From now on use npm for everything, because the new CI image only ships npm.")
        res = self.add()
        self.assertEqual(res.rule["why"], "because the new CI image only ships npm.")
        self.prompt("From now on we use tabs for indentation in this repo.", sid="s2")
        r2 = ledger.add_rule(self.root, {"statement": "Use tabs for indentation.", "why": "We use tabs.",
                                         "source": {"who": "user"}}, also=True).rule
        self.assertEqual(r2["why"], ledger.NOT_STATED)
        r3 = ledger.add_rule(self.root, {"statement": "Prefer small PRs.", "why": "inferred: reviews were slow",
                                         "source": {"who": "user"}}, also=True).rule
        self.assertEqual(r3["why"], "inferred: reviews were slow")

    def test_statement_keeps_the_rule_and_why_keeps_the_reason(self):
        d = ledger._drop_restated_reason
        self.assertEqual(d("vendor/ may be edited directly; it is no longer synced from upstream.",
                           "We stopped syncing vendor/ from upstream; the SDK copy is ours now."),
                         "vendor/ may be edited directly.")
        self.assertEqual(d("All SQL goes through the sql tag; raw strings are forbidden.",
                           "raw strings caused an injection bug"),
                         "All SQL goes through the sql tag; raw strings are forbidden.")
        self.assertEqual(d("Use pnpm, never npm.", "npm breaks the lockfile"), "Use pnpm, never npm.")

    def test_lesson_command_and_error_are_the_real_ones(self):
        self.assertEqual(lessons.clean_command("cat test/run.js; echo ---; npm test 2>&1 | tail -20; echo $?"),
                         "npm test")
        self.assertEqual(lessons.short_error('  console.error("failed")\nError: connect ECONNREFUSED 127.0.0.1:4010',
                                             self.root), "Error: connect ECONNREFUSED 127.0.0.1:4010")

    def test_who_is_user_unless_the_message_names_the_decider(self):
        self.prompt("From now on use npm for everything, because the CI image only ships npm.")
        self.assertEqual(self.add().rule["source"]["who"], "user")  # a git-config-like name is never kept
        self.prompt("Marta said on the call that we use npm from now on, because CI only ships npm.", sid="s2")
        whos = {self.add(statement="Use npm, not pnpm.", source={"who": g}).rule["source"]["who"]
                for g in ("Marta", "user", "Leo Example", "")}
        self.assertEqual(whos, {"Marta (relayed by user)"})  # same input, same who

    def test_who_names_a_third_party_decider_and_keeps_it_on_replacement(self):
        # CP5b round 2, item 3
        cases = [("Marta and I settled on UTC timestamps everywhere, because reports mix zones.", "Marta and user"),
                 ("Snake case for every column, that's Hugo's convention.", "Hugo (relayed by user)"),
                 ("Hugo changed his mind: from now on use camelCase for columns.", "Hugo (relayed by user)")]
        stmts = ["Store timestamps in UTC.", "Name database columns in snake_case.", "Name database columns in camelCase."]
        ids = []
        for n, (text, who) in enumerate(cases):
            self.prompt(text, sid="w{}".format(n))
            res = self.add(statement=stmts[n], source={"who": ("user", "Leo Example", "")[n]},
                           supersedes=ids[-1:] if n == 2 else [])  # Hugo replacing his own rule: same form
            self.assertEqual(res.rule["source"]["who"], who, text)
            ids.append(res.rule["id"])
            for given in ("user", "Leo Example", "", "Hugo"):
                self.assertEqual(detect.resolve_who(given, text), who, (text, given))
        # a replacement from the same decision-maker gets the same form
        self.prompt("Marta and I changed it: use local time in the UI only.", sid="w9")
        first = [r for r in ledger.load(self.root)["rules"] if r["source"]["who"] == "Marta and user"][0]
        r = self.add(statement="Use local time in the UI only.", supersedes=[first["id"]], source={"who": "user"}).rule
        self.assertEqual(r["source"]["who"], "Marta and user")

    def test_we_decided_with_a_named_person_is_joint(self):
        # CP5b round 2, item 3 leftover: a decision taken with "we" after talking it over with a named person
        joint = {"Talked to Hugo again and we're reversing: dates go back to ISO 8601.": "Hugo and user",
                 "Met with Ana, we agreed to drop Node 16 support.": "Ana and user",
                 "After the call with Priya we decided to pin numpy below 2.": "Priya and user",
                 "Spoke with Ken Adams yesterday and we have settled on tabs.": "Ken Adams and user",
                 "Synced with Marta; we're switching the queue to SQS.": "user"}  # ';' ends the sentence
        alone = ["Hugo's PR is open, we decided to wait for it.", "I told Hugo we decided to wait.",
                 "Talked to Hugo about his PR. We decided to wait.", "We decided to use pnpm."]
        for text, who in joint.items():
            self.assertEqual(detect.resolve_who("user", text), who, text)
        for text in alone:
            self.assertEqual(detect.resolve_who("user", text), "user", text)
        self.prompt("Talked to Hugo again and we're reversing: from now on dates are ISO 8601.", sid="j1")
        r = self.add(statement="Format dates as ISO 8601.", source={"who": "user"}).rule
        self.assertEqual(r["source"]["who"], "Hugo and user")

    def test_who_kept_without_session_context(self):
        r = ledger.add_rule(self.root, sample_rule()).rule  # e.g. a person running the CLI
        self.assertEqual(r["source"]["who"], "Dana (tech lead)")

    def test_relative_decision_date_is_resolved_and_recorded_date_kept(self):
        self.prompt("Yesterday we decided to use npm for everything, because the CI image only ships npm.")
        r = self.add().rule
        today = util.today()
        self.assertNotEqual(r["source"]["decided"], today)
        self.assertEqual(r["source"]["when"][:10], today)
        line = render.rule_line(r)
        self.assertIn("decided {} (Yesterday), recorded {}".format(r["source"]["decided"], today), line)

    def test_detectors(self):
        self.assertEqual(detect.relayed_names("Per Ken, no more mocks."), ["Ken"])
        self.assertEqual(detect.relayed_names("Also, Priya from QA asked that every new function gets a JSDoc."),
                         ["Priya"])
        self.assertEqual(detect.relayed_names("Jo on the platform team decided we pin Node 20."), ["Jo"])
        self.assertEqual(detect.relayed_names("On Monday's call we dropped Redis."), [])
        self.assertEqual(detect.relayed_names("Marta (our lead) said to use tabs"), ["Marta"])
        self.assertEqual(detect.decided_date("On Monday's call we decided X", "2026-12-09")[0], "2026-12-07")
        self.assertEqual(detect.decided_date("last Monday we agreed", "2026-12-07")[0], "2026-11-30")
        self.assertEqual(detect.decided_date("we use npm until Friday", "2026-12-07")[0], "")
        self.assertEqual(detect.decided_date("decided on Dec 3", "2026-12-07")[0], "2026-12-03")
        self.assertTrue(detect.restates("we use pnpm", "Use pnpm"))
        self.assertFalse(detect.restates("the CI image only ships npm", "Use npm"))


class BlockWordingTests(ProjectCase):
    def test_reported_only_violation_does_not_claim_it_was_seen(self):
        self.write("CLAUDE.md", "- Never edit files in legacy/.\n")
        self.write("legacy/report.js", "x\n")
        rules = enforce.compile_project(self.root, None)
        state.mark_violated(self.root, rules[0]["key"], rules[0])
        out = hook("PreToolUse", {"cwd": self.root, "session_id": "s", "prompt_id": "p1", "tool_name": "Edit",
                                  "tool_input": {"file_path": os.path.join(self.root, "legacy/report.js"),
                                                 "old_string": "x", "new_string": "y"}})
        text = ctx(out)
        self.assertIn("Blocked by never-say-it-twice", text)
        self.assertNotIn("already broken", text)
        self.assertNotIn("was broken", text)
        self.assertIn("reported as broken", text)


class PackagingTests(ProjectCase):
    def test_marketplace_description_is_real(self):
        here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(here, ".claude-plugin", "marketplace.json"), encoding="utf-8") as fh:
            desc = json.load(fh)["plugins"][0]["description"]
        self.assertNotIn("My entry", desc)
        self.assertIn("memory", desc.lower())


class ErrorLogTests(ProjectCase):
    """A hook error message can quote input: errors.log must hold it redacted, and stay small."""

    def _fail_with(self, message):
        import io
        from nsitlib import hooks

        def boom(payload, root):
            raise ValueError(message)

        saved = hooks.HANDLERS["Stop"]
        hooks.HANDLERS["Stop"] = boom
        try:
            self.assertEqual(hooks.run("Stop", stdin=io.StringIO("{}"), stdout=io.StringIO()), 0)
        finally:
            hooks.HANDLERS["Stop"] = saved

    def test_canary_key_in_a_hook_error_never_reaches_the_file(self):
        from helpers import CANARY_ANTHROPIC, CANARY_ENV_VALUE
        with open(os.path.join(self.root, ".env"), "w", encoding="utf-8") as fh:
            fh.write("DB_PASS={}\n".format(CANARY_ENV_VALUE))
        self._fail_with("bad input: key {} and {}".format(CANARY_ANTHROPIC, CANARY_ENV_VALUE))
        text = util.read_text(util.nsit_path(self.root, "errors.log"))
        self.assertIn("ValueError", text)
        self.assertIn("REDACTED", text)
        self.assertNotIn(CANARY_ANTHROPIC, text)
        self.assertNotIn(CANARY_ENV_VALUE, text)

    def test_error_log_keeps_only_the_last_lines(self):
        from nsitlib import hooks
        for i in range(hooks.ERRORS_MAX_LINES + 25):
            self._fail_with("error number {}".format(i))
        lines = util.read_text(util.nsit_path(self.root, "errors.log")).splitlines()
        self.assertEqual(len(lines), hooks.ERRORS_MAX_LINES)
        self.assertTrue(lines[-1].endswith("error number {}".format(hooks.ERRORS_MAX_LINES + 24)))
        self.assertTrue(lines[0].endswith("error number 25"))


class NoBytecodeTests(ProjectCase):
    """The entry script turns off bytecode caching before any import: running the plugin leaves no __pycache__."""

    def test_hook_run_from_a_clean_copy_writes_no_pycache(self):
        import shutil
        import tempfile
        copy = tempfile.mkdtemp(prefix="nsit-copy-")
        try:
            scripts = os.path.join(copy, "scripts")
            shutil.copytree(os.path.dirname(NSIT), scripts, ignore=shutil.ignore_patterns("__pycache__"))
            env = dict(os.environ, NSIT_PROJECT_DIR=self.root)
            env.pop("PYTHONDONTWRITEBYTECODE", None)
            for event, payload in (("SessionStart", {}), ("UserPromptSubmit", {"prompt": "From now on use pnpm, never npm."})):
                p = subprocess.run([sys.executable, os.path.join(scripts, "nsit.py"), "hook", event],
                                   input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
            found = [d for d, dirs, _ in os.walk(copy) if os.path.basename(d) == "__pycache__"]
            self.assertEqual(found, [])
        finally:
            shutil.rmtree(copy, ignore_errors=True)


class LessonEvidenceTests(ProjectCase):
    """A lesson's evidence must be a real failure signal; a search that printed nothing is not one."""

    def failed(self, cmd, error, sid="s"):  # Claude Code sends the failure text in the top-level `error` field
        return hook("PostToolUseFailure", {"cwd": self.root, "session_id": sid, "tool_name": "Bash",
                                           "tool_input": {"command": cmd}, "error": error, "is_interrupt": False})

    def ok(self, cmd, out="", sid="s"):
        return hook("PostToolUse", {"cwd": self.root, "session_id": sid, "tool_name": "Bash",
                                    "tool_input": {"command": cmd}, "tool_response": {"stdout": out}})

    def sess(self, sid="s"):
        return state.load(self.root)["sessions"].get(sid) or {}

    def test_failure_text_is_read_from_the_error_field(self):
        state.ensure_gitignore(self.root)
        self.failed("npm test", "Exit code 1\nError: connect ECONNREFUSED 127.0.0.1:5432")
        fails = self.sess().get("failures") or []
        self.assertEqual(len(fails), 1)
        self.assertIn("ECONNREFUSED", fails[0]["err"])

    def test_search_that_printed_nothing_is_not_evidence(self):
        state.ensure_gitignore(self.root)
        self.failed('grep -rn "babel" setup.cfg; ls .venv/bin | grep -E "tox|msgfmt"', "Exit code 1")
        self.failed("cd src && rg compile_translations", "Exit code 1\n")
        self.failed("make -n compile-translations 2>/dev/null | grep pybabel", "Exit code 1")  # grep found nothing
        self.assertEqual(self.sess().get("failures") or [], [])
        self.assertEqual(self.sess().get("missing") or [], [])

    def test_probe_inside_a_compound_search_counts_only_with_a_tool_message(self):
        state.ensure_gitignore(self.root)
        out = ("Exit code 1\n53:[testenv:compile-translations]\n58:    pybabel --quiet compile\n"
               "pybabel\ntox not found\n/opt/homebrew/bin/msgfmt")
        note = self.failed('grep -n -A8 "compile-translations" tox.ini; ls .venv/bin | grep -E "tox|msgfmt"; '
                         "which msgfmt tox", out)
        miss = {m["tool"]: m for m in self.sess().get("missing") or []}
        self.assertNotIn("msgfmt", miss)  # it was found: /opt/homebrew/bin/msgfmt
        self.assertIn("tox", miss)        # the output says so
        self.assertEqual(miss["tox"]["evidence"], "tox not found")
        self.assertIn("check the project's own environment first", ctx(note))
        # the same compound command with no output proves nothing about msgfmt
        self.failed('grep -n x tox.ini; which msgfmt', "Exit code 1", sid="t")
        self.assertEqual(self.sess("t").get("missing") or [], [])

    def test_a_failed_presence_probe_on_its_own_is_evidence(self):
        state.ensure_gitignore(self.root)
        self.failed("which tox", "Exit code 1")
        miss = self.sess().get("missing") or []
        self.assertEqual([m["tool"] for m in miss], ["tox"])
        self.assertEqual(miss[0]["evidence"], "the probe failed and printed nothing")

    def test_without_evidence_the_quote_is_the_working_command_and_no_failure_is_invented(self):
        state.ensure_gitignore(self.root)
        hook("UserPromptSubmit", {"cwd": self.root, "session_id": "s", "prompt": "The i18n tests are skipped here."})
        self.failed('grep -rn "tox" tox.ini', "Exit code 1")  # a search finding nothing: not a failure
        self.ok(".venv/bin/pybabel --quiet compile --directory src/humanize/locale --domain humanize")
        r = ledger.add_rule(self.root, {"statement": "Compile translations with `.venv/bin/pybabel compile`",
                                        "why": "tox is not set up here",
                                        "source": {"who": "learned in this project", "session": "s"}}).rule
        q = r["source"]["quote"]
        self.assertTrue(q.startswith("failure not observed; "), q)
        self.assertIn(".venv/bin/pybabel --quiet compile", q)
        self.assertNotIn("grep", q)
        self.assertNotIn("no output", q)

    def test_stop_and_route_instructions_say_to_check_the_project_environment_first(self):
        state.ensure_gitignore(self.root)
        self.failed("command -v ruff", "Exit code 1")
        route = ctx(self.ok("python3 -m flake8 src"))
        self.assertIn("check the project's own environment first", route)
        self.assertIn(".venv/bin", route)
        stop = hook("Stop", {"cwd": self.root, "session_id": "s"})
        self.assertIn("check the project's own environment first", stop.get("reason", ""))


class FolderRulesBeforeShellTests(ProjectCase):
    """Folder rules (.claude/rules with paths:) come up before a shell command that touches files in that folder."""

    RULE = "- Keep the /v1 routes; do not remove them. Why: older phones still use them. Source: Priya (relayed by user)"

    def setUp(self):
        super().setUp()
        for rel in ("src/routes/v1.js", "src/routes/v2.js", "src/server.js", "test/run.js"):
            os.makedirs(os.path.join(self.root, os.path.dirname(rel)), exist_ok=True)
            open(os.path.join(self.root, rel), "w").close()
        os.makedirs(os.path.join(self.root, ".claude", "rules"))
        with open(os.path.join(self.root, ".claude", "rules", "nsit-src-routes.md"), "w", encoding="utf-8") as fh:
            fh.write('---\npaths: ["src/routes/**"]\n---\n# Rules for src/routes/**\n\n' + self.RULE + "\n")

    def bash(self, cmd, sid="s"):
        return ctx(hook("PreToolUse", {"cwd": self.root, "session_id": sid, "tool_name": "Bash",
                                       "tool_input": {"command": cmd}, "tool_use_id": "t-" + cmd[:8]}))

    def test_glob_over_the_folder_shows_the_rule(self):
        out = self.bash("cat src/*.js src/routes/*.js test/run.js")
        self.assertIn("Keep the /v1 routes", out)
        self.assertIn("nsit-src-routes.md", out)

    def test_deleting_a_file_in_the_folder_shows_the_rule(self):
        self.assertIn("Keep the /v1 routes", self.bash("git rm -q src/routes/v1.js && sed -i '' '/v1/d' src/server.js"))

    def test_cd_into_the_folder_and_listing_it_count(self):
        self.assertIn("Keep the /v1 routes", self.bash("cd src/routes && head -5 v1.js"))
        self.assertIn("Keep the /v1 routes", self.bash("ls src/routes", sid="t"))

    def test_path_outside_the_folder_does_not_show_it(self):
        for cmd in ("cat src/server.js", "sed -i '' 's/a/b/' src/server.js", "ls src", "npm test", "cat README.md"):
            self.assertNotIn("Keep the /v1 routes", self.bash(cmd), cmd)

    def test_once_per_rule_per_session(self):
        self.assertIn("Keep the /v1 routes", self.bash("cat src/routes/v1.js"))
        self.assertNotIn("Keep the /v1 routes", self.bash("rm src/routes/v1.js"))
        self.assertIn("Keep the /v1 routes", self.bash("rm src/routes/v1.js", sid="other"))

    def test_human_written_rule_file_with_a_yaml_list(self):
        with open(os.path.join(self.root, ".claude", "rules", "tests.md"), "w", encoding="utf-8") as fh:
            fh.write('---\npaths:\n  - "test/**"\n  - "spec/**"\n---\nTests never call the real payments API.\n')
        out = self.bash("cat test/run.js")
        self.assertIn("never call the real payments API", out)
        self.assertNotIn("Keep the /v1 routes", out)

    def test_injection_stays_within_the_cap(self):
        from nsitlib import hooks
        with open(os.path.join(self.root, ".claude", "rules", "big.md"), "w", encoding="utf-8") as fh:
            fh.write('---\npaths: ["src/**"]\n---\n' + "\n".join("- rule line number {} about src".format(i) for i in range(400)))
        self.assertLessEqual(util.approx_tokens(self.bash("cat src/routes/v1.js")), hooks.EVENT_TOKENS + 20)


class NoFalseFailureTests(ProjectCase):
    """A command that worked is never a failure, whatever it prints; the plugin's own commands are never failures."""

    def run_ok(self, cmd, out, sid="s"):
        return hook("PostToolUse", {"cwd": self.root, "session_id": sid, "tool_name": "Bash",
                                    "tool_input": {"command": cmd}, "tool_response": {"stdout": out, "stderr": ""}})

    def sess(self, sid="s"):
        return state.load(self.root)["sessions"].get(sid) or {}

    def test_cat_of_a_file_with_error_words_is_not_a_failure(self):
        state.ensure_gitignore(self.root)
        src = ('sock.on("error", () => {\n  console.error("Error: connect ECONNREFUSED 127.0.0.1:4010");\n'
               '  process.exit(1);\n});\nconsole.log("FAIL", name);\n// 3 tests failed last time: npm ERR! Test failed.\n'
               "ruff is not installed on CI\n")
        self.assertEqual(self.run_ok("git ls-files && cat package.json && cat test/run.js", src), {})
        self.assertEqual(self.run_ok("grep -rn ruff docs/ && npm run build", src), {})
        self.assertEqual(self.sess().get("failures") or [], [])
        self.assertEqual(self.sess().get("missing") or [], [])
        # so the next working command is not taken for a fix of a "failure"
        self.assertEqual(self.run_ok("git rm -q src/routes/v1.js && sed -i '' '/v1/d' src/server.js", ""), {})

    def test_plugin_commands_are_never_stored_as_failures(self):
        state.ensure_gitignore(self.root)
        out = ("nsit: saved r0001: Run `sh scripts/test.sh`, not `npm test`. Why: npm test failed with ECONNREFUSED. "
               "Source: learned from a failed command, 2026-12-08 [r0001]")
        add = 'python3 "/x/solution/scripts/nsit.py" add --statement "Run `sh scripts/test.sh`" --why "npm test failed"'
        self.assertEqual(self.run_ok(add, out), {})
        hook("PostToolUseFailure", {"cwd": self.root, "session_id": "s", "tool_name": "Bash",
                                    "tool_input": {"command": 'python3 "/x/scripts/nsit.py" list --bogus'},
                                    "error": "Exit code 2\nnsit: error: unrecognized arguments: --bogus"})
        self.assertEqual(self.sess().get("failures") or [], [])
        self.assertEqual(self.sess().get("worked") or [], [])
        self.assertTrue(lessons.own_command('$NSIT skip'))
        self.assertFalse(lessons.own_command("npm test"))
