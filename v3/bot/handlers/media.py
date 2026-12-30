"""Saved-media commands: ``/media``, ``/smedia``, ``/xmedia``, ``/rmedia``."""
from __future__ import annotations

import ast
import logging
import os
import random
import re

from telegram import Message, Update
from telegram.ext import ContextTypes

from ..kamus import kamus
from ..runtime import get_runtime

logger = logging.getLogger(__name__)

def _thumb_info(obj) -> tuple[str, int, int]:
    thumb = getattr(obj, "thumbnail", None) or getattr(obj, "thumb", None)
    if thumb is None:
        return "", 0, 0
    return thumb.file_id, thumb.width or 0, thumb.height or 0


def describe_media(message: Message) -> tuple[str, str, str, str] | None:
    """Return ``(media_value, tipe, thumb_id, image_size)`` for a message.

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
        return audio.file_id, "audio", "", "0x0"
    if animation is not None:
        thumb_id, width, height = _thumb_info(animation)
        if not thumb_id:
            thumb_id, width, height = animation.file_id, animation.width, animation.height
        return animation.file_id, "animation", thumb_id, "%sx%s" % (width, height)
    if document is not None:
        thumb_id, width, height = _thumb_info(document)
        if not thumb_id:
            thumb_id, width, height = document.file_id, document.width, document.height
        return document.file_id, "document", thumb_id, "%sx%s" % (width, height)
    if photo:
        return photo[0].file_id, "photo", photo[-1].file_id, "%sx%s" % (photo[-1].width, photo[-1].height)
    if sticker is not None:
        thumb_id, width, height = _thumb_info(sticker)
        if not thumb_id:
            thumb_id = sticker.file_id
        return sticker.file_id, "sticker", thumb_id, "%sx%s" % (width, height)
    if video is not None:
        thumb_id, width, height = _thumb_info(video)
        if not thumb_id:
            return video.file_id, "video", "", "0x0"
        return video.file_id, "video", thumb_id, "%sx%s" % (width, height)
    if voice is not None:
        return voice.file_id, "voice", "", "0x0"
    if video_note is not None:
        return video_note.file_id, "video_note", "", "0x0"
    if contact is not None:
        value = contact.vcard if contact.vcard is not None else str(contact)
        return value, "contact", "", "0x0"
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
        with open(media_value, "rb") as handle:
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
    described = describe_media(target)
    if described is None:
        await message.reply_text(str(kamus("media_asing")))
        return
    media_value, tipe, thumb_id, image_size = described
    keyword = " ".join(args)
    if await runtime.repos.media.keyword_exists(chat.id, keyword):
        await message.reply_text("Double keyword")
        return
    nomor = await runtime.repos.media.next_number(chat.id)
    waktu = target.date.strftime("%Y-%m-%d %H:%M:%S")
    await runtime.repos.media.add(
        nomor=nomor,
        waktu=waktu,
        chat_id=chat.id,
        chat_type=chat.type,
        media_tipe=tipe,
        media_keyword=keyword,
        media_id=media_value,
        thumb_id=thumb_id,
        image_size=image_size,
    )
    await message.reply_text(str(kamus("media_simpan") % keyword))


async def media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/media <keyword>`` — send the media saved under ``keyword``."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    args = list(context.args or [])
    if await runtime.repos.rekam.has_active(chat.id):
        await message.reply_text(str(kamus("media_kulgram")))
        return
    if not args:
        await message.reply_text(str(kamus("media_kurang")))
        return
    keyword = " ".join(args)
    row = await runtime.repos.media.get_by_keyword(chat.id, keyword)
    if row is None:
        await message.reply_text(str(kamus("media_kosong")))
        return
    media_type, media_value = row[0], row[1]
    reply_to = message.reply_to_message.message_id if message.reply_to_message else None
    await send_saved_media(context.bot, chat.id, media_type, media_value, reply_to)
    if keyword == "resign2":
        try:
            member = await chat.get_member(message.from_user.id)
            if str(member.status) in ("administrator", "creator",
                                       "ChatMemberStatus.ADMINISTRATOR", "ChatMemberStatus.OWNER"):
                await context.bot.leave_chat(chat.id)
        except Exception:
            logger.exception("resign2 leave_chat failed")


async def rmedia(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/rmedia`` — send a random saved media entry."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    numbers = await runtime.repos.media.numbers(chat.id)
    if not numbers:
        await message.reply_text(str(kamus("media_kosong")))
        return
    chosen = str(random.choice(numbers))
    row = await runtime.repos.media.get_by_number(chat.id, chosen)
    if row is None:
        await message.reply_text(str(kamus("media_kosong")))
        return
    media_type, media_value, keyword = row[0], row[1], row[2]
    reply_to = message.reply_to_message.message_id if message.reply_to_message else None
    await send_saved_media(context.bot, chat.id, media_type, media_value, reply_to)
    if keyword == "resign2":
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
    for row in await runtime.repos.media.download_rows(chat.id):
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
