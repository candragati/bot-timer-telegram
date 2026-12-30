"""English-day enforcement (message handler group 2).

Replaces the blocking ``googletrans`` call with :class:`LanguageDetector` and
uses PTB v22 restrictions (``ChatPermissions`` / ``restrict_chat_member``).
"""
from __future__ import annotations

import datetime
import logging
import random

from telegram import ChatPermissions, Update
from telegram.ext import ContextTypes

from ..runtime import get_runtime
from ..services.langdetect import clean_text_for_detection

logger = logging.getLogger(__name__)

TEXTS = (
    "Please use only English in Sunday.",
    "Its seems you didnt read the rules",
    "Dont forget to use English today",
    "Please read our rules!",
    "Just one day to use english",
    "Should i kick your ass?",
    "If you join this group, you must follow our rules",
    "Use english, and i will stop reply your chat again",
    "Hmm.... you dont speak english. Its sunday!",
    "Pak, pake english pak",
    "Speak english mblo",
)

ADMIN_STATUSES = ("administrator", "creator", "ChatMemberStatus.ADMINISTRATOR", "ChatMemberStatus.OWNER")
MUTED_PERMISSIONS = ChatPermissions(
    can_send_messages=False,
    can_send_polls=False,
    can_send_other_messages=False,
    can_add_web_page_previews=False,
    can_change_info=False,
    can_invite_users=False,
    can_pin_messages=False,
)


def english_day_window(message_date: datetime.datetime) -> tuple[str, str]:
    """Return ``(YYYY-MM-DD, weekday_abbr)`` in WIB (UTC+7) for message time."""
    local = message_date + datetime.timedelta(hours=7)
    return local.strftime("%Y-%m-%d"), local.strftime("%a")


async def echo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Group 2: remind non-English speakers on the configured English day."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    sender = update.effective_user
    if message is None or chat is None or sender is None:
        return
    try:
        english_day = await runtime.repos.settings.get_english_day(chat.id)
        if not english_day:
            return
        raw_text = message.text or message.caption
        if raw_text is None:
            return
        tanggal, hari = english_day_window(message.date)
        cleaned = clean_text_for_detection(raw_text)
        if not cleaned.strip():
            return
        try:
            language = await runtime.language.detect(cleaned)
        except Exception:
            logger.debug("language detection failed", exc_info=True)
            return
        if not language or hari != english_day or language == "en":
            return

        entry = await runtime.repos.blacklist.get_entry(chat.id, sender.id, tanggal)
        if entry is None:
            await runtime.repos.blacklist.add_entry(
                chat.id, chat.type, sender.id, sender.username or sender.first_name, tanggal
            )
            await context.bot.send_message(
                chat.id, random.choice(TEXTS), reply_to_message_id=message.message_id
            )
            return
        mute_count = entry[1]
        if mute_count < 3:
            await runtime.repos.blacklist.increment_mute(chat.id, sender.id, tanggal)
            sisa = 2 - mute_count
            member = await chat.get_member(sender.id)
            is_admin = str(member.status) in ADMIN_STATUSES
            if sisa == 0:
                if is_admin:
                    text = "Your next-non-english chat will be deleted."
                else:
                    text = "Your next-non-english chat will make you muted to this group for 24 hours."
            else:
                text = "You have %s remaining" % sisa
            await context.bot.send_message(chat.id, text, reply_to_message_id=message.message_id)
            return
        if mute_count != 3:
            return
        member = await chat.get_member(sender.id)
        if str(member.status) in ADMIN_STATUSES:
            try:
                await message.delete()
            except Exception:
                await context.bot.send_message(
                    chat.id, "Gak bisa di delete nih", reply_to_message_id=message.message_id
                )
            return
        can_send = getattr(member, "can_send_messages", True)
        if can_send is None or can_send:
            mute_until = datetime.datetime.now() + datetime.timedelta(hours=24)
            tanggal_mute = mute_until.strftime("%Y-%m-%d %H:%M:%S")
            await runtime.repos.blacklist.set_mute_until(tanggal_mute, chat.id, sender.id, tanggal)
            await context.bot.restrict_chat_member(
                chat.id, sender.id, MUTED_PERMISSIONS, until_date=mute_until
            )
            await context.bot.send_message(
                chat.id, "Restricted until {}!".format(tanggal_mute),
                reply_to_message_id=message.message_id,
            )
        else:
            await context.bot.send_message(
                chat.id, "Already muted.", reply_to_message_id=message.message_id
            )
    except Exception:
        logger.exception("langdetect echo failed")
