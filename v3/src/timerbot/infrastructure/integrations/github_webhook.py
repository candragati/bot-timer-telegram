"""HTTP side of the GitHub push webhook (Quart route + Telegram notifier).

The pure verification/formatting lives in
:mod:`timerbot.domain.github_webhook`; this module only translates a request
into a notification. Quart is imported lazily so the bot core keeps working
when the optional viewer/web dependencies are not installed.
"""
from __future__ import annotations

import json
import logging
from typing import Awaitable, Callable, Mapping

import httpx

from timerbot.botapi import bot_api_base
from timerbot.domain.github_webhook import (
    format_push_message,
    is_github_user_agent,
    missing_headers,
    verify_signature,
)

logger = logging.getLogger(__name__)

Notifier = Callable[[str], Awaitable[None]]


def _header(headers: Mapping[str, str], name: str) -> str | None:
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return None


async def handle_webhook(
    headers: Mapping[str, str], body: bytes, secret: str | None, notify: Notifier
) -> tuple[int, str]:
    """Process one GitHub webhook request.

    Returns ``(status_code, response_text)`` and only calls ``notify`` for a
    verified ``push`` event, mirroring the Streamer-tele behaviour: ping and
    other events are acknowledged but never notified.
    """
    missing = missing_headers(headers)
    if missing:
        return 400, f"missing headers: {', '.join(missing)}"
    if not is_github_user_agent(_header(headers, "User-Agent")):
        return 400, "invalid user agent"
    if not secret:
        return 400, "GITHUB_WEBHOOK_SECRET is not configured"
    if not verify_signature(secret, body, _header(headers, "X-Hub-Signature-256")):
        return 400, "invalid signature"

    event = _header(headers, "X-GitHub-Event") or ""
    if event == "ping":
        return 200, "pong"
    if event != "push":
        return 200, f"ignored event: {event}"

    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return 400, "invalid JSON payload"
    if not isinstance(payload, dict):
        return 400, "invalid JSON payload"

    try:
        await notify(format_push_message(payload))
    except Exception:
        logger.exception("failed to send GitHub push notification")
        return 500, "notification failed"
    return 200, "success"


def telegram_notifier(token: str, chat_id: int, base_url: str | None = None) -> Notifier:
    """Notifier that posts to the Telegram Bot API (same bot as the timer bot).

    ``base_url`` follows ``BOT_API_URL`` (custom Bot API); empty means official.
    """

    async def notify(text: str) -> None:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                f"{bot_api_base(base_url)}{token}/sendMessage",
                json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
            )
            response.raise_for_status()

    return notify


def register_webhook_route(app, secret: str | None, notify: Notifier) -> None:
    """Add ``POST /api/git_webhook`` to an existing Quart app."""
    from quart import request

    @app.post("/api/git_webhook")
    async def git_webhook():  # pragma: no cover - logic covered via handle_webhook
        status, text = await handle_webhook(
            dict(request.headers), await request.get_data(), secret, notify
        )
        return text, status


def create_webhook_app(secret: str | None, notify: Notifier):
    """Build a minimal Quart app exposing ``POST /api/git_webhook``."""
    from quart import Quart

    app = Quart(__name__)
    register_webhook_route(app, secret, notify)
    return app
