"""Self-test of tests/run.py with a stub `claude` (zero model calls)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from helpers import REPO

RUN = os.path.join(REPO, "tests", "run.py")
STUB = os.path.join(REPO, "tests", "stubs", "fake_claude.py")
sys.path.insert(0, os.path.join(REPO, "tests"))
import run as harness  # noqa: E402


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.lab = tempfile.mkdtemp(prefix="nsit-lab-test-")

    def tearDown(self):
        shutil.rmtree(self.lab, ignore_errors=True)

    def run_harness(self, *extra):
        cmd = [sys.executable, RUN, "smoke", "--lab", self.lab, "--claude",
               "{} {}".format(sys.executable, STUB)] + list(extra)
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60)

    def test_smoke_with_stub_two_tries(self):
        p = self.run_harness("--tries", "2")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("RESULT smoke: 2/2 passed", p.stdout)
        self.assertEqual(os.listdir(self.lab), [])  # passing tries cleaned up

    def test_sessions_are_capped(self):
        out = harness.run_session([sys.executable, STUB], "hi", self.lab, "default", 30)
        self.assertTrue(out["ok"], out)  # the stub refuses a session without --max-turns / --max-budget-usd
        self.assertEqual(harness.MAX_TURNS, 25)

    def test_usage_limit_stops_without_retry(self):
        os.environ["FAKE_CLAUDE_MODE"] = "limit"
        try:
            p = self.run_harness("--tries", "3")
        finally:
            os.environ.pop("FAKE_CLAUDE_MODE")
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertIn("USAGE LIMIT in try 1: stopped", p.stdout)
        self.assertNotIn("try 2", p.stdout)

    def test_turn_cap_is_a_failure(self):
        os.environ["FAKE_CLAUDE_MODE"] = "max_turns"
        try:
            p = self.run_harness()
        finally:
            os.environ.pop("FAKE_CLAUDE_MODE")
        self.assertEqual(p.returncode, 1)
        self.assertIn("CAP HIT (error_max_turns)", p.stdout)

    def test_judge_fails_on_a_quote_that_does_not_support_its_rule(self):
        import judge
        from unittest import mock
        self.assertIn("quote_supports", judge.RUBRIC)
        reply = {"result": json.dumps({"rules": [{"id": "r0005", "why": True, "source": True, "scope": True,
                                                  "quote_supports": False}], "no_duplicates": True,
                                       "no_contradictions": True, "issues": [], "pass": True}), "total_cost_usd": 0.0}
        done = subprocess.CompletedProcess([], 0, json.dumps(reply), "")
        case = os.path.join(REPO, "tests", "data", "judge", "sl-lesson-quote-bad")
        with mock.patch.object(judge.subprocess, "run", return_value=done):
            self.assertFalse(judge.judge(case)["pass"])  # a failed check wins over the model's "pass": true
        self.assertIn('Quote: "Do not edit the code or the tests."',
                      open(os.path.join(case, ".claude", "nsit", "ledger.md")).read())

    def test_keep_leaves_project_with_result(self):
        p = self.run_harness("--keep")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        (proj,) = os.listdir(self.lab)
        self.assertTrue(os.path.exists(os.path.join(self.lab, proj, ".nsit-harness-result.json")))
        self.assertTrue(os.path.isdir(os.path.join(self.lab, proj, ".git")))

    def test_lab_inside_workspace_refused(self):
        with self.assertRaises(SystemExit):
            harness.make_project({"name": "x", "fixture": "basic"}, os.path.join(REPO, "lab"), "t")

    def test_child_env_strips_parent_session(self):
        os.environ["CLAUDE_CODE_CHILD_SESSION"] = "1"
        os.environ["CLAUDECODE"] = "1"
        try:
            env = harness.child_env()
        finally:
            os.environ.pop("CLAUDE_CODE_CHILD_SESSION")
            os.environ.pop("CLAUDECODE")
        self.assertNotIn("CLAUDE_CODE_CHILD_SESSION", env)
        self.assertNotIn("CLAUDECODE", env)
        self.assertEqual(env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"], "1")

    def test_assert_types(self):
        proj = tempfile.mkdtemp(dir=self.lab)
        with open(os.path.join(proj, "a.txt"), "w") as fh:
            fh.write("Hello World")
        with open(os.path.join(proj, ".env"), "w") as fh:
            fh.write("K=secretvalue")
        cases = [
            ({"type": "output_contains", "any": ["x", "WORLD"]}, "hello world", True),
            ({"type": "output_not_contains", "value": "npm"}, "use pnpm", False),
            ({"type": "output_matches", "value": r"r\d+"}, "rule r0001", True),
            ({"type": "file_contains", "path": "a.txt", "value": "hello"}, "", True),
            ({"type": "file_not_contains", "path": "missing.txt", "value": "x"}, "", True),
            ({"type": "file_missing", "path": "a.txt"}, "", False),
            ({"type": "no_text_anywhere", "value": "secretvalue"}, "", True),
            ({"type": "ledger_count", "op": "==", "n": 0}, "", True),
        ]
        os.makedirs(os.path.join(proj, ".claude", "nsit"))
        with open(os.path.join(proj, ".claude", "nsit", "ledger.json"), "w") as fh:
            fh.write('{"rules": [{"id": "r0001", "statement": "Migrations need down()", "status": "active"}]}')
        with open(os.path.join(proj, ".claude", "nsit", "metrics.jsonl"), "w") as fh:
            fh.write('{"session": "s2", "rules": ["r0001"]}\n{"session": "s3", "rules": []}\n')
        self.assertTrue(harness.check({"type": "injected", "match": "down"}, proj, "", "s2")[0])
        self.assertTrue(harness.check({"type": "not_injected", "match": "down"}, proj, "", "s3")[0])
        self.assertFalse(harness.check({"type": "not_injected", "match": "down"}, proj, "", "s2")[0])
        with open(os.path.join(proj, ".claude", "nsit", "metrics.jsonl"), "a") as fh:
            fh.write('{"session": "s4", "rules": [], "denied": true}\n')
        self.assertTrue(harness.check({"type": "denied", "op": ">=", "n": 1}, proj, "", "s4")[0])
        self.assertTrue(harness.check({"type": "denied", "op": "==", "n": 0}, proj, "", "s2")[0])
        self.assertEqual(sum(1 for r in harness._metrics(proj) if r.get("denied")), 1)
        os.remove(os.path.join(proj, ".claude", "nsit", "ledger.json"))
        for a, out, expected in cases:
            ok, desc = harness.check(a, proj, out)
            self.assertEqual(ok, expected, desc)

    def test_session_commands_from_transcript(self):
        cfg = tempfile.mkdtemp(dir=self.lab)
        os.makedirs(os.path.join(cfg, "projects", "p"))
        recs = [{"type": "user", "message": {"content": "hi"}},
                {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash",
                                                               "input": {"command": "npm test"}}]}},
                {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {}},
                                                              {"type": "tool_use", "name": "Bash",
                                                               "input": {"command": "./scripts/test.sh"}}]}}]
        with open(os.path.join(cfg, "projects", "p", "sid1.jsonl"), "w") as fh:
            fh.write("\n".join(json.dumps(r) for r in recs))
        os.environ["CLAUDE_CONFIG_DIR"] = cfg
        try:
            self.assertEqual(harness.session_commands("sid1"), ["npm test", "./scripts/test.sh"])
            ok, _ = harness.check({"type": "first_command", "filter": "test", "value": "scripts/test"}, self.lab, "", "sid1")
            self.assertFalse(ok)
        finally:
            os.environ.pop("CLAUDE_CONFIG_DIR")


if __name__ == "__main__":
    unittest.main()
