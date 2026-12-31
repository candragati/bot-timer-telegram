"""``/berita`` — Google News RSS headlines through the news service."""
from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)

BAD_LANGUAGE_TEXT = "gunakan hanya 'id' dan 'en' saja."
EMPTY_TEXT = "tidak ada berita"
FAILURE_TEXT = "gagal mengambil berita"


async def berita(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/berita [id|en] [keywords...]`` — top headlines or a search."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None:
        return
    args = list(context.args or [])
    try:
        status, text = await runtime.services.news.headlines(args)
    except Exception:
        logger.exception("berita fetch failed")
        await message.reply_text(FAILURE_TEXT)
        return
    if status == "bad_language":
        await message.reply_text(BAD_LANGUAGE_TEXT)
    elif status == "empty":
        await message.reply_text(EMPTY_TEXT)
    else:
        await message.reply_text(text, parse_mode="HTML", disable_web_page_preview=True)
