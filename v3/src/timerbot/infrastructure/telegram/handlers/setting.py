"""Chat settings: ``/setting en|asl|spam|nsfw ...`` and username resolution."""
from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from timerbot.domain.errors import ValidationError
from timerbot.infrastructure.telegram.messenger import ADMIN_STATUSES
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)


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
    if status not in ADMIN_STATUSES:
        await message.reply_text("user biasa kayak kamu gak bisa suruh-suruh aku")
        return
    if not args:
        await message.reply_text("setting apa pak?")
        return
    cmd = args[0].lower()
    if cmd == "en":
        if len(args) < 2:
            await message.reply_text("choose one from Sen, Mon, Tue, Wed, Thu, Fri, Sat")
            return
        if args[1].upper() == "CLEAR":
            await runtime.services.settings.clear_english_day(chat.id)
            await message.reply_text("sudah gak ada english day lagi. horee...")
            return
        try:
            day_name = await runtime.services.settings.set_english_day(
                chat.id, chat.type, args[1]
            )
            await message.reply_text(f"english day is set for {day_name}")
        except ValidationError as exc:
            await message.reply_text(str(exc))
        return
    if cmd in ("asl", "spam", "nsfw"):
        if len(args) < 2:
            await message.reply_text("pilih ON|OFF|UMUR")
            return
        try:
            await runtime.services.settings.set_flag(chat.id, chat.type, cmd, args[1])
        except ValidationError as exc:
            await message.reply_text(str(exc))
            return
        status_text = "aktif" if args[1].upper() != "OFF" else "non aktif"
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
