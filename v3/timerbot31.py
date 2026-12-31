"""Entry point for the timer bot (thin wrapper around ``timerbot.app.main``).

Run from anywhere with::

    python3 v3/timerbot31.py
    python3 -m timerbot            # after ``pip install -e v3`` (adds src/ to the path)
"""
from __future__ import annotations

import os
import sys

_V3_DIR = os.path.dirname(os.path.abspath(__file__))
_SRC_DIR = os.path.join(_V3_DIR, "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from timerbot.app import main  # noqa: E402

if __name__ == "__main__":
    main()
