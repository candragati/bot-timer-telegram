"""New-member ASL (Age/Sex/Location) verification: ``asl``, ``check_age``, ``lupaUmur``, ``setUmur``.

The rules live in :class:`timerbot.application.membership.MembershipService`;
this module only talks to Telegram (replies, auto-delete, IceTea bridge).
"""
from __future__ import annotations

import asyncio
import logging

from telegram import Update
from telegram.ext import ContextTypes

from timerbot.infrastructure.telegram.decorators import requires_message
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)

AUTO_DELETE_DELAY = 5.0


async def _auto_delete(bot, chat_id: int, message_ids: list[int], delay: float = AUTO_DELETE_DELAY) -> None:
    """Delete the prompt/user messages after a short delay (legacy 5s sleep)."""
    await asyncio.sleep(delay)
    for message_id in message_ids:
        try:
            await bot.delete_message(chat_id, message_id)
        except Exception:
            continue


def _spawn_auto_delete(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_ids: list[int]):
    """Start :func:`_auto_delete` as a tracked task.

    ``asyncio.create_task`` only keeps a weak reference: the task can be garbage
    collected mid-sleep and is not cancelled on shutdown. ``Application.create_task``
    keeps a strong reference and awaits it in ``stop()``; fall back to the raw call
    for offline harnesses whose ``application`` is a plain stub.
    """
    coro = _auto_delete(context.bot, chat_id, message_ids)
    create_task = getattr(context.application, "create_task", None)
    if create_task is not None:
        return create_task(coro)
    return asyncio.create_task(coro)


async def _welcome_verified(update: Update, context: ContextTypes.DEFAULT_TYPE, user_id: str) -> None:
    """Notify the IceTea bridge and welcome a member that just verified."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    await runtime.integrations.icetea.notify_asl(
        chat_id=chat.id, user_id=user_id, message_id=message.message_id
    )
    reply = await message.reply_text("Welcome to the group!")
    _spawn_auto_delete(context, chat.id, [message.message_id, reply.message_id])


@requires_message
async def asl(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Status handler: greet new members and start the 10-minute ASL timer."""
    message = update.effective_message
    chat = update.effective_chat
    runtime = get_runtime(context)
    if not message.new_chat_members:
        return
    to_delete: list[int] = [message.message_id]

    for member in message.new_chat_members:
        if runtime.settings.bot_id is not None and member.id == runtime.settings.bot_id:
            continue
        user_name = member.username or member.first_name or str(member.id)
        action = await runtime.services.membership.on_join(
            chat_id=chat.id, chat_type=chat.type, user_id=member.id, user_name=user_name
        )
        if action.kind == "ignored":
            continue
        reply = await message.reply_text(action.text)
        to_delete.append(reply.message_id)

    if to_delete:
        _spawn_auto_delete(context, chat.id, to_delete)


@requires_message
async def check_age(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Group 5 text handler — parse the ASL answer of a pending new member."""
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    runtime = get_runtime(context)
    chat_id = chat.id
    user_id = str(user.id)
    to_delete: list[int] = []

    try:
        answer = await runtime.services.membership.evaluate_answer(
            chat_id=chat_id, user_id=user.id, text=message.text or ""
        )
        if not answer.handled:
            return
        for teks in answer.replies:
            sent = await message.reply_text(teks)
            to_delete.append(sent.message_id)
        if answer.verified:
            await _welcome_verified(update, context, user_id)
    finally:
        if to_delete:
            to_delete.append(message.message_id)
            _spawn_auto_delete(context, chat_id, to_delete)


@requires_message
async def lupaUmur(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/lupaUmur`` — remind the caller of the age they previously claimed."""
    message = update.effective_message
    user = update.effective_user
    runtime = get_runtime(context)
    await message.reply_text(await runtime.services.membership.forget_age(user.id))


@requires_message
async def setUmur(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/setUmur <umur>`` — manually set the caller's recorded age."""
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    runtime = get_runtime(context)
    parts = (message.text or "").split(None, 1)
    if len(parts) != 2:
        await message.reply_text("ketik /setUmur <umur anda sekarang>")
        return
    try:
        text = await runtime.services.membership.set_age(
            chat_id=chat.id,
            chat_type=chat.type,
            user_id=user.id,
            user_name=user.username or user.first_name or str(user.id),
            raw_age=parts[1],
        )
        await message.reply_text(text)
    except Exception as exc:
        await message.reply_text(str(exc))
