"""Entry point for the timer bot (thin wrapper around ``bot.main``).

Run from anywhere with::

    python3 v3/timerbot31.py
    python3 -m v3.timerbot31
"""
from __future__ import annotations

import os
import sys

_V3_DIR = os.path.dirname(os.path.abspath(__file__))
if _V3_DIR not in sys.path:
    sys.path.insert(0, _V3_DIR)

from bot.main import main  # noqa: E402

if __name__ == "__main__":
    main()
