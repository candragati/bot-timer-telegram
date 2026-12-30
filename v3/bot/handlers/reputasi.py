"""Reputation commands ``/rg`` and ``/rb`` plus the shared rendering helper."""
from __future__ import annotations

import logging

import emoji
from telegram import Update
from telegram.ext import ContextTypes

from ..runtime import get_runtime

logger = logging.getLogger(__name__)


async def format_reputation(runtime, chat_id: int, user_id: int) -> str:
    """Render the ``reputasi`` block (stars / :shit:) for a member."""
    good, bad = await runtime.repos.profiles.reputation_summary(chat_id, user_id)
    if good == 0 and bad == 0:
        return ""
    if good > 10:
        rep_g = ":star: x {}".format(good)
    else:
        rep_g = ":star:" * good
    if bad > 10:
        rep_b = ":shit: x {}".format(bad)
    else:
        rep_b = ":shit " * bad
    return emoji.emojize("reputasi\n{}\n{}".format(rep_g, rep_b))


async def _give_reputation(update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str) -> None:
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None:
        return
    try:
        reply = message.reply_to_message
        if reply is None or reply.from_user is None or message.from_user is None:
            raise LookupError("no reply target")
        target = reply.from_user
        giver = message.from_user
        target_name = target.username or target.first_name or str(target.id)
        giver_name = giver.username or giver.first_name or str(giver.id)
        parts = (message.text or "").split(None, 1)
        tanggal = reply.date.strftime("%Y-%m-%d %H:%M:%S")
        if str(target.id) == str(giver.id):
            await message.reply_text("Gak bisa ngasih reputasi punya sendiri")
            return
        if len(parts) != 2:
            await message.reply_text("kasih alasan untuk reputasi ini")
            return
        try:
            await runtime.repos.profiles.add_reputation(
                kind=kind,
                tanggal=tanggal,
                chat_id=message.chat.id,
                chat_type=message.chat.type,
                user_id=target.id,
                user_name=target_name,
                alasan=parts[1],
                user_id_from=giver.id,
                user_name_from=giver_name,
            )
        except Exception:
            await message.reply_text("Gak bisa simpan reputasi :(")
            return
        if kind == "good":
            await message.reply_text("%s dapet reputasi bagus dari %s" % (target_name, giver_name))
        else:
            await message.reply_text("%s dapet reputasi jelek dari %s" % (target_name, giver_name))
    except Exception:
        await message.reply_text("mau ngasih reputasi ke siapa mas?")


async def reputasi_good(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/rg <alasan>`` as a reply — give positive reputation."""
    await _give_reputation(update, context, "good")


async def reputasi_bad(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/rb <alasan>`` as a reply — give negative reputation."""
    await _give_reputation(update, context, "bad")
