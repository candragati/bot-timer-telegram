"""Spam filter: ``/spam`` (manual check) and automatic ``cekspam`` on group 7."""
from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from timerbot.application.moderation import looks_like_spam
from timerbot.domain.escaping import custom_emoji_count
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)


def _display_name(user) -> str:
    return user.first_name or user.username or str(user.id)


async def spam(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/spam`` as a reply — check the replied message and ban its author if spam."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None:
        return
    reply = message.reply_to_message
    if reply is None or reply.from_user is None:
        await message.reply_text("reply pesan yang mau dicek")
        return
    teks = reply.text or reply.caption or ""
    if looks_like_spam(teks, custom_emoji_count(reply.entities)):
        banned = await runtime.services.moderation.ban_author(
            chat_id=message.chat.id,
            user_id=reply.from_user.id,
            user_name=_display_name(reply.from_user),
            reply_to_message_id=message.message_id,
        )
        if banned:
            try:
                await context.bot.delete_message(message.chat.id, reply.message_id)
            except Exception:
                logger.debug("could not delete spam message")
    else:
        await message.reply_text("Bukan spam kayaknya. Skip...", parse_mode="Markdown")


async def cekspam(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Group 7 text handler — ban authors of spam when ``setting spam ON``."""
    runtime = get_runtime(context)
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if message is None or user is None or chat is None:
        return
    try:
        if not await runtime.services.moderation.spam_enabled(chat.id):
            return
        teks = message.text or ""
        if not looks_like_spam(teks, custom_emoji_count(message.entities)):
            return
        banned = await runtime.services.moderation.ban_author(
            chat_id=chat.id,
            user_id=user.id,
            user_name=_display_name(user),
            reply_to_message_id=message.message_id,
        )
        if banned:
            try:
                await context.bot.delete_message(chat.id, message.message_id)
            except Exception:
                logger.debug("could not delete spam message")
    except Exception:
        logger.exception("cekspam failed")
