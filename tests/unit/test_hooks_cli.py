from __future__ import annotations

import ast
import glob
import io
import json
import os
import subprocess
import sys
import time

from helpers import NSIT, REPO, ProjectCase, sample_rule
from nsitlib import hooks, ledger, render, util


def run_hook(event: str, payload: dict, env_extra=None):
    env = dict(os.environ)
    env.update(env_extra or {})
    proc = subprocess.run([sys.executable, NSIT, "hook", event], input=json.dumps(payload),
                          capture_output=True, text=True, env=env, timeout=20)
    return proc


class HookTests(ProjectCase):
    def test_no_ledger_injects_protocol_only_and_writes_nothing(self):
        proc = run_hook("SessionStart", {"cwd": self.root, "source": "startup"})
        self.assertEqual(proc.returncode, 0)
        ctx = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("nsit.py\" add --statement", ctx)
        self.assertLessEqual(util.approx_tokens(ctx), 330)  # target: <= 800 at SessionStart
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude")))

    def test_session_start_renders_and_injects_when_out_of_sync(self):
        ledger.add_rule(self.root, sample_rule())  # ledger written, not rendered yet
        proc = run_hook("SessionStart", {"cwd": self.root, "source": "startup"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("Use pnpm, never npm.", ctx)
        self.assertLessEqual(util.approx_tokens(ctx), hooks.SESSION_START_TOKENS)
        self.assertIn(render.BEGIN, self.read("CLAUDE.md"))
        # in sync now: second start injects only the protocol (CLAUDE.md is loaded natively)
        ctx2 = json.loads(run_hook("SessionStart", {"cwd": self.root}).stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("Use pnpm, never npm.", ctx2)

    def test_child_guard(self):
        ledger.add_rule(self.root, sample_rule())
        proc = run_hook("SessionStart", {"cwd": self.root}, {"NSIT_CHILD": "1"})
        self.assertEqual((proc.returncode, proc.stdout), (0, ""))

    def test_bad_input_and_internal_error_never_break(self):
        self.write(".claude/nsit/ledger.json", "{not json")
        out = io.StringIO()
        rc = hooks.run("SessionStart", stdin=io.StringIO("garbage"), stdout=out)
        self.assertEqual((rc, out.getvalue()), (0, ""))
        self.assertIn("LedgerError", self.read(".claude/nsit/errors.log"))

    def test_unknown_event_is_noop(self):
        proc = run_hook("Notification", {"cwd": self.root})
        self.assertEqual((proc.returncode, proc.stdout), (0, ""))

    def test_metrics_written_when_enabled(self):
        ledger.add_rule(self.root, sample_rule())
        run_hook("SessionStart", {"cwd": self.root}, {"NSIT_METRICS": "1"})
        rec = json.loads(self.read(".claude/nsit/metrics.jsonl").splitlines()[0])
        self.assertEqual(rec["event"], "SessionStart")
        self.assertGreater(rec["injected_tokens"], 0)

    def test_latency_p95_under_target(self):
        ledger.add_rule(self.root, sample_rule())
        render.render(self.root)
        times = []
        for _ in range(15):
            t0 = time.perf_counter()
            run_hook("SessionStart", {"cwd": self.root})
            times.append((time.perf_counter() - t0) * 1000)
        times.sort()
        p95 = times[int(0.95 * (len(times) - 1))]
        print("\n  SessionStart hook wall time p95 = {:.1f} ms (incl. interpreter start)".format(p95))
        self.assertLess(p95, 150)


class CliTests(ProjectCase):
    def nsit(self, *args, stdin=""):
        return subprocess.run([sys.executable, NSIT] + list(args), input=stdin, capture_output=True,
                              text=True, timeout=20)

    def test_add_list_render(self):
        p = self.nsit("add", "--statement", "Use pnpm.", "--why", "lockfile", "--who", "Dana",
                      "--paths", "web/**")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("saved r0001", p.stdout)
        self.assertTrue(os.path.exists(os.path.join(self.root, ".claude/rules/nsit-web.md")))
        self.assertIn("Use pnpm.", self.nsit("list").stdout)
        self.assertEqual(self.nsit("render").stdout, "")

    def test_add_json_and_rejection(self):
        p = self.nsit("add", "--json", "-", stdin=json.dumps(sample_rule()))
        self.assertEqual(p.returncode, 0, p.stderr)
        bad = self.nsit("add", "--why", "x")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("needs a statement", bad.stderr)

    def test_redact_command(self):
        p = self.nsit("redact", stdin="token=" + "abcdefghijk123")
        self.assertNotIn("abcdefghijk123", p.stdout)


class CompatTests(ProjectCase):
    def test_sources_parse_as_python_39(self):
        """Static guard for the 3.9 target (real 3.9 run happens in a container)."""
        files = glob.glob(os.path.join(REPO, "solution", "**", "*.py"), recursive=True)
        files += glob.glob(os.path.join(REPO, "tests", "**", "*.py"), recursive=True)
        self.assertTrue(files)
        for path in files:
            with open(path, encoding="utf-8") as fh:
                ast.parse(fh.read(), filename=path, feature_version=(3, 9))

    def test_hooks_json_points_at_entry(self):
        with open(os.path.join(REPO, "solution", "hooks", "hooks.json")) as fh:
            cfg = json.load(fh)
        for event in ("SessionStart", "UserPromptSubmit", "Stop"):
            cmd = cfg["hooks"][event][0]["hooks"][0]["command"]
            self.assertIn("${CLAUDE_PLUGIN_ROOT}/scripts/nsit.py\" hook " + event, cmd)
