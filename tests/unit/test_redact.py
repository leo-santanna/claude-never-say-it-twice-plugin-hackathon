from __future__ import annotations

import unittest

from helpers import CANARY_ANTHROPIC, CANARY_ENV_VALUE, CANARY_GITHUB, ProjectCase
from nsitlib import redact


class PatternTests(unittest.TestCase):
    def test_known_shapes_are_masked(self):
        samples = [
            CANARY_ANTHROPIC,
            CANARY_GITHUB,
            "AKIA" + "ABCDEFGHIJKLMNOP",
            "xox" + "b-1234567890-abcdefghij",
            "sk" + "_live_" + "a1B2c3D4e5F6g7H8i9J0",
            "eyJ" + "hbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N",
            "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----",
        ]
        for s in samples:
            out = redact.redact("value: " + s + " end")
            self.assertNotIn(s, out, s[:12])
            self.assertIn("[REDACTED:", out)

    def test_url_credentials_and_bearer(self):
        out = redact.redact("postgres://admin:" + "hunter2pass@db.local/app and Bearer " + "abcDEF123456ghiJKL789")
        self.assertNotIn("hunter2pass", out)
        self.assertNotIn("abcDEF123456ghiJKL789", out)
        self.assertIn("db.local/app", out)

    def test_assignment_value_masked_key_kept(self):
        out = redact.redact("export API_KEY=" + "plainvalue123 and password: " + "correcthorse")
        self.assertIn("API_KEY=", out)
        self.assertNotIn("plainvalue123", out)
        self.assertNotIn("correcthorse", out)

    def test_plain_text_untouched(self):
        text = "Use pnpm, never npm. Run tests with `pnpm test --filter api`. Max 400 tokens per prompt."
        self.assertEqual(redact.redact(text), text)

    def test_redact_obj_recurses(self):
        obj = {"a": [CANARY_ANTHROPIC, {"b": CANARY_GITHUB}], "n": 3}
        out = redact.redact_obj(obj)
        self.assertNotIn(CANARY_ANTHROPIC, str(out))
        self.assertNotIn(CANARY_GITHUB, str(out))
        self.assertEqual(out["n"], 3)


class EnvValueTests(ProjectCase):
    def test_env_value_without_shape_is_caught(self):
        self.write(".env", "PORT=3000\nDEBUG=true\nINTERNAL_TOKEN=\"{}\"\n".format(CANARY_ENV_VALUE))
        out = redact.redact("the token is {} ok".format(CANARY_ENV_VALUE), self.root)
        self.assertNotIn(CANARY_ENV_VALUE, out)
        self.assertIn("[REDACTED:env-value]", out)

    def test_benign_env_values_not_masked(self):
        self.write(".env", "PORT=3000\nNODE_ENV=development\nDEBUG=true\n")
        text = "runs on port 3000 in development"
        self.assertEqual(redact.redact(text, self.root), text)

    def test_example_env_ignored_and_local_env_read(self):
        self.write(".env.example", "API_TOKEN=changeme-example-value\n")
        self.write(".env.local", "SESSION_SALT={}\n".format(CANARY_ENV_VALUE))
        self.assertIn("changeme-example-value", redact.redact("changeme-example-value", self.root))
        self.assertNotIn(CANARY_ENV_VALUE, redact.redact(CANARY_ENV_VALUE, self.root))

    def test_parse_env_text(self):
        pairs = redact.parse_env_text("# c\nexport A='x y'\nB=2 # note\n\nC\n")
        self.assertEqual(pairs, [("A", "x y"), ("B", "2")])


if __name__ == "__main__":
    unittest.main()
