"""Optional custom Telegram Bot API endpoint (Local Bot API Server).

``BOT_API_URL`` in the environment can point the bot at a self-hosted Bot API
server (e.g. ``http://127.0.0.1:8082/``). When it is unset, ``none``, or the
server does not answer ``getMe`` at startup, the official endpoint
``https://api.telegram.org/bot`` is used instead.
"""
from __future__ import annotations

import logging

import httpx

from timerbot.config import Settings

logger = logging.getLogger(__name__)

OFFICIAL_BOT_API = "https://api.telegram.org/bot"


def bot_api_base(value: str | None) -> str:
    """Normalise ``BOT_API_URL`` to a PTB ``base_url`` ending in ``/bot``.

    ``None``, empty, ``none``, ``official`` and ``default`` mean the official
    endpoint. Any other value gets a ``/bot`` suffix (and no trailing slash).
    """
    cleaned = (value or "").strip()
    if not cleaned or cleaned.lower() in {"none", "official", "default"}:
        return OFFICIAL_BOT_API
    base = cleaned.rstrip("/")
    if not base.endswith("/bot"):
        base += "/bot"
    return base


def probe_bot_api(base_url: str, token: str, timeout: float = 2.0) -> bool:
    """Return ``True`` when ``{base_url}{token}/getMe`` answers ``ok``."""
    try:
        response = httpx.get(f"{base_url}{token}/getMe", timeout=timeout)
        return response.status_code == 200 and bool(response.json().get("ok"))
    except (httpx.HTTPError, OSError, ValueError):
        return False


def pick_bot_api(settings: Settings) -> str:
    """Choose the Bot API base: custom (if reachable) else official."""
    base = bot_api_base(settings.bot_api_url)
    if base == OFFICIAL_BOT_API:
        return base
    if probe_bot_api(base, settings.token):
        logger.info("Using custom Bot API endpoint %s", base)
        return base
    logger.warning(
        "Custom Bot API endpoint %s is unreachable; falling back to %s",
        base, OFFICIAL_BOT_API,
    )
    return OFFICIAL_BOT_API
