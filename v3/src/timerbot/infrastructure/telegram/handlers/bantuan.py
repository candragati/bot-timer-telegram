"""Help commands backed by the kamus message catalogue."""
from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

from timerbot.domain.kamus import kamus


async def help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message is not None:
        await update.effective_message.reply_text(kamus("cmd_help"))


async def help_timer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message is not None:
        await update.effective_message.reply_text(kamus("cmd_help_timer"))


async def help_qotd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message is not None:
        await update.effective_message.reply_text(kamus("cmd_help_qotd"))


async def help_jadwal_sholat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message is not None:
        await update.effective_message.reply_text(kamus("cmd_help_jadwal_sholat"))
