"""Spam filter: ``/spam`` (manual check) and automatic ``cekspam`` on group 7."""
from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from ..runtime import get_runtime
from ..utils.escaping import custom_emoji_count
from ..utils.spam import is_spam_text

logger = logging.getLogger(__name__)

BAN_STICKER = "CAACAgUAAxkBAAIVY18FFska2MmU5E4nPNco6m0RTRQhAALaAAM_5Bom20PZpUJeLM8aBA"


async def _ban_author(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message, target_user) -> bool:
    """Ban ``target_user`` and report it; returns ``True`` on success."""
    sender = target_user.first_name or target_user.username or str(target_user.id)
    try:
        await context.bot.ban_chat_member(chat_id, target_user.id)
        await context.bot.send_message(
            chat_id,
            "banned [%s](tg://user?id=%s)" % (sender, target_user.id),
            parse_mode="Markdown",
        )
        await message.reply_text("member sudah dikubur...", parse_mode="Markdown")
        return True
    except Exception:
        try:
            await context.bot.send_sticker(chat_id, BAN_STICKER, reply_to_message_id=message.message_id)
            await context.bot.send_message(
                chat_id,
                "ane gagal banned orang ini [%s](tg://user?id=%s)" % (sender, target_user.id),
                parse_mode="Markdown",
                reply_to_message_id=message.message_id,
            )
        except Exception:
            logger.exception("spam ban failure report failed")
        return False


async def spam(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/spam`` as a reply — check the replied message and ban its author if spam."""
    message = update.effective_message
    if message is None:
        return
    reply = message.reply_to_message
    if reply is None or reply.from_user is None:
        await message.reply_text("reply pesan yang mau dicek")
        return
    teks = reply.text or reply.caption or ""
    ce_count = custom_emoji_count(reply.entities)
    if is_spam_text(teks) or ce_count > 5:
        banned = await _ban_author(context, message.chat.id, message, reply.from_user)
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
        if await runtime.repos.settings.get_flag(chat.id, "spam") != "ON":
            return
        teks = message.text or ""
        ce_count = custom_emoji_count(message.entities)
        if not (is_spam_text(teks) or ce_count > 5):
            return
        if await _ban_author(context, chat.id, message, user):
            try:
                await context.bot.delete_message(chat.id, message.message_id)
            except Exception:
                logger.debug("could not delete spam message")
    except Exception:
        logger.exception("cekspam failed")
