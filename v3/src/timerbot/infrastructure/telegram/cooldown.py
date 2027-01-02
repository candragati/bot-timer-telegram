"""Per-user cooldown gate for message handlers (group -1).

One message per user per ``MESSAGE_COOLDOWN_SECONDS`` window is dispatched;
any further message from the same user inside the window raises
:class:`~telegram.ext.ApplicationHandlerStop` so the whole update is dropped
across every handler group.  A burst of commands from one user therefore
serves only the first message.

Callback queries are not message updates and stay outside this gate.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Awaitable, Callable

from telegram import Update
from telegram.ext import ApplicationHandlerStop, ContextTypes

logger = logging.getLogger(__name__)

#: Drop old keys once the table grows past this many users.
_PRUNE_THRESHOLD = 4096


class MessageCooldown:
    """Admit one message per user key inside a sliding ``window`` window.

    ``allow(key)`` returns ``True`` and stamps the key when the user is outside
    the window (or the window is disabled); ``False`` when the message must be
    dropped.  Check and stamp happen in the same synchronous call, so under
    asyncio the first message of a burst wins.
    """

    def __init__(
        self,
        window_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.window_seconds = max(0.0, float(window_seconds))
        self._clock = clock
        self._last: dict[int, float] = {}

    def allow(self, key: int) -> bool:
        if self.window_seconds <= 0:
            return True
        now = self._clock()
        last = self._last.get(key)
        if last is not None and now - last < self.window_seconds:
            return False
        self._last[key] = now
        if len(self._last) > _PRUNE_THRESHOLD:
            cutoff = now - self.window_seconds
            self._last = {k: t for k, t in self._last.items() if t > cutoff}
        return True

    def reset(self) -> None:
        """Forget every stamped user (tests / explicit reset)."""
        self._last.clear()


def _cooldown_key(update: Update) -> int | None:
    """Per-user key: the sender, else the channel/sender chat, else the chat."""
    user = update.effective_user
    if user is not None:
        return user.id
    message = update.effective_message
    sender_chat = getattr(message, "sender_chat", None) if message is not None else None
    if sender_chat is not None:
        return sender_chat.id
    chat = update.effective_chat
    return chat.id if chat is not None else None


def make_message_cooldown_gate(
    cooldown: MessageCooldown,
) -> Callable[[Update, ContextTypes.DEFAULT_TYPE], Awaitable[None]]:
    """Build the group -1 handler that enforces ``cooldown`` for messages."""

    async def gate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        key = _cooldown_key(update)
        if key is None:
            return None
        if not cooldown.allow(key):
            logger.debug("message cooldown: dropped update from user %s", key)
            raise ApplicationHandlerStop
        return None

    return gate


__all__ = ["MessageCooldown", "make_message_cooldown_gate"]
