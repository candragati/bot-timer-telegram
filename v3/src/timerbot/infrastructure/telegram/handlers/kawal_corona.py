"""KawalCorona commands ``/cor`` / ``/corstat``.

The polling job lives in :mod:`timerbot.infrastructure.telegram.jobs`; the
statistics and subscription rules live in
:class:`timerbot.application.corona.CoronaStatsService`.
"""
from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)


async def cor(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/cor <provinsi>|sub <provinsi>|unsub <provinsi>``."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    args = list(context.args or [])
    if not args:
        await message.reply_text("Silahkan tulis nama provinsinya")
        return
    try:
        lines = await runtime.services.corona.command(
            chat_id=chat.id, chat_type=chat.type, args=args
        )
        await message.reply_text(
            "".join("%s \n" % line for line in lines), parse_mode="Markdown"
        )
    except Exception as exc:
        logger.exception("cor command failed")
        await message.reply_text("%s" % exc)


async def corstat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/corstat <provinsi>`` — send the recorded history chart."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    provinsi = " ".join(context.args or [])
    if not provinsi:
        await message.reply_text("pakai: /corstat <provinsi>")
        return
    try:
        await runtime.services.corona.send_history_chart(chat.id, provinsi)
    except Exception:
        logger.exception("corstat failed")
        await message.reply_text("gagal membuat grafik")
