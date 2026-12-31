"""Per-chat profile commands: ``/setbio``, ``/bio``, ``/setme``, ``/me``."""
from __future__ import annotations

import logging
import traceback

from telegram import Update
from telegram.ext import ContextTypes
from telegram.helpers import escape_markdown

from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)


async def set_bio(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/setbio <teks>`` as a reply — store someone else's bio."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None or message.from_user is None:
        return
    try:
        reply = message.reply_to_message
        if reply is None or reply.from_user is None:
            await message.reply_text("reply lalu ketik /setbio <teks>")
            return
        target = reply.from_user
        target_name = target.username or target.first_name or str(target.id)
        if str(target.id) == str(message.from_user.id):
            await message.reply_text("Gak bisa update bio punya sendiri")
            return
        parts = (message.text or "").split(None, 1)
        if len(parts) != 2:
            return
        try:
            await runtime.services.profiles.set_bio(
                message.chat.id, message.chat.type, target.id, target_name, parts[1]
            )
            await message.reply_text("Memperbarui bio nya @%s" % target_name)
        except Exception:
            await message.reply_text("Gak bisa simpan bio")
    except Exception:
        await message.reply_text("Gak bisa simpan bio")


async def bio(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/bio`` as a reply — show the member's bio and reputation."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None:
        return
    try:
        reply = message.reply_to_message
        if reply is None or reply.from_user is None:
            raise LookupError("no reply target")
        user_id = reply.from_user.id
        user_name = reply.from_user.username or reply.from_user.first_name or str(user_id)
        try:
            chat_info = await context.bot.get_chat(user_id)
            user_name = chat_info.username or user_name
        except Exception:
            pass
        rep_text = await runtime.services.reputation.render(message.chat.id, user_id)
        bio_text = await runtime.services.profiles.bio(message.chat.id, user_id)
        if bio_text is None:
            await message.reply_text("Gak ada member yang sudi menulis tentang @%s." % user_name)
        else:
            await message.reply_text(
                "*{}*:\n{}\n\n{}".format(user_name, escape_markdown(str(bio_text)), rep_text),
                parse_mode="Markdown",
            )
    except Exception:
        await message.reply_text("reply lalu ketik /bio\n%s" % traceback.format_exc())


async def me(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/me`` — show the caller's own stored info."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None or message.from_user is None:
        return
    chat_id = message.chat.id
    user_id = message.from_user.id
    rep_text = await runtime.services.reputation.render(chat_id, user_id)
    record = await runtime.services.profiles.me(chat_id, user_id)
    if record is None:
        await message.reply_text("Kamu belum set info.")
    else:
        user_name, teks = record
        await message.reply_text(
            "*{}*:\n{}\n\n{}".format(user_name, escape_markdown(str(teks)), rep_text),
            parse_mode="Markdown",
        )


async def set_me(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/setme <teks>`` — store the caller's own info."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None or message.from_user is None:
        return
    parts = (message.text or "").split(None, 1)
    if len(parts) != 2:
        await message.reply_text("ketik /setme <info anda>")
        return
    try:
        user = message.from_user
        user_name = user.username or user.first_name
        await runtime.services.profiles.set_me(
            message.chat.id, message.chat.type, user.id, user_name, parts[1]
        )
        await message.reply_text("info anda di perbaharui")
    except Exception as exc:
        await message.reply_text("Gak bisa set info\n%s" % exc)
