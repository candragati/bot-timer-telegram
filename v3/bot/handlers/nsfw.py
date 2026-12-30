"""NSFW filter (message handler group 8) backed by :class:`NsfwService`."""
from __future__ import annotations

import logging
import os
import tempfile

from telegram import Update
from telegram.ext import ContextTypes

from ..runtime import get_runtime
from ..services.nsfw import NsfwUnavailable

logger = logging.getLogger(__name__)

_unavailable_logged = False


async def cek(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Delete photo/video-thumbnail messages scored > 50% NSFW when enabled."""
    global _unavailable_logged
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    try:
        if await runtime.repos.settings.get_flag(chat.id, "nsfw") != "ON":
            return
        if "#amanmin" in (message.caption or "").lower():
            return
        file_id = None
        if message.photo:
            file_id = message.photo[-1].file_id
        elif message.video is not None:
            thumb = getattr(message.video, "thumbnail", None) or getattr(message.video, "thumb", None)
            if thumb is not None:
                file_id = thumb.file_id
        if file_id is None:
            return
        handle, tmp_path = tempfile.mkstemp(suffix=".jpg")
        os.close(handle)
        try:
            file = await context.bot.get_file(file_id)
            await file.download_to_drive(tmp_path)
            score, details = await runtime.nsfw.analyse(tmp_path)
        except NsfwUnavailable as exc:
            if not _unavailable_logged:
                logger.warning("NSFW detection disabled (nudenet unavailable): %s", exc)
                _unavailable_logged = True
            return
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        if score > 50:
            try:
                await message.reply_text(
                    "Message Deleted! NSFW content found!\n\n%s\n"
                    "tambahkan #amanmin pada caption kalau yakin ini aman." % details
                )
                await message.delete()
            except Exception:
                await message.reply_text("%stapi saya gak bisa delete." % details)
    except Exception:
        logger.exception("nsfw check failed")
