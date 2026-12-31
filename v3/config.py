"""Backward-compatible configuration shim.

New code uses :func:`timerbot.config.load_settings`. This module keeps the
legacy ``Config.TOKEN`` / ``Config.BOT_CHAT_ID`` / ... attributes importable
without creating a synchronous ``Updater`` at import time (the old side
effect).
"""
from __future__ import annotations

import os
import sys

_V3_DIR = os.path.dirname(os.path.abspath(__file__))
_SRC_DIR = os.path.join(_V3_DIR, "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from timerbot.config import Settings, load_settings  # noqa: E402

_settings: Settings | None
try:
    _settings = load_settings(require_token=False)
except Exception:  # pragma: no cover - malformed environment
    _settings = None


class Config:
    """Legacy attribute-style access to environment settings."""

    TOKEN = _settings.token if _settings else os.environ.get("TOKEN")
    BOT_ID = _settings.bot_id if _settings else os.environ.get("BOT_ID")
    APINEWS = _settings.api_news if _settings else os.environ.get("APINEWS")
    ICETEA = _settings.icetea_key if _settings else os.environ.get("ICETEA")
    BOT_CHAT_ID = _settings.bot_chat_id if _settings else os.environ.get("BOT_CHAT_ID")


__all__ = ["Config", "Settings", "load_settings"]
