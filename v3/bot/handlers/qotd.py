"""Quote-of-the-day commands: ``/qotd``, ``/rqotd``, ``/dqotd``, ``/sqotd``, ``/xqotd``."""
from __future__ import annotations

import asyncio
import datetime
import html
import io
import logging
import random

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from telegram import Update
from telegram.ext import ContextTypes

from ..kamus import kamus
from ..runtime import get_runtime
from ..utils.telegram_compat import forwarded_author
from .setting import resolve_username

logger = logging.getLogger(__name__)

DEQUOTE_MESSAGES = [
    "Quote tidak dapat ditongolkan karena berpotensi merusak akhlak",
    "kata-kata quote ini berisi konten radikal",
    "Quote ini dilarang muncul",
    "Silahkan pilih id quote yang lain aja",
    "Tidak boleh dilihat oleh umat",
    "Rakyat perlu quote segar supaya bisa bahagia",
    "User pembuat quote ini dalam pantauan",
    "sang pembuat quote perlu edukasi akhlak",
    "Quote ini diblokir",
    "Isi quote di hide. Kalo penasaran, itu urusan anda",
    "Mulutmu harimau mu. Jinakkan supaya tidak menyakiti orang",
]


async def qotd(update: Update, context: ContextTypes.DEFAULT_TYPE, quote_id: str | None = None) -> None:
    """Save a quoted reply, or display quote ``quote_id``."""
    runtime = get_runtime(context)
    repo = runtime.repos.quotes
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
            waktu = reply.date.strftime("%Y-%m-%d %H:%M:%S")
            quote = reply.text
            existing = await repo.find_by_quote(chat_id, quote)
            if existing is not None:
                await message.reply_text(kamus("qotd_dobel") % existing)
                return
            user_name, user_id = forwarded_author(reply)
            if user_id is None and reply.from_user is not None:
                user_name = reply.from_user.username
                user_id = reply.from_user.id
            nomor = await repo.count(chat_id) + 1
            await repo.add(
                nomor=nomor,
                waktu=waktu,
                chat_id=chat_id,
                chat_type=chat.type,
                user_id=user_id,
                user_name=user_name,
                quote=quote,
            )
            await message.reply_text(kamus("quote_simpan") % (nomor, nomor, nomor))
        except Exception:
            await message.reply_text(kamus("qotd_mogok"))
        return

    row = await repo.get(chat_id, quote_id)
    if row is None:
        await message.reply_text(kamus("quote_not_found"))
        return
    quote, user_id, nomor, user_name, hapus = row
    try:
        username_html = await resolve_username(context.bot, chat_id, user_id, user_name)
        teks = "<i>{}</i>\n\n{}:{}".format(html.escape(str(quote)), username_html, nomor)
        if hapus == 1:
            await message.reply_text(random.choice(DEQUOTE_MESSAGES))
        else:
            try:
                reply_id = message.reply_to_message.message_id
                await context.bot.send_message(
                    chat_id=chat_id, reply_to_message_id=reply_id, text=teks, parse_mode="HTML"
                )
            except Exception:
                await message.reply_html(teks)
        await repo.increment_hit(chat_id, nomor)
    except Exception:
        logger.exception("qotd display failed")


async def rqotd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/rqotd`` — show a random non-hidden quote."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None:
        return
    nomor = await runtime.repos.quotes.random_nomor(message.chat.id)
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
    if not args:
        await message.reply_text(kamus("quote_kurang"))
        return
    if not str(args[0]).isdigit():
        await message.reply_text(kamus("quote_kurang"))
        return
    if await runtime.repos.quotes.count(chat_id) == 0:
        await message.reply_text(kamus("dqotd_not_found"))
        return
    await runtime.repos.quotes.hide(chat_id, args[0])
    await message.reply_text(kamus("dqotd_sukses"))


def build_qotd_workbook(rows: list[tuple]) -> bytes:
    """Create the ``Export.xlsx`` workbook content for ``/xqotd``."""
    headers = ("ID", "WAKTU", "USERNAME", "QUOTE")
    sekarang = datetime.datetime.now()
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "Export QOTD"
    _try_style(sheet["A1"], "Title")
    sheet["A2"] = "Periode %s" % sekarang.strftime("%Y-%m-%d")
    _try_style(sheet["A2"], "Headline 4")
    for col in range(len(headers)):
        cell = sheet.cell(column=col + 1, row=3, value=headers[col])
        _try_style(cell, "Accent4")
        cell.alignment = Alignment(horizontal="center")
        cell.font = Font(size=8, color="FFFFFF")
    sheet.column_dimensions["A"].width = 5
    sheet.column_dimensions["B"].width = 20
    sheet.column_dimensions["C"].width = 30
    sheet.column_dimensions["D"].width = 50
    for index, row in enumerate(rows):
        for col in range(4):
            sheet.cell(column=col + 1, row=index + 4, value=row[col] if col < len(row) else None)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _try_style(cell, style_name: str) -> None:
    try:
        cell.style = style_name
    except Exception:  # style missing in some openpyxl versions
        pass


async def xqotd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/xqotd`` — export every quote of this chat to XLSX and DM it to the caller."""
    runtime = get_runtime(context)
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    try:
        rows = await runtime.repos.quotes.all_rows(message.chat.id)
        content = await asyncio.to_thread(build_qotd_workbook, rows)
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
    chat_id = message.chat.id
    repo = runtime.repos.quotes
    if not args:
        rows = await repo.top_by_hits(chat_id, 5)
        teks = "TOP Quote by hit"
        tampil = "".join("x%s %s:%s\n" % (row[2], row[3], row[1]) for row in rows)
    elif str(args[0]) == "member":
        rows = await repo.top_members(chat_id, 5)
        teks = "Member yang quotable"
        tampil = "".join("%sx %s\n" % (row[0], row[2]) for row in rows)
    else:
        user_name = str(args[0]).replace("@", "")
        rows = await repo.top_by_user(chat_id, user_name, 5)
        if not rows:
            teks = ""
            tampil = "Silahkan mensyen member disini"
        else:
            teks = "TOP Quote dari %s" % user_name
            tampil = "".join("x%s %s:%s\n" % (row[2], row[3], row[1]) for row in rows)
    await message.reply_text("%s\n\n%s" % (teks, tampil))
