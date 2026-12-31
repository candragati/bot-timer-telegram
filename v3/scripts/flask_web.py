"""Backward-compatible alias for the async Quart viewer.

The viewer implementation now lives in :mod:`web_viewer` (Quart / ASGI);
this module keeps the old ``scripts/flask_web.py`` path importable.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from web_viewer import create_app, main, serve  # noqa: E402

__all__ = ["create_app", "main", "serve"]

if __name__ == "__main__":
    main()
