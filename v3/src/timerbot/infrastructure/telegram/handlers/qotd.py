"""Quote-of-the-day commands: ``/qotd``, ``/rqotd``, ``/dqotd``, ``/sqotd``, ``/xqotd``."""
from __future__ import annotations

import html
import io
import logging
import random

from telegram import Update
from telegram.ext import ContextTypes

from timerbot.application.quotes import DEQUOTE_MESSAGES
from timerbot.domain.kamus import kamus
from timerbot.infrastructure.telegram.compat import forwarded_author
from timerbot.infrastructure.telegram.handlers.setting import resolve_username
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)


async def qotd(update: Update, context: ContextTypes.DEFAULT_TYPE, quote_id: str | None = None) -> None:
    """Save a quoted reply, or display quote ``quote_id``."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    chat_id = chat.id
    args = list(context.args or [])
    if quote_id is None and args and str(args[0]).isdigit():
        quote_id = str(args[0])

    if quote_id is None:
        reply = message.reply_to_message
        try:
            if reply is None or not reply.text:
                raise ValueError("no quoted text")
            user_name, user_id = forwarded_author(reply)
            if user_id is None and reply.from_user is not None:
                user_name = reply.from_user.username
                user_id = reply.from_user.id
            status, nomor = await runtime.services.quotes.save(
                chat_id=chat_id,
                chat_type=chat.type,
                waktu=reply.date.strftime("%Y-%m-%d %H:%M:%S"),
                user_id=int(user_id or 0),
                user_name=user_name,
                quote=reply.text,
            )
            if status == "duplicate":
                await message.reply_text(kamus("qotd_dobel") % nomor)
            else:
                await message.reply_text(kamus("quote_simpan") % (nomor, nomor, nomor))
        except Exception:
            await message.reply_text(kamus("qotd_mogok"))
        return

    record = await runtime.services.quotes.view(chat_id, quote_id)
    if record is None:
        await message.reply_text(kamus("quote_not_found"))
        return
    try:
        username_html = await resolve_username(
            context.bot, chat_id, record.user_id, record.user_name
        )
        teks = "<i>{}</i>\n\n{}:{}".format(html.escape(record.quote), username_html, record.nomor)
        if record.hidden:
            await message.reply_text(random.choice(DEQUOTE_MESSAGES))
        else:
            try:
                reply_id = message.reply_to_message.message_id
                await context.bot.send_message(
                    chat_id=chat_id, reply_to_message_id=reply_id, text=teks, parse_mode="HTML"
                )
            except Exception:
                await message.reply_html(teks)
    except Exception:
        logger.exception("qotd display failed")


async def rqotd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/rqotd`` — show a random non-hidden quote."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None:
        return
    nomor = await runtime.services.quotes.random_id(message.chat.id)
    if nomor is None:
        await message.reply_text(kamus("quote_not_found"))
        return
    await qotd(update, context, quote_id=str(nomor))


async def dqotd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/dqotd <id>`` — hide a quote."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None:
        return
    args = list(context.args or [])
    chat_id = message.chat.id
    if not args or not str(args[0]).isdigit():
        await message.reply_text(kamus("quote_kurang"))
        return
    if await runtime.services.quotes.count(chat_id) == 0:
        await message.reply_text(kamus("dqotd_not_found"))
        return
    await runtime.services.quotes.hide(chat_id, str(args[0]))
    await message.reply_text(kamus("dqotd_sukses"))


async def xqotd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/xqotd`` — export every quote of this chat to XLSX and DM it to the caller."""
    runtime = get_runtime(context)
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    try:
        content = await runtime.services.quotes.export_xlsx(message.chat.id)
        await context.bot.send_document(user.id, io.BytesIO(content), filename="Export.xlsx")
        await message.reply_text("Berhasil Export.\nCek PM...")
    except Exception as exc:
        await message.reply_text(str(exc))


async def sqotd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/sqotd [member|@username]`` — quote statistics."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None:
        return
    args = list(context.args or [])
    argument = str(args[0]) if args else None
    await message.reply_text(await runtime.services.quotes.stats(message.chat.id, argument))
