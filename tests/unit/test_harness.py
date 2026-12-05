"""Self-test of tests/run.py with a stub `claude` (zero model calls)."""
from __future__ import annotations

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
        os.remove(os.path.join(proj, ".claude", "nsit", "ledger.json"))
        for a, out, expected in cases:
            ok, desc = harness.check(a, proj, out)
            self.assertEqual(ok, expected, desc)


if __name__ == "__main__":
    unittest.main()
