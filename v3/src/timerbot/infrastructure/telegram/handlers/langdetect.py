"""English-day enforcement (message handler group 2).

The rule engine lives in :class:`timerbot.application.english_day.EnglishDayService`;
this handler only forwards the message fields.
"""
from __future__ import annotations

import datetime

from telegram import Update
from telegram.ext import ContextTypes

from timerbot.application.english_day import TEXTS, english_day_window  # re-exported
from timerbot.infrastructure.telegram.runtime import get_runtime

__all__ = ["TEXTS", "echo", "english_day_window"]


async def echo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Group 2: remind non-English speakers on the configured English day."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    sender = update.effective_user
    if message is None or chat is None or sender is None:
        return
    text = message.text or message.caption
    if text is None:
        return
    await runtime.services.english_day.process(
        chat_id=chat.id,
        chat_type=chat.type,
        user_id=sender.id,
        user_name=sender.username or sender.first_name or str(sender.id),
        text=text,
        message_date=message.date or datetime.datetime.now(),
        message_id=message.message_id,
    )
