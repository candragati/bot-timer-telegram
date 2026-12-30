"""Chat reader/writer: ``/baca``, ``/tulis``, ``/judul`` and message capture."""
from __future__ import annotations

import datetime
import logging

from telegram import Message, Update
from telegram.ext import ContextTypes

from ..runtime import Runtime, get_runtime
from ..utils.telegram_compat import forwarded_metadata

logger = logging.getLogger(__name__)


def _thumbnail(obj) -> tuple[str | None, int, int]:
    """Return ``(file_id, width, height)`` of a media object's thumbnail."""
    thumb = getattr(obj, "thumbnail", None) or getattr(obj, "thumb", None)
    if thumb is None:
        return None, 0, 0
    return thumb.file_id, thumb.width or 0, thumb.height or 0


async def _save_avatar(context: ContextTypes.DEFAULT_TYPE, runtime: Runtime, message: Message) -> None:
    """Download the sender's profile picture to ``gambar/<username>`` (best effort)."""
    user = message.from_user
    if user is None:
        return
    target = runtime.settings.gambar_dir / (user.username or str(user.id))
    if target.exists():
        return
    try:
        photos = await context.bot.get_user_profile_photos(user.id, limit=1)
        if not photos.photos:
            return
        file = await context.bot.get_file(photos.photos[0][-1].file_id)
        await file.download_to_drive(str(target))
    except Exception:
        logger.debug("avatar download failed for %s", user.id)


async def _save_media(context: ContextTypes.DEFAULT_TYPE, runtime: Runtime, file_id: str) -> None:
    target = runtime.settings.gambar_dir / file_id
    if target.exists():
        return
    try:
        file = await context.bot.get_file(file_id)
        await file.download_to_drive(str(target))
    except Exception:
        logger.debug("media download failed for %s", file_id)


async def baca(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/baca`` — start recording the chat from this (or the replied) message."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    chat_title = f"PM{chat.id}" if chat.type == "private" else chat.title
    baca_id = message.reply_to_message.message_id if message.reply_to_message else message.message_id
    try:
        sekarang = str(datetime.date.today())
        nomor = await runtime.repos.rekam.count(chat.id) + 1
        if await runtime.repos.rekam.has_active(chat.id):
            await message.reply_text("Saya lagi sibuk membaca. Belum disuruh untuk /tulis")
            return
        await runtime.repos.rekam.start(
            nomor=nomor,
            waktu=sekarang,
            chat_id=chat.id,
            chat_type=chat.type,
            chat_title=chat_title or "",
            baca=baca_id,
        )
        await message.reply_text(
            "Mulai membaca...\nsetelah mencapai 100 chat, pencatatan akan dihentikan."
        )
    except Exception as exc:
        await message.reply_text("Silahkan reply chat yang akan ditandai untuk dibaca\n%s" % exc)


async def tulis(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/tulis`` — finish the recording and send the generated PDF."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    tulis_id = message.reply_to_message.message_id if message.reply_to_message else message.message_id
    active = await runtime.repos.rekam.active(chat.id)
    try:
        if active is None:
            await message.reply_text("Saya tidak tau mau nulis apa...")
            return
        nomor, baca_id = active[0], active[6]
        if int(baca_id) > int(tulis_id):
            await message.reply_text("Jangan suruh saya naik-turun gitu mas...")
            return
        await message.reply_text("Sedang menulis...")
        pdf_path = await runtime.pdf.build_rekam_pdf(chat.id)
        await runtime.repos.rekam.update_bookmark(nomor, chat.id, tulis_id, 1)
        with pdf_path.open("rb") as handle:
            await context.bot.send_document(chat.id, handle, filename=pdf_path.name)
    except Exception as exc:
        if active is not None:
            try:
                await runtime.repos.rekam.update_bookmark(active[0], chat.id, tulis_id, 0)
            except Exception:
                logger.exception("failed to revert rekam bookmark")
        await message.reply_text("Bingung...\n%s" % exc)


async def isi(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Group 3 message handler — append messages to the active recording."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    active = await runtime.repos.rekam.active(chat.id)
    if active is None:
        return
    nomor, baca_id = active[0], active[6]
    jarak = message.message_id - int(baca_id)
    if jarak == 50:
        await message.reply_text("INFORMASI\n\nsudah sampai 50 chat...")
    elif jarak >= 100:
        await message.reply_text("INFORMASI\n\nsudah sampai 100 chat.\nPencatatan dihentikan")
        await tulis(update, context)
        return

    await _save_avatar(context, runtime, message)

    # Media handling (photo / sticker / animation) mirrors the legacy order.
    photo = message.photo
    sticker = message.sticker
    animation = message.animation
    if photo:
        media = photo[-1].file_id
        isi_text = message.caption or ""
        teks_media = str(media)
        await _save_media(context, runtime, media)
        image_size = "%sx%s" % (photo[-1].width, photo[-1].height)
    elif sticker is not None:
        thumb_id, width, height = _thumbnail(sticker)
        media = thumb_id or sticker.file_id
        teks_media = str(media)
        isi_text = ""
        await _save_media(context, runtime, media)
        image_size = "%sx%s" % (width, height) if thumb_id else "0x0"
    elif animation is not None:
        thumb_id, width, height = _thumbnail(animation)
        media = thumb_id or animation.file_id
        teks_media = str(media)
        isi_text = ""
        await _save_media(context, runtime, media)
        image_size = "%sx%s" % (width, height) if thumb_id else "0x0"
    else:
        isi_text = message.text or message.caption or ""
        teks_media = ""
        image_size = "0x0"

    reply_id = message.reply_to_message.message_id if message.reply_to_message else 0
    fwd_username, fwd_name = forwarded_metadata(message)
    nama = " ".join(part for part in (user.first_name, user.last_name) if part) or None
    waktu = message.date.strftime("%Y-%m-%d %H:%M:%S")

    try:
        exists = await runtime.repos.rekam.log_exists(nomor, chat.id, message.message_id)
        if not exists:
            await runtime.repos.rekam.add_log(
                nomor=nomor,
                waktu=waktu,
                chat_id=chat.id,
                user_id=user.id,
                username=user.username,
                nama=nama,
                message_chat=isi_text,
                message_media=teks_media,
                message_id=message.message_id,
                reply_to=reply_id,
                image_size=image_size,
                forward_username=fwd_username,
                forward_name=fwd_name,
            )
        else:
            await runtime.repos.rekam.update_log_text(nomor, chat.id, message.message_id, isi_text)
    except Exception:
        logger.exception("rekam isi failed for chat %s message %s", chat.id, message.message_id)


async def judul(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/judul`` as a reply — set the title/author of the active recording."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    try:
        reply = message.reply_to_message
        if reply is None or reply.from_user is None:
            raise ValueError("reply ke pesan judul terlebih dahulu")
        target = reply.from_user
        judul_teks = reply.text or ""
        active = await runtime.repos.rekam.active(chat.id)
        if active is None:
            await message.reply_text("Silahkan tandai chat dengan reply /baca")
            return
        author = target.username or target.first_name or str(target.id)
        await runtime.repos.rekam.set_title(active[0], chat.id, judul_teks, author, target.id)
        await message.reply_text("Judul : %s\nOleh %s" % (judul_teks, author))
    except Exception as exc:
        await message.reply_text("Gak bisa nulis judul\n%s" % exc)
