#!/usr/bin/env python3
"""Entry point for never-say-it-twice (hooks and CLI). Python >= 3.9, standard library only."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nsitlib.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
