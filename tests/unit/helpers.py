"""Shared test helpers. Canary secrets are assembled at runtime so no secret-shaped literal is
ever committed (./check scans the repo for those)."""
from __future__ import annotations

import os
import shutil
import sys

sys.dont_write_bytecode = True  # importing nsitlib in tests leaves no __pycache__ under solution/
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(REPO, "solution", "scripts")
NSIT = os.path.join(SCRIPTS, "nsit.py")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

CANARY_ANTHROPIC = "sk-" + "ant-" + "api03-" + "Q7f" * 10 + "canary"
CANARY_GITHUB = "gh" + "p_" + "Zx9" * 12
CANARY_ENV_VALUE = "nsit" + "Canary" + "7f3a9b2c4d1e"  # no known shape: only .env scanning catches it


class ProjectCase(unittest.TestCase):
    """A fresh temp project folder per test, with NSIT_PROJECT_DIR pointing at it."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="nsit-test-")
        os.makedirs(os.path.join(self.root, ".git"))
        self._env = {k: os.environ.get(k) for k in ("NSIT_PROJECT_DIR", "CLAUDE_PROJECT_DIR", "NSIT_CHILD",
                                                    "NSIT_METRICS", "CLAUDE_CODE_SESSION_ID")}
        os.environ["NSIT_PROJECT_DIR"] = self.root
        for k in ("CLAUDE_PROJECT_DIR", "NSIT_CHILD", "NSIT_METRICS", "CLAUDE_CODE_SESSION_ID"):
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, rel: str, text: str) -> str:
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def read(self, rel: str) -> str:
        with open(os.path.join(self.root, rel), encoding="utf-8") as fh:
            return fh.read()

    def all_text(self) -> str:
        """Every file the plugin may have written (everything except .env files and .git)."""
        chunks = []
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d != ".git"]
            for name in files:
                if name.startswith(".env"):
                    continue
                with open(os.path.join(base, name), encoding="utf-8", errors="replace") as fh:
                    chunks.append(fh.read())
        return "\n".join(chunks)


def sample_rule(**over):
    rule = {
        "statement": "Use pnpm, never npm.",
        "why": "The lockfile is pnpm-lock.yaml; npm rewrites it and breaks CI.",
        "source": {"who": "Dana (tech lead)", "quote": "we use pnpm here, npm breaks the lockfile"},
    }
    rule.update(over)
    return rule
