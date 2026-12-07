"""CP3: detector quality, decision quote, J3 task/command scope, J2 expiry and staleness."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

from helpers import NSIT, REPO, ProjectCase, sample_rule
from nsitlib import conditions, detect, ledger, render

sys.path.insert(0, os.path.join(REPO, "tests"))
import detector_eval  # noqa: E402


def hook(event, payload):
    p = subprocess.run([sys.executable, NSIT, "hook", event], input=json.dumps(payload),
                       capture_output=True, text=True, timeout=20)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout) if p.stdout else {}


def ctx(out):
    return (out.get("hookSpecificOutput") or {}).get("additionalContext", "")


def nsit(*args):
    return subprocess.run([sys.executable, NSIT] + list(args), capture_output=True, text=True, timeout=20)


class DetectorTests(ProjectCase):
    def test_quality_on_offline_sets(self):
        floors = {"decisions_blind.json": (0.8, 0.9)}  # blind set: measured once, regression floor only
        for name in detector_eval.SETS:
            r = detector_eval.evaluate(name)
            p_min, r_min = floors.get(name, (0.9, 0.9))
            self.assertGreaterEqual(r["recall"], r_min, (name, r["misses"]))
            self.assertGreaterEqual(r["precision"], p_min, (name, r["false_alarms"]))

    def test_quote_is_decision_sentence_capped(self):
        prompt = ("Add a function farewell(name) to src/index.js and export it. Also, Priya from QA asked that every "
                  "new function gets a JSDoc comment, because the docs site is generated from them.")
        q = detect.decision_quote(prompt)
        self.assertTrue(q.startswith("Also, Priya from QA asked"))
        self.assertNotIn("farewell", q)
        long = "Note that " + "x " * 300
        self.assertLessEqual(len(detect.decision_quote(long)), 200)


class TaskCommandScopeTests(ProjectCase):
    def setUp(self):
        super().setUp()
        ledger.add_rule(self.root, sample_rule(statement="Every migration needs a down() step.",
                                               why="Rollbacks are part of deploys.", scope={"tasks": ["migration"]}))
        ledger.add_rule(self.root, sample_rule(statement="Run make check before git commit.",
                                               why="CI is slow.", scope={"commands": ["git commit"]}), also=True)
        render.render(self.root)

    def test_not_in_instruction_files(self):
        md = self.read("CLAUDE.md")  # only the pointer line, never the rule text
        self.assertIn("Also kept: 2 task/command rules", md)
        self.assertNotIn("down()", md)
        self.assertNotIn("make check", md)
        self.assertEqual([f for f in os.listdir(os.path.join(self.root, ".claude")) if f == "rules"], [])
        audit = self.read(".claude/nsit/ledger.md")
        self.assertIn("Scope: tasks mentioning migration", audit)
        self.assertIn("How each active rule reaches Claude", audit)
        self.assertIn("- Tasks (1):", audit)
        self.assertIn("Scope: commands matching git commit", audit)

    def test_task_rule_on_matching_prompt_once(self):
        out = hook("UserPromptSubmit", {"cwd": self.root, "session_id": "a",
                                        "prompt": "Create the migrations for the users table."})
        self.assertIn("down() step", ctx(out))
        again = hook("UserPromptSubmit", {"cwd": self.root, "session_id": "a", "prompt": "Another migration please."})
        self.assertNotIn("down() step", ctx(again))
        other = hook("UserPromptSubmit", {"cwd": self.root, "session_id": "b", "prompt": "Fix the navbar."})
        self.assertNotIn("down() step", ctx(other))

    def test_command_rule_before_matching_command(self):
        payload = {"cwd": self.root, "session_id": "s", "tool_name": "Bash",
                   "tool_input": {"command": "git add -A && git commit -m wip"}}
        out = hook("PreToolUse", payload)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PreToolUse")
        self.assertIn("make check", ctx(out))
        self.assertEqual(hook("PreToolUse", payload), {})  # once per session
        self.assertEqual(hook("PreToolUse", dict(payload, tool_input={"command": "git status"}, session_id="t")), {})

    def test_regex_pattern_and_scope_exclusivity(self):
        r = {"status": "active", "scope": {"commands": ["/^npm (i|install)\\b/"]}}
        self.assertTrue(ledger._match_any(r["scope"]["commands"], "npm i lodash"))
        self.assertFalse(ledger._match_any(r["scope"]["commands"], "pnpm i lodash"))
        with self.assertRaises(ledger.LedgerError):
            ledger.add_rule(self.root, sample_rule(statement="X.", scope={"paths": ["a/**"], "tasks": ["b"]}))


class UntilTests(ProjectCase):
    def test_parse_until(self):
        self.assertEqual(conditions.parse_until("branch:redesign"), {"type": "branch_merged", "value": "redesign"})
        self.assertEqual(conditions.parse_until("2027-01-31"), {"type": "date", "value": "2027-01-31"})
        self.assertEqual(conditions.parse_until("release:v2.*")["type"], "tag")
        for bad in ("someday", "date:tomorrow", "branch:"):
            with self.assertRaises(ValueError):
                conditions.parse_until(bad)

    def test_date_and_version_and_file(self):
        self.assertTrue(conditions.expiry_reason(self.root, {"type": "date", "value": "2000-01-01"}))
        self.assertFalse(conditions.expiry_reason(self.root, {"type": "date", "value": "2999-01-01"}))
        self.write("package.json", '{"version": "1.9.3"}')
        exp = {"type": "version", "value": "2.0.0"}
        self.assertFalse(conditions.expiry_reason(self.root, exp))
        self.write("package.json", '{"version": "2.0.1"}')
        self.assertIn("2.0.1", conditions.expiry_reason(self.root, exp))
        self.assertFalse(conditions.expiry_reason(self.root, {"type": "file_exists", "value": "NEW.md"}))
        self.write("NEW.md", "x")
        self.assertTrue(conditions.expiry_reason(self.root, {"type": "file_exists", "value": "NEW.md"}))

    def test_session_start_ends_rule_once_and_removes_line(self):
        nsit("add", "--statement", "Keep the v1 endpoints.", "--why", "Mobile app still uses them.",
             "--until", "date:2999-01-01")
        self.assertIn("Keep the v1 endpoints.", self.read("CLAUDE.md"))
        data = ledger.load(self.root)
        data["rules"][0]["expires"]["value"] = "2000-01-01"  # time passes
        ledger.save(self.root, data)
        first = ctx(hook("SessionStart", {"cwd": self.root}))
        self.assertIn("have ENDED", first)
        self.assertIn("the date 2000-01-01 has passed", first)
        self.assertNotIn("Keep the v1 endpoints.", self.read("CLAUDE.md"))
        self.assertIn("## Expired (1)", self.read(".claude/nsit/ledger.md"))
        self.assertNotIn("ENDED", ctx(hook("SessionStart", {"cwd": self.root})))


class GitExpiryTests(ProjectCase):
    def setUp(self):
        super().setUp()
        shutil.rmtree(os.path.join(self.root, ".git"))
        self.git("init", "-q", "-b", "main")
        self.write("a.txt", "a")
        self.git("add", "-A")
        self.git("commit", "-qm", "init")

    def git(self, *args):
        subprocess.run(["git", "-C", self.root, "-c", "user.name=t", "-c", "user.email=t@t.invalid"] + list(args),
                       check=True, capture_output=True)

    def test_branch_merged(self):
        self.git("checkout", "-qb", "redesign")
        self.write("b.txt", "b")
        self.git("add", "-A")
        self.git("commit", "-qm", "work")
        self.git("checkout", "-q", "main")
        exp = conditions.baseline(self.root, {"type": "branch_merged", "value": "redesign"})
        self.assertFalse(exp["already_merged"])
        self.assertEqual(conditions.expiry_reason(self.root, exp), "")
        self.git("merge", "-q", "--no-ff", "redesign", "-m", "merge")
        self.assertIn("branch redesign was merged into main", conditions.expiry_reason(self.root, exp))
        self.git("branch", "-qD", "redesign")  # deleted after merge: stored tip still proves it
        self.assertTrue(conditions.expiry_reason(self.root, exp))

    def test_branch_not_diverged_yet_waits(self):
        self.git("branch", "redesign")  # same commit as main
        exp = conditions.baseline(self.root, {"type": "branch_merged", "value": "redesign"})
        self.assertTrue(exp["already_merged"])
        self.assertEqual(conditions.expiry_reason(self.root, exp), "")
        self.git("checkout", "-q", "redesign")
        self.write("c.txt", "c")
        self.git("add", "-A")
        self.git("commit", "-qm", "work")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "redesign")  # fast-forward
        self.assertTrue(conditions.expiry_reason(self.root, exp))

    def test_tag(self):
        exp = {"type": "tag", "value": "v2.*"}
        self.assertEqual(conditions.expiry_reason(self.root, exp), "")
        self.git("tag", "v2.0.0")
        self.assertIn("v2.0.0", conditions.expiry_reason(self.root, exp))


class StalenessTests(ProjectCase):
    def setUp(self):
        super().setUp()
        self.write("package.json", json.dumps({"scripts": {"lint": "x", "test": "y", "build": "z"}}))
        self.write("src/lib/helpers.js", "")
        self.write("scripts/deploy.sh", "")
        self.write("Makefile", "check:\n\techo ok\nmodels:\n\techo m\n")

    def test_human_lines_flagged_with_fixes(self):
        self.write("CLAUDE.md", "# Notes\n\n- Run `npm run lint:legacy` before committing.\n"
                                "- Helpers live in `src/utils/helpers.js`.\n"
                                "- Deploy with `scripts/deploy.sh`; build with `npm run build`; then `make chek`.\n"
                                "- Use `npm install` and `pnpm test` as usual; see https://example.com/a/b.\n")
        found = {f["token"]: f for f in conditions.scan_staleness(self.root)}
        self.assertEqual(set(found), {"npm run lint:legacy", "src/utils/helpers.js", "make chek"})
        self.assertEqual(found["npm run lint:legacy"]["fix"], "npm run lint")
        self.assertEqual(found["src/utils/helpers.js"]["fix"], "src/lib/helpers.js")
        self.assertEqual(found["make chek"]["fix"], "make check")
        self.assertEqual(found["npm run lint:legacy"]["where"], "CLAUDE.md:3")

    def test_rules_files_and_session_start_notice(self):
        self.write(".claude/rules/api.md", "---\npaths: [\"src/api/**\"]\n---\nUse `src/api/client.ts` for calls.\n")
        out = ctx(hook("SessionStart", {"cwd": self.root}))
        self.assertIn("Possibly stale project instructions", out)
        self.assertIn(".claude/rules/api.md:4 `src/api/client.ts`", out)
        self.assertLessEqual(len(out) // 4, 800)

    def test_clean_project_has_no_findings(self):
        self.write("CLAUDE.md", "Run `npm run lint` and `make check`. Helpers: `src/lib/helpers.js`, `helpers.js`.\n")
        self.assertEqual(conditions.scan_staleness(self.root), [])


class EditAndHintTests(ProjectCase):
    def test_folder_hint_then_edit_moves_rule(self):
        os.makedirs(os.path.join(self.root, "src"))
        p = nsit("add", "--statement", "Code in src/ never calls console.log; use log().", "--why", "Prod logs.")
        self.assertIn('edit r0001 --paths "src/**"', p.stdout)
        self.assertIn("console.log", self.read("CLAUDE.md"))
        e = nsit("edit", "r0001", "--paths", "src/**")
        self.assertEqual(e.returncode, 0, e.stderr)
        self.assertNotIn("console.log", self.read("CLAUDE.md"))
        self.assertIn("console.log", self.read(".claude/rules/nsit-src.md"))


class ScenarioPromptTests(ProjectCase):
    def test_trigger_free_scenario_is_really_undetected(self):
        with open(os.path.join(REPO, "tests", "scenarios", "s1c-trigger-free.json")) as fh:
            prompt = json.load(fh)["sessions"][0]["prompt"]
        self.assertFalse(detect.has_signal(prompt))

    def test_stale_fixture_is_flagged(self):
        found = conditions.scan_staleness(os.path.join(REPO, "tests", "fixtures", "stale"))
        self.assertEqual({f["token"] for f in found}, {"npm run lint:legacy", "src/utils/format.js"})


class InferAndStrengthTests(ProjectCase):
    def test_infer_until_from_wording(self):
        self.assertEqual(conditions.infer_until("Until the redesign branch is merged, put strings in x.")["value"],
                         "redesign")
        self.assertEqual(conditions.infer_until("keep it until 2027-01-31")["type"], "date")
        self.assertEqual(conditions.infer_until("Wait until the tests pass"), {})
        r = ledger.add_rule(self.root, sample_rule(statement="Until the redesign branch is merged, use the old loader."))
        self.assertEqual(r.rule["expires"]["type"], "branch_merged")
        self.assertTrue(r.rule["expires"]["inferred"])

    def test_weak_signal_reminds_but_never_blocks(self):
        prompt = "Prices shown to customers include VAT."
        self.assertEqual(detect.signal_strength(prompt), "weak")
        out = hook("UserPromptSubmit", {"cwd": self.root, "session_id": "w", "prompt": prompt})
        self.assertIn("may state a project decision", ctx(out))
        self.assertEqual(hook("Stop", {"cwd": self.root, "session_id": "w"}), {})

    def test_requests_mentioning_rules_are_not_signals(self):
        self.assertEqual(detect.signal_strength(
            "Then list, verbatim, every project rule or convention that was shown to you in this session."), "")
        self.assertEqual(detect.signal_strength("Answer in one sentence without using any tools."), "")


class UntilValidationAndHintTests(ProjectCase):
    def test_past_or_today_date_rejected_without_wording(self):
        with self.assertRaises(ledger.LedgerError):
            ledger.add_rule(self.root, sample_rule(expires={"type": "date", "value": "2000-01-01"}))

    def test_wording_beats_wrong_explicit_date(self):
        r = ledger.add_rule(self.root, sample_rule(
            statement="Put new UI strings in src/strings-legacy.json.",
            source={"who": "user", "quote": "Until the redesign branch is merged, put new UI strings there."},
            expires={"type": "date", "value": "2000-01-01"})).rule
        self.assertEqual((r["expires"]["type"], r["expires"]["value"]), ("branch_merged", "redesign"))

    def test_hint_only_for_folders_not_files(self):
        for d in ("src/db", "web"):
            os.makedirs(os.path.join(self.root, d))
        self.write("src/strings-legacy.json", "{}")
        p = nsit("add", "--statement", "Put new UI strings in src/strings-legacy.json.", "--why", "Loader.")
        self.assertNotIn("hint:", p.stdout)
        p = nsit("add", "--statement", "In src/db build SQL only with the sql tag.", "--why", "Injection.", "--also")
        self.assertIn('--paths "src/db/**"', p.stdout)


class StrictFixTests(ProjectCase):
    def test_only_unambiguous_replacements(self):
        self.write("package.json", json.dumps({"scripts": {"lint": "a", "lint:fix": "b", "test:unit": "c", "build": "d"}}))
        self.write("src/a/util.js", "")
        self.write("src/b/util.js", "")
        self.write("lib/only.js", "")
        self.write("CLAUDE.md", "Run `npm run lint:legacy`. Run `npm run test-unit`. Run `npm run deploy`. "
                                "See `src/util.js` and `src/only.js`.\n")
        found = {f["token"]: f["fix"] for f in conditions.scan_staleness(self.root)}
        self.assertEqual(found["npm run lint:legacy"], "")       # lint and lint:fix: ambiguous
        self.assertEqual(found["npm run test-unit"], "npm run test:unit")
        self.assertEqual(found["npm run deploy"], "")
        self.assertEqual(found["src/util.js"], "")                # two files named util.js
        self.assertEqual(found["src/only.js"], "lib/only.js")     # moved file

    def test_notice_says_no_replacement(self):
        self.write("CLAUDE.md", "Deploy with `scripts/ship.sh`.\n")
        out = ctx(hook("SessionStart", {"cwd": self.root}))
        self.assertIn("no replacement found", out)
        self.assertIn("propose ONE exact change", out)
