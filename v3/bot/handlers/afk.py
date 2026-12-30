"""AFK status: ``/afk``, auto "welcome back" sticker, and mention/reply notices."""
from __future__ import annotations

import logging
import random

from telegram import MessageEntity, Update
from telegram.ext import ContextTypes
from telegram.helpers import escape_markdown

from ..runtime import get_runtime

logger = logging.getLogger(__name__)

STICKERS = [
    "CAADBQADSQ4AAs_rwQcgxkK2JzKWwhYE",
    "CAACAgUAAx0CT7wjlQACGqBeQu_wChW-vRTQ9hKxcGIy4HBOfwACtw4AAs_rwQd8QPeC03KeRhgE",
    "CAACAgUAAx0CT7wjlQACGqFeQvDB6zrGFARZQPLUAgjKjbn7UAACPQEAAl6mRAN3GFRd_ZKRgBgE",
    "CAACAgIAAx0CT7wjlQACGqJeQvE-E1KTLZOd6ZTifnqtKPUL7wACYgIAAujW4hLtBrhjLkSc1hgE",
    "CAACAgUAAx0CT7wjlQACGqNeQvKnv4JMZboYyacd6z9xi9JJpAACKhAAAnmwyAI3SsZosUM60BgE",
    "CAACAgUAAx0CT7wjlQACGqReQvM-ffUBCsr-WzdZeUnUhMEG5wACjQADNA0zDEQ0qj9A6y5BGAQ",
    "CAACAgUAAx0CT7wjlQACGqVeQvSMt5bBb0M20XpW1HArrs_DRwACWwADgJs6A-dfn-m8hNBcGAQ",
    "CAACAgUAAx0CT7wjlQACGqZeQvTYm-5Z4OHjKHiJjnKcUBcMqwAC8AEAAv9NCwa6uWtSex7dXRgE",
    "CAACAgUAAx0CT7wjlQACGqdeQvUAATzpaAJPNq9oBM7Fzv1NcOoAAjwAA8sjeQABtyJKHyvrmPcYBA",
    "CAACAgUAAx0CT7wjlQACGqheQvWACBI5_6Gy083wL2IPNmAOvwACgA8AAn6RAwABuo5iwBs3wt4YBA",
    "CAACAgQAAx0CT7wjlQACGqleQvXSNcE25y-HElEkDUX33LNBMQACggIAArEFUQ8uwlWPhNi92hgE",
    "CAACAgUAAx0CT7wjlQACGqpeQvX_43FyOASO9JwBpUbwKOwsggACLwMAAukKyAOM_3J3n9ovyBgE",
    "CAACAgUAAx0CT7wjlQACGqxeQvauWfWwdwQEoWUIOR19ni8CvwACwA0AAs_rwQePaWgh6l5nURgE",
    "CAACAgUAAx0CT7wjlQACGq1eQvchfTaUwpN5Vzz28ci00WlbbAACbAADGZ0zDwMfpOg88gjVGAQ",
    "CAACAgUAAx0CT7wjlQACGq5eQvgYtt4J0IpZaZpvgQ22In57HQACTgEAAs4IEQZ9vLZj0IvZYxgE",
]


async def set_afk(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/afk <alasan>`` — mark the caller AFK in this group."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    if chat.type == "private":
        await message.reply_text("hanya bisa di gunakan pada grup.")
        return
    parts = (message.text or "").split(None, 1)
    if len(parts) != 2:
        await message.reply_text("ketik /afk <alasan anda>")
        return
    user_name = user.username or user.first_name or str(user.id)
    try:
        await runtime.repos.profiles.set_afk(chat.id, chat.type, user.id, user_name, parts[1])
        await message.reply_text("%s sekarang AFK" % user_name)
    except Exception as exc:
        await message.reply_text("ketik /afk <alasan anda>\n%s" % exc)


async def sudah_nongol(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Group 4: any non-command message clears the sender's AFK status."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None or message.from_user is None:
        return
    try:
        afk = await runtime.repos.profiles.get_active_afk(message.chat.id, message.from_user.id)
        if afk is None:
            return
        await runtime.repos.profiles.clear_afk(message.chat.id, message.from_user.id)
        await message.reply_sticker(random.choice(STICKERS))
    except Exception:  # pragma: no cover - sticker/API failure must not break the group flow
        logger.exception("sudah_nongol failed")


async def _notify_afk(message, teks: str, user_name: str, user_id: object) -> None:
    await message.reply_text(
        "[%s](tg://user?id=%s) gak online, dia lagi %s"
        % (escape_markdown(user_name or ""), user_id, teks),
        parse_mode="Markdown",
    )


async def reply_afk(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Group 1: answer mentions/replies to members who are AFK."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None:
        return
    chat_id = message.chat.id
    already_replied = False

    try:
        entities = message.parse_entities([MessageEntity.TEXT_MENTION, MessageEntity.MENTION])
        if message.entities and entities:
            for entity, entity_text in entities.items():
                if entity.type == MessageEntity.TEXT_MENTION and entity.user is not None:
                    row = await runtime.repos.profiles.get_active_afk(chat_id, entity.user.id)
                elif entity.type == MessageEntity.MENTION:
                    mention = entity_text.replace("@", "")
                    if not mention:
                        return
                    row = await runtime.repos.profiles.get_active_afk_by_username(chat_id, mention)
                else:
                    continue
                if row is not None:
                    already_replied = True
                    teks, user_name, user_id = row
                    await _notify_afk(message, teks, user_name, user_id)
    except Exception:
        logger.exception("reply_afk mention lookup failed")

    reply = message.reply_to_message
    if reply is None or reply.from_user is None or already_replied:
        return
    try:
        target = reply.from_user
        if target.username:
            row = await runtime.repos.profiles.get_active_afk_by_username(chat_id, target.username)
        else:
            row = await runtime.repos.profiles.get_active_afk(chat_id, target.id)
        if row is not None:
            teks, user_name, user_id = row
            await _notify_afk(message, teks, user_name, user_id)
    except Exception:
        logger.exception("reply_afk reply lookup failed")
