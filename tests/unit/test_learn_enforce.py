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

    def test_hidden_exit_status_counts_as_failure(self):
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
        self.assertIn("ECONNREFUSED", hso(out).get("additionalContext", ""))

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
        self.assertIn("next violation will be blocked", first["additionalContext"])
        second = hso(hook("PreToolUse", dict(edit, session_id="two")))
        self.assertEqual(second["permissionDecision"], "deny")
        reason = second["permissionDecisionReason"]
        for part in ["Never edit files in legacy/", "CLAUDE.md:3", "overwritten nightly", "ask the user to lift"]:
            self.assertIn(part, reason)
        ok = hook("PreToolUse", dict(edit, session_id="two", tool_input={"file_path": os.path.join(self.root, "src/a.js")}))
        self.assertEqual(ok, {})

    def test_ledger_rule_enforced_with_its_why(self):
        from nsitlib import ledger
        ledger.add_rule(self.root, {"statement": "Use pnpm, not npm", "why": "npm rewrites the pnpm lockfile",
                                    "source": {"who": "user"}})
        hits = enforce.check(self.root, "Bash", {"command": "npm install left-pad"}, ledger.load(self.root))
        self.assertEqual([(h["kind"], h["why"]) for h in hits], [("ban-tool", "npm rewrites the pnpm lockfile")])

    def test_no_rules_no_output(self):
        self.assertEqual(hook("PreToolUse", {"cwd": self.root, "session_id": "x", "tool_name": "Write",
                                             "tool_input": {"file_path": "legacy/report.js"}}), {})


if __name__ == "__main__":
    import unittest
    unittest.main()
