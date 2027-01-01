"""Standalone safety-checker entry: the checker lives in ``timerbot.domain.safety``.

``/restart_pull`` validates pulled files with this function; keeping the old
module path importable avoids breaking external scripts that import it.
"""
from __future__ import annotations

import os
import sys

_SRC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from timerbot.domain.safety import (  # noqa: E402
    check_code_safety,
    find_undefined_names,
    get_context_lines,
    has_star_import,
)

__all__ = [
    "check_code_safety",
    "find_undefined_names",
    "get_context_lines",
    "has_star_import",
]
