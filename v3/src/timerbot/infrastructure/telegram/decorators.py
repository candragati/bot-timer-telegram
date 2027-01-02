"""Reusable decorators for the presentation layer (PTB handlers).

Each decorator removes one repeated preamble from the handlers while keeping
the ``(update, context)`` signature python-telegram-bot expects:

* :func:`requires_message` – skips updates without message/chat/user and hands
  them to the handler as keyword arguments.
* :func:`sudo_only` – restricts a command to ``SUDO_IDS``.
* :func:`admin_only` – restricts a command to chat administrators.
* :func:`safe_handler` – turns an unexpected exception into a short reply
  instead of an unhandled task error.
"""
from __future__ import annotations

import functools
import logging
from typing import Any, Awaitable, Callable

from telegram import Update
from telegram.ext import ContextTypes

from timerbot.domain.kamus import kamus
from timerbot.infrastructure.telegram.messenger import ADMIN_STATUSES
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)

Handler = Callable[..., Awaitable[Any]]
DENIED_SUDO = "⚠️ You don't have permission to use this command."
DENIED_ADMIN = "user biasa kayak kamu gak bisa suruh-suruh aku"


def requires_message(handler: Handler) -> Handler:
    """Ignore updates without a message, chat or user.

    The handler still binds them from ``update`` itself (one line each), so
    static checkers keep seeing the names; only the repeated ``if ... return``
    guard lives here.
    """

    @functools.wraps(handler)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Any:
        if (
            update.effective_message is None
            or update.effective_chat is None
            or update.effective_user is None
        ):
            return None
        return await handler(update, context)

    return wrapper


def sudo_only(
    denied: str = DENIED_SUDO, *, parse_mode: str | None = None
) -> Callable[[Handler], Handler]:
    """Restrict a handler to superusers listed in ``SUDO_IDS``.

    Usable bare (``@sudo_only``) or with arguments
    (``@sudo_only("denied text", parse_mode="Markdown")``).
    """
    if callable(denied):  # bare @sudo_only
        handler = denied
        return sudo_only()(handler)

    def decorator(handler: Handler) -> Handler:
        @functools.wraps(handler)
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Any:
            user = update.effective_user
            if user is None or user.id not in get_runtime(context).settings.sudo_ids:
                message = update.effective_message
                if message is not None:
                    await message.reply_text(denied, parse_mode=parse_mode)
                return None
            return await handler(update, context)

        return wrapper

    return decorator


def admin_only(
    denied: str = DENIED_ADMIN, *, parse_mode: str | None = None
) -> Callable[[Handler], Handler]:
    """Restrict a handler to administrators/creators of the current chat.

    Usable bare (``@admin_only``) or with arguments
    (``@admin_only("denied text")``).
    """
    if callable(denied):  # bare @admin_only
        handler = denied
        return admin_only()(handler)

    def decorator(handler: Handler) -> Handler:
        @functools.wraps(handler)
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Any:
            message = update.effective_message
            chat = update.effective_chat
            user = update.effective_user
            if message is None or chat is None or user is None:
                return None
            try:
                member = await chat.get_member(user.id)
                status = str(member.status)
            except Exception:
                logger.exception("could not resolve chat member status")
                status = ""
            if status not in ADMIN_STATUSES:
                await message.reply_text(denied, parse_mode=parse_mode)
                return None
            return await handler(update, context)

        return wrapper

    return decorator


def admin_or_sudo(denied: str = DENIED_ADMIN, *, parse_mode: str | None = None) -> Callable[[Handler], Handler]:
    """Restrict to chat administrators OR superusers in ``SUDO_IDS``."""
    if callable(denied):  # bare @admin_or_sudo
        return admin_or_sudo()(denied)

    def decorator(handler: Handler) -> Handler:
        @functools.wraps(handler)
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Any:
            message = update.effective_message
            chat = update.effective_chat
            user = update.effective_user
            if message is None or chat is None or user is None:
                return None
            if user.id in get_runtime(context).settings.sudo_ids:
                return await handler(update, context)
            try:
                member = await chat.get_member(user.id)
                status = str(member.status)
            except Exception:
                logger.exception("could not resolve chat member status")
                status = ""
            if status not in ADMIN_STATUSES:
                await message.reply_text(denied, parse_mode=parse_mode)
                return None
            return await handler(update, context)

        return wrapper

    return decorator


def safe_handler(handler: Handler) -> Handler:
    """Reply with the generic error message instead of raising out of the handler."""

    @functools.wraps(handler)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Any:
        try:
            return await handler(update, context)
        except Exception as exc:
            logger.exception("handler %s failed", handler.__name__)
            message = update.effective_message
            if message is not None:
                await message.reply_text("%s\n%s" % (kamus("mogok"), exc))
            return None

    return wrapper


__all__ = ["admin_only", "admin_or_sudo", "requires_message", "safe_handler", "sudo_only"]
