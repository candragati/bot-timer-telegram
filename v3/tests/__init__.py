"""Test package: puts ``v3/src`` on ``sys.path`` so ``timerbot`` imports work."""
from __future__ import annotations

import pathlib
import sys

_SRC = str(pathlib.Path(__file__).resolve().parent.parent / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
