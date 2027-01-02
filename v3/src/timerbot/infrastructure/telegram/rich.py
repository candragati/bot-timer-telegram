"""Bot API 10.1 ``sendRichMessage`` helpers.

One place that knows how to POST rich messages with the configured Bot API
endpoint and token (from settings; never hardcoded). Functions return
``(ok, detail)`` (and the message id where relevant) so callers can fall back to
a plain reply instead of raising.
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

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


def _with_media_refs(content: str, media: list[dict], mode: str = "markdown") -> str:
    """Prefix media references for each media item (required for attachments).

    Rich messages only attach media that the markdown/html references via
    ``tg://<type>?id=<id>``; without the reference the media array is silently
    ignored and only the text is sent.
    """
    refs = []
    for entry in media:
        media_id = entry.get("id")
        kind = (entry.get("media") or {}).get("type") or "photo"
        if mode == "html":
            if kind == "video":
                refs.append(f'<video src="tg://video?id={media_id}"></video>')
            elif kind == "audio":
                refs.append(f'<audio src="tg://audio?id={media_id}"></audio>')
            else:
                refs.append(f'<img src="tg://{kind}?id={media_id}"/>')
        else:
            refs.append(f"![media](tg://{kind}?id={media_id})")
    if not refs:
        return content
    if len(refs) > 1:
        prefix = (
            "<tg-slideshow>" + "".join(refs) + "</tg-slideshow>"
            if mode == "html"
            else "<tg-slideshow>\n\n" + "\n\n".join(refs) + "\n\n</tg-slideshow>"
        )
    else:
        prefix = refs[0]
    return f"{prefix}\n{content}" if content else prefix


async def send_rich_media(
    context,
    chat_id: int,
    *,
    markdown: str | None = None,
    html: str | None = None,
    items: list[dict],
    reply_to_message_id: int | None = None,
    reply_markup: dict | None = None,
    timeout: float = 180.0,
) -> tuple[bool, str]:
    """``sendRichMessage`` with media (photo/video) and a rich markdown caption.

    ``items`` entries: ``{"kind": "photo"|"video", "url": ...}`` (Telegram fetches
    the URL) or ``{"kind": ..., "path": Path, "filename": ...}`` (multipart upload
    as ``attach://mN``). Returns ``(ok, detail)``.
    """
    if (markdown is None) == (html is None):
        raise ValueError("send_rich_media needs exactly one of markdown or html")
    mode = "html" if html is not None else "markdown"
    content = html if html is not None else markdown
    settings = get_runtime(context).settings
    url = f"{bot_api_base(settings.bot_api_url)}{settings.token}/sendRichMessage"
    media: list[dict] = []
    files: dict = {}
    handles: list = []
    try:
        for index, item in enumerate(items):
            media_id = f"m{index}"
            kind = str(item.get("kind") or "photo")
            path = item.get("path")
            media_obj: dict = {"type": kind}
            for key in ("duration", "width", "height"):
                value = item.get(key)
                if value:
                    try:
                        media_obj[key] = int(value)
                    except (TypeError, ValueError):
                        pass
            thumb_path = item.get("thumb_path")
            if thumb_path:
                thumb_key = f"t{index}"
                thumb_handle = await asyncio.to_thread(Path(thumb_path).open, "rb")
                handles.append(thumb_handle)
                files[thumb_key] = (Path(thumb_path).name, thumb_handle, "image/jpeg")
                media_obj["thumbnail"] = f"attach://{thumb_key}"
            elif item.get("thumb_url"):
                media_obj["thumbnail"] = item["thumb_url"]
            if path:
                media_obj["media"] = f"attach://{media_id}"
                handle = await asyncio.to_thread(Path(path).open, "rb")
                handles.append(handle)
                filename = item.get("filename") or Path(path).name
                mime = "video/mp4" if kind == "video" else "image/jpeg"
                files[media_id] = (filename, handle, mime)
            else:
                media_obj["media"] = item["url"]
            media.append({"id": media_id, "media": media_obj})
        rich = {mode: _with_media_refs(content or "", media, mode), "media": media}
        payload: dict = {"chat_id": chat_id, "rich_message": rich}
        if reply_to_message_id is not None:
            payload["reply_to_message_id"] = reply_to_message_id
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        async with httpx.AsyncClient(timeout=timeout) as client:
            if files:
                data = {
                    "chat_id": str(chat_id),
                    "rich_message": json.dumps(rich),
                }
                if reply_to_message_id is not None:
                    data["reply_to_message_id"] = str(reply_to_message_id)
                if reply_markup is not None:
                    data["reply_markup"] = json.dumps(reply_markup)
                response = await client.post(url, data=data, files=files)
            else:
                response = await client.post(url, json=payload)
        result = response.json()
    except Exception as exc:  # network / decode errors -> caller falls back
        logger.warning("sendRichMessage media failed: %s", exc)
        return False, str(exc)
    finally:
        for handle in handles:
            await asyncio.to_thread(handle.close)
    if not result.get("ok"):
        description = str(result.get("description") or "rejected")
        logger.warning("sendRichMessage media rejected: %s", description)
        return False, description
    return True, ""
