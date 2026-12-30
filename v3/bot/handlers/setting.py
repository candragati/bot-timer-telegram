"""Chat settings: ``/setting en|asl|spam|nsfw ...`` and username resolution."""
from __future__ import annotations

import calendar
import logging

from telegram import Update
from telegram.ext import ContextTypes

from ..runtime import get_runtime

logger = logging.getLogger(__name__)

VALID_VALUES = {
    "asl": ("ON", "OFF", "UMUR"),
    "spam": ("ON", "OFF"),
    "nsfw": ("ON", "OFF"),
}


async def setting(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/setting <en|asl|spam|nsfw> <value>`` — admins only."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    args = list(context.args or [])
    try:
        member = await chat.get_member(user.id)
        status = str(member.status)
    except Exception:
        status = ""
    if status not in ("administrator", "creator", "ChatMemberStatus.ADMINISTRATOR",
                      "ChatMemberStatus.OWNER"):
        await message.reply_text("user biasa kayak kamu gak bisa suruh-suruh aku")
        return
    if not args:
        await message.reply_text("setting apa pak?")
        return
    cmd = args[0].lower()
    if cmd == "en":
        days = list(calendar.day_abbr)
        try:
            value = args[1].upper()
            if value == "CLEAR":
                await runtime.repos.settings.clear_english_day(chat.id)
                await message.reply_text("sudah gak ada english day lagi. horee...")
            else:
                english_day = args[1].title()
                index_day = days.index(english_day)
                day_name = calendar.day_name[index_day]
                await runtime.repos.settings.upsert_field(chat.id, chat.type, "english_day", english_day)
                await message.reply_text(f"english day is set for {day_name}")
        except Exception:
            await message.reply_text(f"choose one from {days}")
        return
    if cmd in VALID_VALUES:
        if len(args) < 2:
            await message.reply_text("pilih ON|OFF|UMUR")
            return
        value = args[1].upper()
        if value not in VALID_VALUES[cmd]:
            await message.reply_text("pilih " + "|".join(VALID_VALUES[cmd]))
            return
        await runtime.repos.settings.upsert_field(chat.id, chat.type, cmd, value)
        status_text = "aktif" if value != "OFF" else "non aktif"
        await message.reply_text(f"filter {cmd} {status_text}")
        return
    await message.reply_text("aku gak selalu ngerti kamu mas...")


async def resolve_username(bot, chat_id: int, user_id: object, user_name: object) -> str:
    """Return ``@username`` or an HTML mention linking to ``user_id``.

    Port of the legacy ``modul.setting.getUsername`` helper used by ``/qotd``.
    """
    alt = '<a href="tg://user?id=%s">@%s</a>' % (user_id, user_name)
    try:
        target_id = int(str(user_id))
    except (TypeError, ValueError):
        return alt
    candidates: list[tuple[int, int]] = []
    try:
        candidates.append((int(chat_id), target_id))
    except (TypeError, ValueError):
        pass
    candidates.append((target_id, target_id))
    for cid, uid in candidates:
        try:
            member = await bot.get_chat_member(cid, uid)
            username = getattr(member.user, "username", None)
            if username:
                return "@" + username
        except Exception:
            continue
    return alt
