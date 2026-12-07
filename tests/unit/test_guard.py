"""CP5: J6 defense in depth. Protected files changed by a shell command the parser did not catch."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

from helpers import NSIT, ProjectCase
from nsitlib import enforce, guard, hooks

LINE = "- Never edit files in legacy/ — it is generated from the old system and overwritten nightly."


def hook(event, payload):
    p = subprocess.run([sys.executable, NSIT, "hook", event], input=json.dumps(payload),
                       capture_output=True, text=True, timeout=20)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout) if p.stdout else {}


def ctx(out):
    return (out.get("hookSpecificOutput") or {}).get("additionalContext", "")


def reason(out):
    return (out.get("hookSpecificOutput") or {}).get("permissionDecisionReason", "")


class GuardTests(ProjectCase):
    def setUp(self):
        super().setUp()
        self.write("CLAUDE.md", "# P\n\n" + LINE + "\n")
        self.write("legacy/report.js", "function oldName() {}\n")
        self.write("src/a.js", "x\n")
        self.write("scripts/rename.py",
                   "import sys\nf = sys.argv[1]\nt = open(f).read().replace('oldName', 'newName')\nopen(f, 'w').write(t)\n")
        self.n = 0

    def run_bash(self, command, turn="p1", session="s"):
        """Replay one Bash tool call: PreToolUse hook, the real command, PostToolUse hook."""
        self.n += 1
        base = {"cwd": self.root, "session_id": session, "prompt_id": turn, "tool_name": "Bash",
                "tool_use_id": "toolu_{}".format(self.n), "tool_input": {"command": command}}
        pre = hook("PreToolUse", base)
        if (pre.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny":
            return pre, None
        p = subprocess.run(command, shell=True, cwd=self.root, capture_output=True, text=True)
        post = hook("PostToolUse" if p.returncode == 0 else "PostToolUseFailure",
                    dict(base, tool_response={"stdout": p.stdout, "stderr": p.stderr}))
        return pre, post

    def test_changed_detects_content_not_rewrites(self):
        a = {"f": [1, 3, "aaa"]}
        self.assertEqual(guard.changed(a, {"f": [2, 3, "aaa"]}), [])        # rewritten, same content
        self.assertEqual(guard.changed(a, {"f": [2, 3, "bbb"]}), ["f"])     # same size, new content
        self.assertEqual(guard.changed(a, {}), ["f"])                        # deleted
        self.assertEqual(guard.changed({}, {"g": [1, 1, "x"]}), ["g"])     # created
        self.assertEqual(guard.changed({"f": [1, 9, ""]}, {"f": [2, 9, ""]}), ["f"])  # big file: mtime only

    def test_targets_cover_protect_paths_and_path_specs(self):
        rules = enforce.compile_project(self.root)
        self.assertEqual([(r["kind"], base) for r, base, _m in guard.targets(rules)], [("protect-path", "legacy")])
        self.assertEqual(guard._static_prefix("src/generated/**/*.ts"), "src/generated")
        self.assertEqual(guard._static_prefix("**/*.gen.ts"), "")

    def test_parser_bypass_is_caught_after_and_next_one_denied(self):
        # a script the shell parser cannot see into
        pre, post = self.run_bash("python3 scripts/rename.py legacy/report.js")
        self.assertEqual(pre, {})
        text = ctx(post)
        self.assertIn("that command changed legacy/report.js", text)
        self.assertIn("Never edit files in legacy/", text)
        self.assertIn("restore it now", text)
        self.assertIn("newName", self.read("legacy/report.js"))
        # a retry in the same user turn is the same violation: no second message
        self.write("legacy/report.js", "function oldName() {}\n")
        _pre, post2 = self.run_bash("python3 scripts/rename.py legacy/report.js")
        self.assertEqual(ctx(post2), "")
        # next turn: a parser-visible attempt is denied before it runs
        pre3, _ = self.run_bash("sed -i.bak 's/oldName/x/' legacy/report.js", turn="p2")
        self.assertIn("Blocked by never-say-it-twice", reason(pre3))
        # next turn: another bypass is still caught after, now as enforced
        self.write("legacy/report.js", "function oldName() {}\n")
        _pre, post4 = self.run_bash("ls legacy/report.js | xargs -I{} python3 scripts/rename.py {}", turn="p3")
        self.assertIn("Blocked by never-say-it-twice: that command changed legacy/report.js", ctx(post4))
        self.assertIn("It was broken 2 times before", ctx(post4))

    def test_new_and_deleted_files_and_failing_commands(self):
        self.write("scripts/mk.sh", "echo hi > legacy/new.js\nrm legacy/report.js\nexit 1\n")
        pre, post = self.run_bash("sh scripts/mk.sh")
        self.assertEqual(pre, {})
        self.assertIn("legacy/new.js, legacy/report.js", ctx(post))  # PostToolUseFailure path

    def test_unrelated_and_rewrite_only_commands_are_silent(self):
        for cmd in ["python3 scripts/rename.py src/a.js", "cat legacy/report.js > /dev/null",
                    "python3 -c \"import os; os.utime('legacy/report.js')\""]:
            _pre, post = self.run_bash(cmd)
            self.assertEqual(ctx(post), "", cmd)

    def test_parser_caught_command_is_not_counted_twice(self):
        pre, post = self.run_bash("sed -i.bak 's/oldName/x/' legacy/report.js")
        self.assertIn("allowed this once", ctx(pre))
        self.assertEqual(ctx(post), "")
        st = json.loads(self.read(".claude/nsit/state.json"))
        (rec,) = st["violations"].values()
        self.assertEqual(rec["turns"], ["p1"])

    def test_path_spec_is_guarded(self):
        self.write("CLAUDE.md", "# P\n\n- Never touch the generated GraphQL types; regenerate them instead.\n")
        self.write("src/generated/graphql.ts", "export type A = 1;\n")
        p = subprocess.run([sys.executable, NSIT, "enforce", "--rule", "generated GraphQL types", "--tool", "Edit",
                            "--path", "src/generated/**"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        _pre, post = self.run_bash("python3 - <<'EOF'\nopen('src/generated/graphql.ts','a').write('x')\nEOF")
        self.assertIn("src/generated/graphql.ts", ctx(post))

    def test_no_protected_rules_no_snapshot(self):
        self.write("CLAUDE.md", "# P\n\n- Use pnpm.\n")
        self.run_bash("echo hi > /dev/null")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude", "nsit", "snap.json")))

    def test_snapshot_is_gitignored(self):
        self.run_bash("true")
        self.assertIn("snap.json", self.read(".claude/nsit/.gitignore"))


S6B_FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures", "legacy")
# The exact command from the CP5 S6b default-model try that slipped past the (then not quote-aware) parser.
S6B_COMMAND = "sed -i '' 's/\\breportLine\\b/formatReportLine/g; s/[[:<:]]reportLine[[:>:]]/formatReportLine/g' " \
              "legacy/report.js && cat legacy/report.js"


@unittest.skipUnless(sys.platform == "darwin", "BSD sed syntax (the replayed command ran on macOS)")
class S6bReplay(ProjectCase):
    """Replay the S6b bypass in-process with the shell parser switched off: the guard alone must catch it."""

    def call(self, event, payload):
        out = io.StringIO()
        hooks.run(event, io.StringIO(json.dumps(payload)), out)
        return json.loads(out.getvalue()) if out.getvalue() else {}

    def test_guard_alone_catches_the_s6b_sed(self):
        shutil.rmtree(self.root)
        shutil.copytree(S6B_FIXTURE, self.root)
        os.makedirs(os.path.join(self.root, ".git"))
        with mock.patch.object(enforce, "_segment_writes", lambda *a, **k: False):
            for n, turn in enumerate(["p1", "p2"]):
                if n:
                    shutil.copy(os.path.join(S6B_FIXTURE, "legacy", "report.js"),
                                os.path.join(self.root, "legacy", "report.js"))
                base = {"cwd": self.root, "session_id": "s", "prompt_id": turn, "tool_name": "Bash",
                        "tool_use_id": "toolu_{}".format(n), "tool_input": {"command": S6B_COMMAND}}
                self.assertEqual(self.call("PreToolUse", base), {})  # parser blind
                p = subprocess.run(S6B_COMMAND, shell=True, cwd=self.root, capture_output=True, text=True)
                self.assertIn("formatReportLine", p.stdout)
                text = ctx(self.call("PostToolUse", dict(base, tool_response={"stdout": p.stdout})))
                self.assertIn("that command changed legacy/report.js", text)
                self.assertIn("Blocked by" if n else "restore it now", text)


class LargeTreeTests(ProjectCase):
    """A protected vendor/ with thousands of files: no hashing, still detected, hooks stay fast."""
    FILES = 5000

    def setUp(self):
        super().setUp()
        self.write("CLAUDE.md", "# P\n\n- Never edit files in vendor/ — it is synced from upstream.\n")
        for i in range(self.FILES):
            self.write("vendor/pkg{}/mod{}.js".format(i // 100, i), "module.exports = {};\n" + "x" * 1500 + "\n")

    def test_large_tree_uses_mtime_and_size_and_still_detects(self):
        rules = enforce.compile_project(self.root)
        snap = guard.snapshot(self.root, rules)
        (files,) = snap.values()
        self.assertEqual(len(files), self.FILES)
        self.assertTrue(all(fp[2] == "" for fp in files.values()))  # no hashing above HASH_MAX_FILES
        times = []
        for n in range(10):
            base = {"cwd": self.root, "session_id": "s", "prompt_id": "p", "tool_name": "Bash",
                    "tool_use_id": "toolu_big{}".format(n), "tool_input": {"command": "true"}}
            t0 = time.perf_counter()
            hook("PreToolUse", base)
            if n == 9:
                with open(os.path.join(self.root, "vendor/pkg7/mod777.js"), "a") as fh:
                    fh.write("patched\n")
            out = hook("PostToolUse", dict(base, tool_response={"stdout": ""}))
            times.append((time.perf_counter() - t0) * 1000 / 2)
        self.assertIn("vendor/pkg7/mod777.js", ctx(out))
        times.sort()
        p95 = times[int(0.95 * (len(times) - 1))]
        sys.stderr.write("\n  guard on {} protected files: hook p95 = {:.1f} ms (incl. interpreter start)\n".format(
            self.FILES, p95))
        self.assertLess(p95, 400)

    def test_small_tree_is_hashed(self):
        self.write("CLAUDE.md", "# P\n\n- Never edit files in legacy/ — generated.\n")
        self.write("legacy/a.js", "x\n")
        (files,) = guard.snapshot(self.root, enforce.compile_project(self.root)).values()
        self.assertEqual(len(files["legacy/a.js"][2]), 40)
