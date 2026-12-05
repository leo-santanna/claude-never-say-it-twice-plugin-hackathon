"""J1 capture loop (UserPromptSubmit signal -> Stop enforcement) and J5 dedupe/supersede."""
from __future__ import annotations

import json
import os
import subprocess
import sys

from helpers import CANARY_ENV_VALUE, NSIT, ProjectCase, sample_rule
from nsitlib import hooks, ledger, render, state


def hook(event, payload):
    p = subprocess.run([sys.executable, NSIT, "hook", event], input=json.dumps(payload),
                       capture_output=True, text=True, timeout=20)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout) if p.stdout else {}


class SignalTests(ProjectCase):
    def test_decision_phrases_detected(self):
        yes = [
            "By the way, we agreed in standup that every new function gets a JSDoc comment.",
            "From now on use npm, because the CI image only ships npm.",
            "Priya asked that bug fixes always come with a regression test.",
            "Don't use moment.js, we switched to date-fns.",
            "Use the query builder instead of raw SQL in src/db.",
            "Keep the old API until the redesign branch merges.",
            "We decided to stop using default exports.",
        ]
        no = [
            "Add a function shout(text) to src/index.js.",
            "What does greet() return?",
            "Fix the failing test in test/app.test.js please.",
        ]
        for p in yes:
            self.assertTrue(hooks.has_signal(p), p)
        for p in no:
            self.assertFalse(hooks.has_signal(p), p)


class CaptureLoopTests(ProjectCase):
    def test_signal_then_stop_blocks_once(self):
        sid = "sess-1"
        out = hook("UserPromptSubmit", {"cwd": self.root, "session_id": sid,
                                        "prompt": "From now on we use pnpm because npm breaks the lockfile."})
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("record it before finishing", ctx)
        blocked = hook("Stop", {"cwd": self.root, "session_id": sid, "stop_hook_active": False})
        self.assertEqual(blocked["decision"], "block")
        self.assertIn("From now on we use pnpm", blocked["reason"])
        self.assertIn(" skip", blocked["reason"])
        # second stop (or stop_hook_active) never blocks again
        self.assertEqual(hook("Stop", {"cwd": self.root, "session_id": sid}), {})

    def test_recording_clears_pending(self):
        sid = "sess-2"
        hook("UserPromptSubmit", {"cwd": self.root, "session_id": sid,
                                  "prompt": "We agreed: always run the linter before committing, CI rejects lint errors."})
        res = ledger.add_rule(self.root, {"statement": "Run the linter before committing.",
                                          "why": "CI rejects lint errors."})
        self.assertEqual(res.status, "added")
        # defaults: who = user, session and quote come from the signal
        src = res.rule["source"]
        self.assertEqual(src["who"], "user")
        self.assertEqual(src["session"], sid)
        self.assertIn("We agreed: always run the linter", src["quote"])
        self.assertEqual(hook("Stop", {"cwd": self.root, "session_id": sid}), {})

    def test_skip_clears_pending(self):
        sid = "sess-3"
        hook("UserPromptSubmit", {"cwd": self.root, "session_id": sid, "prompt": "Never mind, always fine."})
        p = subprocess.run([sys.executable, NSIT, "skip"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(hook("Stop", {"cwd": self.root, "session_id": sid}), {})

    def test_plain_prompt_writes_nothing(self):
        self.assertEqual(hook("UserPromptSubmit", {"cwd": self.root, "session_id": "s", "prompt": "Add a test."}), {})
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude")))

    def test_related_rules_offered_on_signal(self):
        ledger.add_rule(self.root, sample_rule())
        out = hook("UserPromptSubmit", {"cwd": self.root, "session_id": "s",
                                        "prompt": "From now on use npm instead of pnpm."})
        self.assertIn("r0001", out["hookSpecificOutput"]["additionalContext"])

    def test_state_is_redacted_and_gitignored(self):
        self.write(".env", "DB_PASSWORD={}\n".format(CANARY_ENV_VALUE))
        hook("UserPromptSubmit", {"cwd": self.root, "session_id": "s",
                                  "prompt": "Never commit the db password {}.".format(CANARY_ENV_VALUE)})
        self.assertNotIn(CANARY_ENV_VALUE, self.all_text())
        self.assertIn("state.json", self.read(".claude/nsit/.gitignore"))


class CleanLedgerTests(ProjectCase):
    def test_duplicate_not_added(self):
        ledger.add_rule(self.root, sample_rule())
        res = ledger.add_rule(self.root, sample_rule(statement="Use pnpm, never npm!"))
        self.assertEqual((res.status, res.rule["id"]), ("duplicate", "r0001"))
        self.assertEqual(len(ledger.load(self.root)["rules"]), 1)

    def test_related_without_decision_is_conflict(self):
        ledger.add_rule(self.root, sample_rule())
        res = ledger.add_rule(self.root, sample_rule(statement="Use npm for everything, not pnpm.",
                                                     why="The new CI image only ships npm."))
        self.assertEqual(res.status, "conflict")
        self.assertEqual([r["id"] for r in res.conflicts], ["r0001"])
        self.assertEqual(len(ledger.load(self.root)["rules"]), 1)

    def test_supersede_replaces_line_in_claude_md(self):
        ledger.add_rule(self.root, sample_rule())
        render.render(self.root)
        res = ledger.add_rule(self.root, sample_rule(statement="Use npm for everything.",
                                                     why="The new CI image only ships npm.",
                                                     supersedes="r0001"))
        self.assertEqual((res.status, res.replaced), ("added", ["r0001"]))
        render.render(self.root)
        md = self.read("CLAUDE.md")
        self.assertIn("Use npm for everything.", md)
        self.assertNotIn("Use pnpm, never npm.", md)
        old = ledger.load(self.root)["rules"][0]
        self.assertEqual((old["status"], old["superseded_by"]), ("superseded", "r0002"))
        audit = self.read(".claude/nsit/ledger.md")
        self.assertIn("## Superseded (1)", audit)
        self.assertIn("Replaced by: r0002", audit)
        self.assertIn("NOT instructions", audit)

    def test_same_topic_auto_supersedes(self):
        ledger.add_rule(self.root, sample_rule(topic="package-manager"))
        res = ledger.add_rule(self.root, sample_rule(statement="Use yarn.", why="Monorepo workspaces.",
                                                     topic="package-manager"))
        self.assertEqual(res.replaced, ["r0001"])
        self.assertEqual(len(ledger.active(ledger.load(self.root))), 1)

    def test_also_keeps_both(self):
        ledger.add_rule(self.root, sample_rule())
        res = ledger.add_rule(self.root, sample_rule(statement="Run pnpm install with --frozen-lockfile in CI.",
                                                     why="Reproducible builds."), also=True)
        self.assertEqual(res.status, "added")
        self.assertEqual(len(ledger.active(ledger.load(self.root))), 2)

    def test_unknown_supersedes_rejected(self):
        with self.assertRaises(ledger.LedgerError):
            ledger.add_rule(self.root, sample_rule(supersedes="r0099"))

    def test_scoped_and_global_never_both_surfaces(self):
        ledger.add_rule(self.root, sample_rule())
        ledger.add_rule(self.root, sample_rule(statement="Use the query builder, no raw SQL.", why="Injection risk.",
                                               scope={"paths": ["src/db/**"]}), also=True)
        render.render(self.root)
        md = self.read("CLAUDE.md")
        scoped = self.read(".claude/rules/nsit-src-db.md")
        self.assertNotIn("query builder", md)
        self.assertNotIn("pnpm", scoped)

    def test_cli_conflict_exit_3_then_supersede(self):
        run = lambda *a: subprocess.run([sys.executable, NSIT] + list(a), capture_output=True, text=True)
        run("add", "--statement", "Use pnpm, never npm.", "--why", "lockfile", "--who", "Dana")
        p = run("add", "--statement", "Use npm, not pnpm.", "--why", "CI image ships npm only")
        self.assertEqual(p.returncode, 3)
        self.assertIn("r0001", p.stdout)
        p = run("add", "--statement", "Use npm, not pnpm.", "--why", "CI image ships npm only", "--supersedes", "r0001")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("replaced r0001", p.stdout)
        self.assertEqual(state.load(self.root)["last_write"][:2], "20")
