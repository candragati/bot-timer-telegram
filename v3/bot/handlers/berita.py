"""``/berita`` — Google News RSS headlines (replaces sync feedparser fetch)."""
from __future__ import annotations

import asyncio
import html
import logging

import feedparser
import httpx
from telegram import Update
from telegram.ext import ContextTypes

logger = logging.getLogger(__name__)

NEWS_URL = "https://news.google.com/rss"


def build_feed_url(args: list[str]) -> str | None:
    """Build the Google News RSS URL for the legacy argument forms.

    Returns ``None`` when the language argument is invalid.
    """
    if not args:
        return NEWS_URL
    if len(args) == 1:
        language = args[0].lower()
        if language == "id":
            return NEWS_URL + "?hl=id&gl=ID&ceid=ID:id"
        if language == "en":
            return NEWS_URL + "?hl=en-ID&gl=ID&ceid=ID:en"
        return None
    language = args[0].lower()
    if language == "id":
        suffix = "&hl=id&gl=ID&ceid=ID:id"
    elif language == "en":
        suffix = "&hl=en-ID&gl=ID&ceid=ID:en"
    else:
        return None
    search = "/search?q=" + "+".join(args[1:])
    return f"{NEWS_URL}{search}{suffix}"


def format_headlines(entries: list, limit: int = 10) -> str:
    """Render RSS entries as Telegram HTML links."""
    lines: list[str] = []
    for index, entry in enumerate(entries[:limit]):
        title = html.escape(str(getattr(entry, "title", "")))
        link = html.escape(str(getattr(entry, "link", "")), quote=True)
        lines.append(f'{index + 1}. <a href="{link}">{title}</a>\n')
    return "".join(lines)


async def berita(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/berita [id|en] [keywords...]`` — top headlines or a search."""
    message = update.effective_message
    if message is None:
        return
    args = list(context.args or [])
    url = build_feed_url(args)
    if url is None:
        await message.reply_text("gunakan hanya 'id' dan 'en' saja.")
        return
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            response = await client.get(url)
            response.raise_for_status()
        feed = await asyncio.to_thread(feedparser.parse, response.content)
        tampil = format_headlines(list(feed.entries))
        if not tampil:
            await message.reply_text("tidak ada berita")
            return
        await message.reply_text(tampil, parse_mode="HTML", disable_web_page_preview=True)
    except Exception:
        logger.exception("berita fetch failed")
        await message.reply_text("gagal mengambil berita")
