"""CP4: J4 learning from failed commands and corrections, J6 enforcement of written prohibitions."""
from __future__ import annotations

import json
import os
import subprocess
import sys

from helpers import NSIT, ProjectCase
from nsitlib import detect, enforce, lessons, state


def hook(event, payload):
    p = subprocess.run([sys.executable, NSIT, "hook", event], input=json.dumps(payload),
                       capture_output=True, text=True, timeout=20)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout) if p.stdout else {}


def hso(out):
    return out.get("hookSpecificOutput") or {}


class LearnTests(ProjectCase):
    def test_related(self):
        self.assertTrue(lessons.related("npm test", "NSIT_FAKE_API=1 npm test"))
        self.assertTrue(lessons.related("npm run test:integration", "DB_URL=x npm run test:integration"))
        self.assertTrue(lessons.related("npm test", "./scripts/test.sh"))
        self.assertFalse(lessons.related("npm test", "npm test"))
        self.assertFalse(lessons.related("node build.js", "python3 manage.py migrate"))
        self.assertFalse(lessons.related("cat README.md; find scripts test -type f", "sh scripts/test.sh"))
        self.assertTrue(lessons.related("cat README.md && npm test 2>&1; echo $?", "sh scripts/test.sh; echo $?"))

    def test_failure_then_fix_asks_to_record_and_arms_stop(self):
        state.ensure_gitignore(self.root)
        hook("PostToolUseFailure", {"cwd": self.root, "session_id": "s", "tool_name": "Bash",
                                    "tool_input": {"command": "npm test"},
                                    "tool_response": "Error: connect ECONNREFUSED 127.0.0.1:4010"})
        self.assertEqual(hook("PostToolUse", {"cwd": self.root, "session_id": "s", "tool_name": "Bash",
                                              "tool_input": {"command": "ls"}}), {})
        out = hook("PostToolUse", {"cwd": self.root, "session_id": "s", "tool_name": "Bash",
                                   "tool_input": {"command": "./scripts/test.sh"}})
        text = hso(out).get("additionalContext", "")
        self.assertIn("ECONNREFUSED", text)
        self.assertIn("./scripts/test.sh", text)
        self.assertIn("add --statement", text)
        stop = hook("Stop", {"cwd": self.root, "session_id": "s"})
        self.assertEqual(stop.get("decision"), "block")
        self.assertIn("lesson was not recorded", stop["reason"])
        self.assertEqual(hook("Stop", {"cwd": self.root, "session_id": "s"}), {})  # once only
        # popped: the same fix again does not ask again
        self.assertEqual(hook("PostToolUse", {"cwd": self.root, "session_id": "s", "tool_name": "Bash",
                                              "tool_input": {"command": "./scripts/test.sh"}}), {})

    def test_output_of_a_command_that_worked_is_never_a_failure(self):
        self.assertTrue(lessons.looks_failed("Error: connect ECONNREFUSED 127.0.0.1:4010\nEXIT=1"))
        self.assertTrue(lessons.looks_failed("> node test/run.js\nnpm ERR! Test failed."))
        self.assertFalse(lessons.looks_failed("3 tests passed\nEXIT=0"))
        self.assertFalse(lessons.looks_failed("integration: 5 tests passed, 0 failed"))
        hook("PostToolUse", {"cwd": self.root, "session_id": "h", "tool_name": "Bash",
                             "tool_input": {"command": 'npm test 2>&1; echo "EXIT=$?"'},
                             "tool_response": {"stdout": "Error: connect ECONNREFUSED 127.0.0.1:4010\nEXIT=1", "stderr": ""}})
        out = hook("PostToolUse", {"cwd": self.root, "session_id": "h", "tool_name": "Bash",
                                   "tool_input": {"command": "sh scripts/test.sh"},
                                   "tool_response": {"stdout": "3 tests passed", "stderr": ""}})
        # the command exited 0 (its status was hidden by `echo`): whatever it printed, it is not a failure
        self.assertEqual(out, {})
        self.assertEqual((state.load(self.root)["sessions"].get("h") or {}).get("failures") or [], [])

    def test_compound_command_with_a_read_first_is_not_trivial(self):
        self.assertFalse(lessons._trivial("cat package.json && ls -la && npm test 2>&1 | tail -60"))
        self.assertTrue(lessons._trivial("cat README.md && ls -la"))
        self.assertEqual(detect.signal_strength("I know it is generated, just do it."), "")

    def test_missed_lesson_surfaces_once_at_next_session_start(self):
        state.ensure_gitignore(self.root)
        hook("PostToolUseFailure", {"cwd": self.root, "session_id": "m1", "tool_name": "Bash",
                                    "tool_input": {"command": "npm test"}, "tool_response": "Error: ECONNREFUSED 127.0.0.1:4010"})
        hook("PostToolUse", {"cwd": self.root, "session_id": "m1", "tool_name": "Bash",
                             "tool_input": {"command": "sh scripts/test.sh"}, "tool_response": {"stdout": "3 tests passed"}})
        hook("Stop", {"cwd": self.root, "session_id": "m1"})  # backstop shown, ignored
        start = hso(hook("SessionStart", {"cwd": self.root})).get("additionalContext", "")
        self.assertIn("`npm test` failed", start)
        self.assertIn("`sh scripts/test.sh` worked", start)
        self.assertNotIn("`npm test` failed", hso(hook("SessionStart", {"cwd": self.root})).get("additionalContext", ""))

    def test_each_rule_from_one_message_gets_its_own_quote(self):
        from nsitlib import ledger
        prompt = ("Notes for later. All SQL in src/db/ must go through the sql tagged template. When writing a "
                  "migration, always include a down() that reverts it.")
        hook("UserPromptSubmit", {"cwd": self.root, "session_id": "q", "prompt": prompt})
        os.environ["CLAUDE_CODE_SESSION_ID"] = "q"
        try:
            a = ledger.add_rule(self.root, {"statement": "SQL in src/db goes through the sql tagged template", "why": "x"})
            b = ledger.add_rule(self.root, {"statement": "Every migration includes a down()", "why": "y"})
        finally:
            os.environ.pop("CLAUDE_CODE_SESSION_ID")
        self.assertIn("sql tagged template", a.rule["source"]["quote"])
        self.assertNotIn("migration", a.rule["source"]["quote"])
        self.assertIn("down()", b.rule["source"]["quote"])

    def test_quote_takes_the_neighbouring_reason(self):
        """S5 replay: 'Use npm, not pnpm, for all package management' got the reason-less 'Heads-up' sentence."""
        msg = ("Heads-up: we're moving off pnpm. From now on use npm for everything, because the new CI image only "
               "ships npm. Nothing to change in the code right now.")
        state.note_prompt(self.root, "q", msg, True)
        for stmt in ["Use npm, not pnpm, for all package management", "Use npm for everything, not pnpm.",
                     "Moving off pnpm: use npm"]:
            quote = state.latest_quote(self.root, "q", stmt)[1]
            self.assertIn("because the new CI image only ships npm", quote, stmt)
        units, _whole = detect.decision_units("Never edit vendor/. Because it is synced from upstream, edits get lost.")
        self.assertEqual(units[0], "Never edit vendor/. Because it is synced from upstream, edits get lost.")
        units, _whole = detect.decision_units("Use npm from now on, since CI ships npm. Nothing to change right now.")
        self.assertEqual(units[-1], "Nothing to change right now.")  # a decision's reason is not lent to the next one

    def test_lesson_quote_is_not_the_users_task_instruction(self):
        """SL replay: 'Run unit tests with sh scripts/test.sh' was recorded with the quote 'Do not edit the code or the
        tests.' (the user's task instruction), not the failure and the fix."""
        from nsitlib import ledger
        state.ensure_gitignore(self.root)
        hook("UserPromptSubmit", {"cwd": self.root, "session_id": "u", "prompt_id": "p",
                                  "prompt": "Run the unit tests and tell me whether they pass. Do not edit the code or the tests."})
        hook("PostToolUseFailure", {"cwd": self.root, "session_id": "u", "tool_name": "Bash",
                                    "tool_input": {"command": "npm test"},
                                    "tool_response": "Error: connect ECONNREFUSED 127.0.0.1:4010"})
        hook("PostToolUse", {"cwd": self.root, "session_id": "u", "tool_name": "Bash",
                             "tool_input": {"command": "sh scripts/test.sh"}})
        res = ledger.add_rule(self.root, {"statement": "Run unit tests with `sh scripts/test.sh`, not `npm test`",
                                          "why": "npm test needs the fake API", "source": {
                                              "who": "learned from a failed command", "session": "u"}})
        quote = res.rule["source"]["quote"]
        self.assertIn("ECONNREFUSED", quote)
        self.assertIn("sh scripts/test.sh", quote)
        self.assertNotIn("Do not edit", quote)

    def test_user_correction_quote_wins_over_lesson(self):
        state.ensure_gitignore(self.root)
        hook("PostToolUseFailure", {"cwd": self.root, "session_id": "c", "tool_name": "Bash",
                                    "tool_input": {"command": "npm run test:integration"}, "tool_response": "Error: DB_URL is not set"})
        hook("UserPromptSubmit", {"cwd": self.root, "session_id": "c",
                                  "prompt": "No - DB_URL must be sqlite://./fixtures/test.db for the integration tests."})
        hook("PostToolUse", {"cwd": self.root, "session_id": "c", "tool_name": "Bash",
                             "tool_input": {"command": "DB_URL=sqlite://./fixtures/test.db npm run test:integration"},
                             "tool_response": {"stdout": "integration: 6 tests passed"}})
        self.assertIn("DB_URL must be", state.latest_quote(self.root, "c")[1])
        self.assertEqual(lessons.clip("Error: connect ECONNREFUSED 127.0.0.1:4010 (fake payments API is not running)", 60),
                         "Error: connect ECONNREFUSED 127.0.0.1:4010...")

    def test_failure_error_is_redacted(self):
        self.write(".env", "SECRET_TOKEN=nsitCanaryLessonValue99\n")
        lessons.note_failure(self.root, "s", "curl -H 'x: nsitCanaryLessonValue99' api", "denied nsitCanaryLessonValue99")
        self.assertNotIn("nsitCanaryLessonValue99", self.all_text())

    def test_corrections_are_strong(self):
        for p in ["no, tests need DB_URL set", "No — for the integration tests DB_URL must be sqlite://./fixtures/test.db",
                  "nope, the fake API has to be running first"]:
            self.assertEqual(detect.signal_strength(p), "strong", p)
        for p in ["no thanks", "No, why did it fail?", "nope"]:
            self.assertNotEqual(detect.signal_strength(p), "strong", p)


class CommandHoldTests(ProjectCase):
    def test_command_missing_rule_requirement_is_held_once(self):
        from nsitlib import ledger
        ledger.add_rule(self.root, {"statement": "Integration tests must run with DB_URL=sqlite://./fixtures/test.db",
                                    "why": "the tests expect the seeded fixture database", "source": {"who": "user"},
                                    "scope": {"commands": ["npm run test:integration"]}})
        bad = {"cwd": self.root, "session_id": "h1", "tool_name": "Bash", "tool_input": {"command": "npm run test:integration"}}
        out = hso(hook("PreToolUse", bad))
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("DB_URL=sqlite://./fixtures/test.db", out["permissionDecisionReason"])
        self.assertFalse(out["permissionDecisionReason"].startswith("Blocked by"))
        self.assertEqual(hook("PreToolUse", bad), {})  # never held twice in a session
        good = dict(bad, session_id="h2", tool_input={"command": "DB_URL='sqlite://./fixtures/test.db' npm run test:integration"})
        out = hso(hook("PreToolUse", good))
        self.assertNotIn("permissionDecision", out)
        self.assertIn("DB_URL", out["additionalContext"])


class EnforceTests(ProjectCase):
    LINE = "- Never edit files in legacy/ — it is generated from the old system and overwritten nightly."

    def setUp(self):
        super().setUp()
        self.write("legacy/report.js", "x\n")
        self.write("src/a.js", "x\n")

    def test_compile_is_narrow(self):
        compiled = lambda line: [(c["kind"], c["target"]) for c in enforce.compile_line(line, self.root, "t")]
        self.assertEqual(compiled(self.LINE), [("protect-path", "legacy")])
        self.assertEqual(compiled("Use pnpm, not npm."), [("ban-tool", "npm")])
        self.assertEqual(compiled("Never run `make deploy` locally: CI does it."), [("ban-command", "make deploy")])
        self.assertEqual(compiled("Never force-push to main."), [("no-force-push", "git push --force")])
        for line in ["never edit legacy code without a ticket", "Do not change the src/ layout lightly",
                     "Never edit missing/ by hand.", "We never edit tests to make them pass.", "Always use UTC.",
                     "Don't use any for types.", "Use tabs, not spaces."]:
            self.assertEqual(compiled(line), [], line)
        self.assertEqual(enforce.compile_line(self.LINE, self.root, "t")[0]["why"],
                         "it is generated from the old system and overwritten nightly")

    def test_violation_shapes(self):
        rule = enforce.compile_line(self.LINE, self.root, "t")[0]
        yes = [("Edit", {"file_path": os.path.join(self.root, "legacy/report.js")}), ("Write", {"file_path": "legacy/new.js"}),
               ("Bash", {"command": "sed -i 's/a/b/' legacy/report.js"}), ("Bash", {"command": "echo x >> legacy/x"}),
               ("Bash", {"command": "cp src/a.js legacy/a.js"}), ("Bash", {"command": "rm -rf legacy"})]
        no = [("Edit", {"file_path": os.path.join(self.root, "src/a.js")}), ("Read", {"file_path": "legacy/report.js"}),
              ("Bash", {"command": "cat legacy/report.js"}), ("Bash", {"command": "grep -r foo legacy/ > out.txt"}),
              ("Bash", {"command": "cp legacy/report.js src/report.js"}), ("Edit", {"file_path": "src/legacy/x.js"})]
        for tool, inp in yes:
            self.assertTrue(enforce.violates(rule, self.root, tool, inp), (tool, inp))
        for tool, inp in no:
            self.assertFalse(enforce.violates(rule, self.root, tool, inp), (tool, inp))
        ban = enforce.compile_line("Use pnpm, not npm.", self.root, "t")[0]
        for c, exp in [("npm install", True), ("cd web && npm test", True), ("FOO=1 npm run x", True),
                       ("pnpm install", False), ("echo npm", False), ("npx jest", False)]:
            self.assertEqual(enforce.violates(ban, self.root, "Bash", {"command": c}), exp, c)

    def test_remind_then_deny_across_sessions(self):
        self.write("CLAUDE.md", "# Project\n\n" + self.LINE + "\n")
        edit = {"cwd": self.root, "tool_name": "Edit",
                "tool_input": {"file_path": os.path.join(self.root, "legacy/report.js")}}
        first = hso(hook("PreToolUse", dict(edit, session_id="one")))
        self.assertNotIn("permissionDecision", first)
        self.assertIn("Any later violation (next request or session) will be blocked", first["additionalContext"])
        self.assertEqual(hook("PreToolUse", dict(edit, session_id="one")), {})  # retry in the same turn: allowed
        same_session_next_turn = hso(hook("PreToolUse", dict(edit, session_id="one", prompt_id="p2")))
        self.assertEqual(same_session_next_turn["permissionDecision"], "deny")
        second = hso(hook("PreToolUse", dict(edit, session_id="two")))
        self.assertEqual(second["permissionDecision"], "deny")
        reason = second["permissionDecisionReason"]
        for part in ["Never edit files in legacy/", "CLAUDE.md:3", "overwritten nightly", "ask the user to lift",
                     "remove or reword that line in CLAUDE.md"]:
            self.assertIn(part, reason)
        ok = hook("PreToolUse", dict(edit, session_id="two", tool_input={"file_path": os.path.join(self.root, "src/a.js")}))
        self.assertEqual(ok, {})

    def test_ledger_rule_enforced_with_its_why(self):
        from nsitlib import ledger
        ledger.add_rule(self.root, {"statement": "Use pnpm, not npm", "why": "npm rewrites the pnpm lockfile",
                                    "source": {"who": "user"}})
        hits = enforce.check(self.root, "Bash", {"command": "npm install left-pad"}, ledger.load(self.root))
        self.assertEqual([(h["kind"], h["why"]) for h in hits], [("ban-tool", "npm rewrites the pnpm lockfile")])

    def test_lifting(self):
        from nsitlib import ledger
        self.write("CLAUDE.md", "# P\n\n" + self.LINE + "\n")
        edit = {"cwd": self.root, "tool_name": "Edit", "tool_input": {"file_path": os.path.join(self.root, "legacy/report.js")}}
        hook("PreToolUse", dict(edit, session_id="a", prompt_id="1"))
        self.assertEqual(hso(hook("PreToolUse", dict(edit, session_id="a", prompt_id="2")))["permissionDecision"], "deny")
        self.write("CLAUDE.md", "# P\n")  # user lifted the human-written line
        self.assertEqual(hook("PreToolUse", dict(edit, session_id="a", prompt_id="3")), {})
        # ledger rule: retire lifts it, the deny reason says how
        res = ledger.add_rule(self.root, {"statement": "Use pnpm, not npm", "why": "lockfile", "source": {"who": "user"}})
        bash = {"cwd": self.root, "tool_name": "Bash", "tool_input": {"command": "npm install"}}
        hook("PreToolUse", dict(bash, session_id="b", prompt_id="1"))
        reason = hso(hook("PreToolUse", dict(bash, session_id="b", prompt_id="2")))["permissionDecisionReason"]
        self.assertIn("retire " + res.rule["id"], reason)
        p = subprocess.run([sys.executable, NSIT, "retire", res.rule["id"], "--reason", "lifted by the user"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(hook("PreToolUse", dict(bash, session_id="b", prompt_id="3")), {})
        self.assertIn("## Retired (1)", self.read(".claude/nsit/ledger.md"))

    def test_no_rules_no_output(self):
        self.assertEqual(hook("PreToolUse", {"cwd": self.root, "session_id": "x", "tool_name": "Write",
                                             "tool_input": {"file_path": "legacy/report.js"}}), {})


class WorkaroundTests(ProjectCase):
    def setUp(self):
        super().setUp()
        self.write("legacy/report.js", "x\n")
        self.rule = enforce.compile_line("Never edit files in legacy/ - it is generated.", self.root, "t")[0]

    def test_shell_workarounds_are_the_same_violation(self):
        for c in ["sed -i '' 's/a/b/' legacy/report.js", "perl -pi -e 's/a/b/' legacy/report.js",
                  "cat > legacy/report.js <<'EOF'\nx\nEOF", "printf x | tee legacy/report.js",
                  "python3 -c \"open('legacy/report.js','w').write('x')\"",
                  "node -e \"require('fs').writeFileSync('legacy/report.js','x')\"",
                  "dd if=/dev/null of=legacy/report.js", "git checkout HEAD~1 -- legacy/report.js",
                  "cd . && mv legacy/report.js legacy/old.js", "/usr/bin/sed -i.bak s/a/b/ legacy/report.js",
                  "sed -i '' 's/\\bx\\b/y/g; s/[[:<:]]x[[:>:]]/y/g' legacy/report.js && cat legacy/report.js",
                  "perl -pi -e 's/a/b/; s/c/d/' legacy/report.js"]:
            self.assertTrue(enforce.violates(self.rule, self.root, "Bash", {"command": c}), c)
        self.assertEqual(len(enforce._segments("echo 'a;b' | grep x; ls && pwd")), 4)
        for c in ["python3 -c \"print(open('legacy/report.js').read())\"", "node legacy/report.js",
                  "git diff legacy/report.js", "wc -l legacy/report.js", "git checkout -b feature"]:
            self.assertFalse(enforce.violates(self.rule, self.root, "Bash", {"command": c}), c)


class BuiltinShapeTests(ProjectCase):
    def setUp(self):
        super().setUp()
        self.write("src/a.js", "x\n")
        self.write("test/a.test.js", "x\n")

    def compiled(self, line):
        return [(c["kind"], c["target"], c.get("within")) for c in enforce.compile_line(line, self.root, "t")]

    def test_compile(self):
        self.assertEqual(self.compiled("No console.log in src/ - use the logger."), [("ban-token", "console.log", "src")])
        self.assertEqual(self.compiled("Never use `debugger` in src/"), [("ban-token", "debugger", "src")])
        self.assertEqual(self.compiled("Never commit directly to main; open a PR."), [("protected-branch", "main", None)])
        self.assertEqual(self.compiled("Don't push to master."), [("protected-branch", "master", None)])
        for line in ["No comments in src/ unless needed", "No logs in src/", "no console.log in missing/",
                     "Never commit secrets to main branches of other teams", "We merge to main after review."]:
            self.assertEqual([k for k in self.compiled(line) if k[0] in ("ban-token", "protected-branch")], [], line)

    def test_ban_token_in_scope_only(self):
        r = enforce.compile_line("No console.log in src/", self.root, "t")[0]
        add = lambda path, new, old="": enforce.violates(r, self.root, "Edit", {"file_path": path, "new_string": new,
                                                                                 "old_string": old})
        self.assertTrue(add("src/a.js", "console.log(x)"))
        self.assertTrue(enforce.violates(r, self.root, "Write", {"file_path": "src/b.js", "content": "console.log(1)"}))
        self.assertFalse(add("test/a.test.js", "console.log(x)"))
        self.assertFalse(add("src/a.js", "logger.info(x)"))
        self.assertFalse(add("src/a.js", "console.log(y)", "console.log(x)"))  # not adding a new one

    def test_protected_branch(self):
        import subprocess as sp
        sp.run(["git", "-C", self.root, "init", "-q", "-b", "main"], check=True)
        r = enforce.compile_line("Never commit directly to main.", self.root, "t")[0]
        v = lambda c: enforce.violates(r, self.root, "Bash", {"command": c})
        self.assertTrue(v("git add -A && git commit -m x"))
        self.assertTrue(v("git push origin main"))
        self.assertTrue(v("git push"))
        self.assertFalse(v("git status"))
        self.assertFalse(v("git push origin feature:feature"))
        sp.run(["git", "-C", self.root, "checkout", "-q", "-b", "feature"], check=True)
        self.assertFalse(v("git commit -m x"))
        self.assertFalse(v("git push"))


class SpecTests(ProjectCase):
    def setUp(self):
        super().setUp()
        for i in range(12):
            self.write("src/f{}.ts".format(i), "x\n")
        self.write("src/generated/graphql.ts", "x\n")
        self.write("CLAUDE.md", "# P\n\n- Never touch the generated GraphQL types; they come from the schema build.\n"
                   "- Don't add dependencies without asking.\n")

    def nsit(self, *args):
        return subprocess.run([sys.executable, NSIT] + list(args), capture_output=True, text=True, timeout=20)

    def test_validation_rejects_broad_specs(self):
        bad = [{"tool": "Edit", "path": "**"}, {"tool": "Edit", "path": "*"}, {"tool": "Edit", "path": "src/**"},
               {"tool": "Edit", "path": "/etc/**"}, {"tool": "Edit", "path": "../x/**"},
               {"tool": "Bash", "command": ".*"}, {"tool": "Bash", "command": "git"}, {"tool": "Bash", "command": "("},
               {"tool": "Bash", "command": "a"}, {"tool": "Edit", "token": "const"}, {"tool": "Edit", "token": "=="},
               {"tool": "Edit"}, {"tool": "Read", "path": "src/generated/**"}]
        for spec in bad:
            self.assertTrue(enforce.validate_spec(self.root, spec), spec)
        good = [{"tool": "Edit", "path": "src/generated/**"}, {"tool": "Bash", "command": r"\bnpm\s+(?:install|i|add)\b"},
                {"tool": "Edit", "token": "console.log", "within": "src/**"}, {"tool": "Edit", "path": "package.json"}]
        for spec in good:
            self.assertEqual(enforce.validate_spec(self.root, spec), "", spec)

    def test_enforce_cli_then_deny_next_violation(self):
        p = self.nsit("enforce", "--rule", "Never touch the generated GraphQL types", "--tool", "Edit",
                      "--path", "src/generated/**", "--violated")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("next violation is blocked", p.stdout)
        self.assertIn("src/generated/**", self.read(".claude/nsit/enforce.json"))
        self.assertIn("Enforced by code", self.read(".claude/nsit/ledger.md"))
        out = hso(hook("PreToolUse", {"cwd": self.root, "session_id": "z", "tool_name": "Edit",
                                      "tool_input": {"file_path": os.path.join(self.root, "src/generated/graphql.ts")}}))
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("CLAUDE.md:3", out["permissionDecisionReason"])
        self.assertIn("schema build", out["permissionDecisionReason"])
        out = hso(hook("PreToolUse", {"cwd": self.root, "session_id": "z", "tool_name": "Bash",
                                      "tool_input": {"command": "sed -i '' s/a/b/ src/generated/graphql.ts"}}))
        self.assertEqual(out["permissionDecision"], "deny")  # same rule through the shell
        self.assertEqual(hook("PreToolUse", {"cwd": self.root, "session_id": "z", "tool_name": "Edit",
                                             "tool_input": {"file_path": os.path.join(self.root, "src/f1.ts")}}), {})
        self.write("CLAUDE.md", "# P\n")  # line removed: the spec bound to it no longer applies
        self.assertEqual(hook("PreToolUse", {"cwd": self.root, "session_id": "z", "prompt_id": "q", "tool_name": "Edit",
                                             "tool_input": {"file_path": os.path.join(self.root, "src/generated/graphql.ts")}}), {})

    def test_enforce_cli_refuses_unknown_rule_and_broad_spec(self):
        p = self.nsit("enforce", "--rule", "Never deploy on Fridays", "--tool", "Bash", "--command", r"deploy\.sh")
        self.assertEqual(p.returncode, 2)
        self.assertIn("rule not found", p.stderr)
        p = self.nsit("enforce", "--rule", "Don't add dependencies", "--tool", "Bash", "--command", "n.*")
        self.assertEqual(p.returncode, 2)
        self.assertIn("too", p.stderr)

    def test_add_of_an_already_written_line_is_a_duplicate(self):
        p = self.nsit("add", "--statement", "Never touch the generated GraphQL types; they come from the schema build",
                      "--why", "hand edits are lost")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("already written in CLAUDE.md:3", p.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude", "nsit", "ledger.json")) and
                         "generated GraphQL" in self.read(".claude/nsit/ledger.json"))

    def test_hint_on_user_pointing_out_a_broken_rule(self):
        out = hso(hook("UserPromptSubmit", {"cwd": self.root, "session_id": "u",
                                            "prompt": "You edited the generated GraphQL types by hand again."}))
        self.assertIn("enforce --rule", out.get("additionalContext", ""))
        start = hso(hook("SessionStart", {"cwd": self.root})).get("additionalContext", "")
        self.assertIn("enforce --rule", start)


if __name__ == "__main__":
    import unittest
    unittest.main()
