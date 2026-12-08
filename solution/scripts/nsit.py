#!/usr/bin/env python3
"""Entry point for never-say-it-twice (hooks and CLI). Python >= 3.9, standard library only."""
import sys

sys.dont_write_bytecode = True  # first, before any nsitlib import: the plugin writes no __pycache__ anywhere

import os  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nsitlib.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
