"""Saved-media commands: ``/media``, ``/smedia``, ``/xmedia``, ``/rmedia``."""
from __future__ import annotations

import ast
import logging
import os
import re

from telegram import Message, Update
from telegram.ext import ContextTypes

from timerbot.domain.kamus import kamus
from timerbot.domain.models import MediaDescriptor
from timerbot.infrastructure.fileio import open_binary
from timerbot.infrastructure.telegram.messenger import ADMIN_STATUSES
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)


def _thumb_info(obj) -> tuple[str, int, int]:
    thumb = getattr(obj, "thumbnail", None) or getattr(obj, "thumb", None)
    if thumb is None:
        return "", 0, 0
    return thumb.file_id, thumb.width or 0, thumb.height or 0


def describe_media(message: Message) -> MediaDescriptor | None:
    """Return the :class:`MediaDescriptor` for a message, or ``None``.

    Order of precedence and field selection follow the legacy ``/smedia`` code.
    """
    audio = message.audio
    animation = message.animation
    document = message.document
    photo = message.photo
    sticker = message.sticker
    video = message.video
    voice = message.voice
    video_note = message.video_note
    contact = message.contact

    if audio is not None:
        return MediaDescriptor(audio.file_id, "audio", "", "0x0")
    if animation is not None:
        thumb_id, width, height = _thumb_info(animation)
        if not thumb_id:
            thumb_id, width, height = animation.file_id, animation.width, animation.height
        return MediaDescriptor(animation.file_id, "animation", thumb_id, "%sx%s" % (width, height))
    if document is not None:
        thumb_id, width, height = _thumb_info(document)
        if not thumb_id:
            thumb_id, width, height = document.file_id, document.width, document.height
        return MediaDescriptor(document.file_id, "document", thumb_id, "%sx%s" % (width, height))
    if photo:
        return MediaDescriptor(
            photo[0].file_id, "photo", photo[-1].file_id,
            "%sx%s" % (photo[-1].width, photo[-1].height),
        )
    if sticker is not None:
        thumb_id, width, height = _thumb_info(sticker)
        if not thumb_id:
            thumb_id = sticker.file_id
        return MediaDescriptor(sticker.file_id, "sticker", thumb_id, "%sx%s" % (width, height))
    if video is not None:
        thumb_id, width, height = _thumb_info(video)
        if not thumb_id:
            return MediaDescriptor(video.file_id, "video", "", "0x0")
        return MediaDescriptor(video.file_id, "video", thumb_id, "%sx%s" % (width, height))
    if voice is not None:
        return MediaDescriptor(voice.file_id, "voice", "", "0x0")
    if video_note is not None:
        return MediaDescriptor(video_note.file_id, "video_note", "", "0x0")
    if contact is not None:
        value = contact.vcard if contact.vcard is not None else str(contact)
        return MediaDescriptor(value, "contact", "", "0x0")
    return None


async def send_saved_media(bot, chat_id: int, media_type: str, media_value: str, reply_to: int | None = None) -> None:
    """Send a stored media entry by type (mirrors the legacy dispatch dict)."""
    kwargs: dict = {}
    if reply_to is not None:
        kwargs["reply_to_message_id"] = reply_to
    if media_type == "contact":
        try:
            vcard = ast.literal_eval(media_value)
            kwargs["phone_number"] = vcard["phone_number"]
            kwargs["first_name"] = vcard["first_name"]
        except Exception:
            first_name = re.findall(r"FN:(.*)", media_value)
            phone = re.findall(r"MOBILE:(.*)", media_value)
            kwargs["phone_number"] = phone[0] if phone else ""
            kwargs["first_name"] = first_name[0] if first_name else ""
        await bot.send_contact(chat_id, **kwargs)
        return
    if os.path.isfile(media_value):
        async with open_binary(media_value) as handle:
            await getattr(bot, f"send_{media_type}")(chat_id, handle, **kwargs)
        return
    param_name = {
        "audio": "audio", "document": "document", "animation": "animation", "photo": "photo",
        "sticker": "sticker", "video": "video", "voice": "voice", "video_note": "video_note",
    }.get(media_type)
    if param_name is None:
        raise ValueError(f"unsupported media type: {media_type}")
    await getattr(bot, f"send_{media_type}")(chat_id, **{param_name: media_value}, **kwargs)


async def smedia(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/smedia <keyword>`` as a reply — save the replied media under a keyword."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    args = list(context.args or [])
    if not args:
        await message.reply_text(str(kamus("media_kurang")))
        return
    target = message.reply_to_message
    if target is None:
        await message.reply_text(str(kamus("media_asing")))
        return
    descriptor = describe_media(target)
    if descriptor is None:
        await message.reply_text(str(kamus("media_asing")))
        return
    keyword = " ".join(args)
    saved = await runtime.services.media.save(
        chat_id=chat.id,
        chat_type=chat.type,
        waktu=target.date.strftime("%Y-%m-%d %H:%M:%S"),
        descriptor=descriptor,
        keyword=keyword,
    )
    if not saved:
        await message.reply_text("Double keyword")
        return
    await message.reply_text(str(kamus("media_simpan") % keyword))


async def _maybe_leave_on_resign(bot, chat, user_id: int) -> None:
    try:
        member = await chat.get_member(user_id)
        if str(member.status) in ADMIN_STATUSES:
            await bot.leave_chat(chat.id)
    except Exception:
        logger.exception("resign2 leave_chat failed")


async def media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/media <keyword>`` — send the media saved under ``keyword``."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    args = list(context.args or [])
    if await runtime.services.media.is_recording(chat.id):
        await message.reply_text(str(kamus("media_kulgram")))
        return
    if not args:
        await message.reply_text(str(kamus("media_kurang")))
        return
    keyword = " ".join(args)
    entry = await runtime.services.media.lookup(chat.id, keyword)
    if entry is None:
        await message.reply_text(str(kamus("media_kosong")))
        return
    reply_to = message.reply_to_message.message_id if message.reply_to_message else None
    await send_saved_media(context.bot, chat.id, entry.media_type, entry.media_id, reply_to)
    if keyword == "resign2" and message.from_user is not None:
        await _maybe_leave_on_resign(context.bot, chat, message.from_user.id)


async def rmedia(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/rmedia`` — send a random saved media entry."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    entry = await runtime.services.media.random_entry(chat.id)
    if entry is None:
        await message.reply_text(str(kamus("media_kosong")))
        return
    reply_to = message.reply_to_message.message_id if message.reply_to_message else None
    await send_saved_media(context.bot, chat.id, entry.media_type, entry.media_id, reply_to)
    if entry.keyword == "resign2":
        await context.bot.leave_chat(chat.id)


async def xmedia(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/xmedia`` — download every stored preview into ``static/``."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    await message.reply_text("start download")
    static_dir = runtime.settings.static_dir
    static_dir.mkdir(parents=True, exist_ok=True)
    for row in await runtime.services.media.download_rows(chat.id):
        file_id = row[5] or row[4]
        if not file_id:
            continue
        target = static_dir / str(file_id)
        if target.exists():
            continue
        try:
            media_file = await context.bot.get_file(file_id)
            await media_file.download_to_drive(str(target))
        except Exception:
            logger.debug("xmedia download failed for %s", file_id)
    await message.reply_text("download selesai")
