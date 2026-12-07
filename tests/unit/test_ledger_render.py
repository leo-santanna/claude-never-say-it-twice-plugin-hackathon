from __future__ import annotations

import hashlib
import json
import os

from helpers import CANARY_ANTHROPIC, CANARY_ENV_VALUE, ProjectCase, sample_rule
from nsitlib import ledger, render


def add(root, fields):
    res = ledger.add_rule(root, fields, also=True)
    assert res.status == "added", res.status
    return res.rule


class LedgerTests(ProjectCase):
    def test_add_fills_source_and_ids(self):
        r1 = add(self.root, sample_rule())
        r2 = add(self.root, sample_rule(statement="Tabs, not spaces."))
        self.assertEqual((r1["id"], r2["id"]), ("r0001", "r0002"))
        self.assertEqual(r1["source"]["who"], "Dana (tech lead)")
        self.assertTrue(r1["source"]["when"].endswith("Z"))
        self.assertEqual(r1["status"], "active")
        data = json.loads(self.read(".claude/nsit/ledger.json"))
        self.assertEqual(len(data["rules"]), 2)
        self.assertEqual(data["next_id"], 3)

    def test_required_fields(self):
        with self.assertRaises(ledger.LedgerError):
            ledger.add_rule(self.root, sample_rule(statement=""))
        self.assertFalse(os.path.exists(ledger.ledger_path(self.root)))
        r = add(self.root, sample_rule(why=""))  # no reason given: recorded as such, never invented
        self.assertEqual(r["why"], ledger.NOT_STATED)

    def test_paths_from_string_and_expiry_validation(self):
        r = add(self.root, sample_rule(scope={"paths": "src/api/**, src/db/**"}))
        self.assertEqual(r["scope"]["paths"], ["src/api/**", "src/db/**"])
        with self.assertRaises(ledger.LedgerError):
            ledger.add_rule(self.root, sample_rule(statement="Other.", expires={"type": "someday"}))

    def test_secrets_never_reach_disk(self):
        self.write(".env", "STRIPE_SECRET={}\n".format(CANARY_ENV_VALUE))
        add(self.root, sample_rule(
            statement="Call the API with key {} only from the server.".format(CANARY_ANTHROPIC),
            source={"who": "user", "quote": "the env value is {}".format(CANARY_ENV_VALUE)}))
        render.render(self.root)
        text = self.all_text()
        self.assertNotIn(CANARY_ANTHROPIC, text)
        self.assertNotIn(CANARY_ENV_VALUE, text)
        self.assertIn("[REDACTED:", text)


class RenderTests(ProjectCase):
    def test_claude_block_created_and_user_content_kept(self):
        self.write("CLAUDE.md", "# My project\n\nHand-written notes.\n")
        add(self.root, sample_rule())
        changed = render.render(self.root)
        self.assertIn("CLAUDE.md", changed)
        text = self.read("CLAUDE.md")
        self.assertTrue(text.startswith("# My project\n\nHand-written notes.\n"))
        self.assertEqual(text.count(render.BEGIN), 1)
        self.assertIn("Use pnpm, never npm. Why: The lockfile", text)
        self.assertIn("Source: Dana (tech lead), ", text)
        self.assertIn("Dana (tech lead)", text)
        # idempotent: a second render changes nothing
        self.assertEqual(render.render(self.root), [])

    def test_block_replaced_not_appended(self):
        add(self.root, sample_rule())
        render.render(self.root)
        add(self.root, sample_rule(statement="Tabs, not spaces."))
        render.render(self.root)
        text = self.read("CLAUDE.md")
        self.assertEqual(text.count(render.BEGIN), 1)
        self.assertEqual(text.count(render.END), 1)
        self.assertIn("Tabs, not spaces.", text)

    def test_block_line_cap(self):
        for i in range(60):
            add(self.root, sample_rule(statement="Prefer {} over {}.".format(hashlib.sha1(str(i).encode()).hexdigest()[:10], hashlib.md5(str(i).encode()).hexdigest()[:10])))
        render.render(self.root)
        text = self.read("CLAUDE.md")
        block = text[text.index(render.BEGIN): text.index(render.END) + len(render.END)]
        self.assertLessEqual(len(block.splitlines()), render.BLOCK_MAX_LINES)
        self.assertIn("more active rules in .claude/nsit/ledger.md", block)

    def test_scoped_rules_go_to_rules_dir_only(self):
        add(self.root, sample_rule(statement="Use the query builder, no raw SQL.",
                                               scope={"paths": ["src/db/**"]}))
        render.render(self.root)
        self.assertFalse(os.path.exists(os.path.join(self.root, "CLAUDE.md")))
        path = os.path.join(self.root, ".claude", "rules", "nsit-src-db.md")
        text = self.read(path)
        self.assertTrue(text.startswith('---\npaths: ["src/db/**"]\n---\n'))
        self.assertIn("no raw SQL", text)

    def test_stale_scoped_file_removed(self):
        r = add(self.root, sample_rule(scope={"paths": ["web/**"]}))
        render.render(self.root)
        data = ledger.load(self.root)
        data["rules"][0]["status"] = "expired"
        ledger.save(self.root, data)
        changed = render.render(self.root)
        self.assertIn(os.path.join(".claude", "rules", "nsit-web.md"), changed)
        self.assertIn("## Expired (1)", self.read(".claude/nsit/ledger.md"))
        self.assertEqual(r["id"], "r0001")

    def test_ledger_md_has_full_source(self):
        add(self.root, sample_rule())
        render.render(self.root)
        md = self.read(".claude/nsit/ledger.md")
        for part in ("### r0001 Use pnpm", "- Why:", "- Source: Dana (tech lead) on", '- Quote: "we use pnpm',
                     "- Scope: whole project"):
            self.assertIn(part, md)


if __name__ == "__main__":
    import unittest
    unittest.main()
