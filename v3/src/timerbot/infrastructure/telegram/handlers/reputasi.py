"""Reputation commands ``/rg`` and ``/rb``."""
from __future__ import annotations

import asyncio
import datetime
import io
import logging
from types import SimpleNamespace

from telegram import Update
from telegram.ext import ContextTypes

from timerbot.infrastructure.certificate import render_certificate
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)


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
        target_name = getattr(target, "full_name", None) or target.first_name or target.username or str(target.id)
        giver_name = getattr(giver, "full_name", None) or giver.first_name or giver.username or str(giver.id)
        parts = (message.text or "").split(None, 1)
        tanggal = reply.date.strftime("%Y-%m-%d %H:%M:%S")
        if str(target.id) == str(giver.id):
            await message.reply_text("Gak bisa ngasih reputasi punya sendiri")
            return
        if len(parts) != 2:
            await message.reply_text("kasih alasan untuk reputasi ini")
            return
        try:
            await runtime.services.reputation.give(
                kind=kind,
                chat_id=message.chat.id,
                chat_type=message.chat.type,
                target_id=target.id,
                target_name=target_name,
                giver_id=giver.id,
                giver_name=giver_name,
                alasan=parts[1],
                tanggal=tanggal,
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

#: Emoji shown in the caption (the PNG itself has no colour-emoji glyphs).
TIER_EMOJI = {
    "Legenda": "🏆",
    "Master": "🥇",
    "Ahli": "🥈",
    "Terpelajar": "🥉",
    "Anggota Baik": "📗",
    "Anggota Biasa": "📄",
    "Kontroversial": "⚠️",
    "Perusak": "☠️",
}



#: Indonesian month names for the issue date on the certificate.
BULAN = (
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
)


async def _profile_photo(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> bytes | None:
    """Largest profile photo of the user as JPEG bytes (None when unavailable)."""
    try:
        photos = await context.bot.get_user_profile_photos(user_id, limit=1)
    except Exception:
        return None
    if not getattr(photos, "total_count", 0) or not getattr(photos, "photos", None):
        return None
    try:
        sizes = photos.photos[0]
        file_id = sizes[-1].file_id
        tg_file = await context.bot.get_file(file_id)
        data = await tg_file.download_as_bytearray()
        return bytes(data) if data else None
    except Exception:
        logger.debug("sertifikat: profile photo download failed", exc_info=True)
        return None

async def sertifikat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/sertifikat [@user|id]`` (or reply) — cross-group reputation certificate."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    target = None
    reply = message.reply_to_message
    if reply is not None and reply.from_user is not None:
        target = reply.from_user
    elif context.args:
        arg = context.args[0].strip()
        if arg.lstrip("-").isdigit():
            try:
                member = await chat.get_member(int(arg))
                target = member.user
            except Exception:
                target = None
        else:
            username = arg.lstrip("@")
            try:
                member = await context.bot.get_chat_member(chat.id, username)
                target = member.user
            except Exception:
                target = None
            if target is None:
                # not in this chat / lookup failed: fall back to stored rows
                try:
                    found = await runtime.services.reputation.find_user(username)
                except Exception:
                    found = None
                if found is not None:
                    found_id, stored_name = found
                    display = stored_name or username
                    try:
                        chat_info = await context.bot.get_chat(found_id)
                        live_name = getattr(chat_info, "full_name", None) or getattr(
                            chat_info, "first_name", None
                        )
                        if live_name:
                            display = live_name
                    except Exception:
                        pass
                    target = SimpleNamespace(
                        id=found_id, full_name=display, username=username
                    )
    else:
        target = message.from_user
    if target is None:
        await message.reply_text(
            "member tidak ketemu — reply membernya, atau /sertifikat @username / user_id"
        )
        return
    user_id = target.id
    name = getattr(target, "full_name", None) or target.username or str(user_id)
    good, bad, groups = await runtime.services.reputation.global_summary(user_id)
    tier = runtime.services.reputation.tier(good, bad)
    date_str = datetime.date.today()
    date_str = f"{date_str.day} {BULAN[date_str.month - 1]} {date_str.year}"
    avatar = await _profile_photo(context, user_id)
    try:
        reviews = await runtime.services.reputation.latest_reviews(user_id, 5)
    except Exception:
        logger.debug("sertifikat: latest reviews lookup failed", exc_info=True)
        reviews = []
    png = await asyncio.to_thread(
        render_certificate, name, good, bad, tier, groups, date_str, avatar,
        runtime.settings.base_dir, reviews,
        community=getattr(chat, "title", None),
    )
    emoji = TIER_EMOJI.get(tier, "📄")
    caption = f"{emoji} **{tier}** — {name}\n⭐ {good} · 💩 {bad} · lintas {groups} grup"
    await message.reply_photo(photo=io.BytesIO(png), caption=caption, parse_mode="Markdown")
