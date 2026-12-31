"""Bot API 10.1 ``sendRichMessage`` helper.

One place that knows how to POST a rich message with the configured Bot API
endpoint and token (from settings; never hardcoded). Returns ``(ok, detail)`` so
callers can fall back to a plain reply instead of raising.
"""
from __future__ import annotations

import logging

import httpx

from timerbot.botapi import bot_api_base
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)


async def send_rich(
    context,
    chat_id: int,
    *,
    markdown: str | None = None,
    html: str | None = None,
) -> tuple[bool, str]:
    """Send a ``sendRichMessage`` (``rich_message`` needs exactly one of markdown/html).

    Returns ``(True, "")`` on success, ``(False, description)`` otherwise.
    """
    if (markdown is None) == (html is None):
        raise ValueError("send_rich needs exactly one of markdown or html")
    settings = get_runtime(context).settings
    url = f"{bot_api_base(settings.bot_api_url)}{settings.token}/sendRichMessage"
    rich = {"markdown": markdown} if markdown is not None else {"html": html}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(url, json={"chat_id": chat_id, "rich_message": rich})
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("sendRichMessage failed: %s", exc)
        return False, str(exc)
    if not data.get("ok"):
        description = str(data.get("description") or "rejected")
        logger.warning("sendRichMessage rejected: %s", description)
        return False, description
    return True, ""
