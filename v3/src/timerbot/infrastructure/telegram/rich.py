"""Bot API 10.1 ``sendRichMessage`` helpers.

One place that knows how to POST rich messages with the configured Bot API
endpoint and token (from settings; never hardcoded). Functions return
``(ok, detail)`` (and the message id where relevant) so callers can fall back to
a plain reply instead of raising.
"""
from __future__ import annotations

import logging

import httpx

from timerbot.botapi import bot_api_base
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)

#: Bot API rich message ceiling (characters, UTF-8 code points).
RICH_TEXT_LIMIT = 32768


async def _post(context, method: str, payload: dict) -> tuple[bool, str, dict | None]:
    settings = get_runtime(context).settings
    url = f"{bot_api_base(settings.bot_api_url)}{settings.token}/{method}"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(url, json=payload)
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("%s failed: %s", method, exc)
        return False, str(exc), None
    if not data.get("ok"):
        description = str(data.get("description") or "rejected")
        logger.warning("%s rejected: %s", method, description)
        return False, description, None
    result = data.get("result")
    return True, "", result if isinstance(result, dict) else None


async def send_rich_message(
    context,
    chat_id: int,
    *,
    markdown: str | None = None,
    html: str | None = None,
) -> tuple[bool, str, int | None]:
    """Send a rich message and return ``(ok, detail, message_id)``."""
    if (markdown is None) == (html is None):
        raise ValueError("send_rich_message needs exactly one of markdown or html")
    rich = {"markdown": markdown} if markdown is not None else {"html": html}
    ok, detail, result = await _post(
        context, "sendRichMessage", {"chat_id": chat_id, "rich_message": rich}
    )
    message_id = result.get("message_id") if result else None
    return ok, detail, message_id if isinstance(message_id, int) else None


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
    ok, detail, _message_id = await send_rich_message(
        context, chat_id, markdown=markdown, html=html
    )
    return ok, detail


async def edit_rich(
    context,
    chat_id: int,
    message_id: int,
    *,
    markdown: str | None = None,
    html: str | None = None,
) -> tuple[bool, str]:
    """Edit a message in place with a rich body (``editMessageText.rich_message``).

    ``editMessageText`` takes ``rich_message`` instead of ``text``; text and
    rich_message are mutually exclusive, so a plain fallback is a separate call
    made by the caller.
    """
    if (markdown is None) == (html is None):
        raise ValueError("edit_rich needs exactly one of markdown or html")
    rich = {"markdown": markdown} if markdown is not None else {"html": html}
    ok, detail, _result = await _post(
        context,
        "editMessageText",
        {"chat_id": chat_id, "message_id": message_id, "rich_message": rich},
    )
    return ok, detail
