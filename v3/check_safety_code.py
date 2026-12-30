"""Compatibility shim: the safety checker now lives in ``bot.utils.safety``.

``/restart_pull`` validates pulled files with this function; keeping the old
module path importable avoids breaking external scripts that import it.
"""
from __future__ import annotations

import os
import sys

_V3_DIR = os.path.dirname(os.path.abspath(__file__))
if _V3_DIR not in sys.path:
    sys.path.insert(0, _V3_DIR)

from bot.utils.safety import (  # noqa: E402
    UndefinedNameVisitor,
    check_code_safety,
    get_context_lines,
)

__all__ = ["UndefinedNameVisitor", "check_code_safety", "get_context_lines"]
