#!/usr/bin/env python3
"""Entry script located inside a firmware partition's ``code/`` directory.

The daemon launches this script with the Python interpreter. It adds the
firmware ``code/`` directory to sys.path so the ``mindsports`` package in the
same partition is importable, then runs the real boot module.
"""

from __future__ import annotations

import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from mindsports.boot import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
