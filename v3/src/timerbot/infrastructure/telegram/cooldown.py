"""Per-user, per-command message gate: cooldown + FIFO queue.

The gate sits on the PTB ``Application`` subclass (:class:`QueueApplication`):
``process_update`` is the single entry point PTB awaits for every update, so
gating there covers every handler group.  The key is ``(user, command)``:
different commands (``/cm``, ``/status``, ...) have independent cooldowns and
queues, and non-command messages share one per-user bucket.

* A message from a user for a command inside the ``MESSAGE_COOLDOWN_SECONDS``
  window is dropped (a burst of the same command serves only its first message).
* A message that passes the cooldown while the same user's earlier update for
  that command is still running waits on that key's ``asyncio.Lock`` and is
  processed after it finishes, so the bot replies only after the earlier work
  is done.
* Non-message updates (callback queries, membership changes, ...) bypass the
  gate.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Hashable

from telegram import Update
from telegram.ext import Application

logger = logging.getLogger(__name__)

#: ``bot_data`` key holding the :class:`MessageGate` instance.
GATE_KEY = "message_gate"

#: Drop unlocked keys once the table grows past this many users.
_PRUNE_THRESHOLD = 4096

#: Gate key: ``(user key, command name)``; ``""`` for non-command messages.
GateKey = tuple[int, str]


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
        self._last: dict[Hashable, float] = {}

    def allow(self, key: Hashable) -> bool:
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


class MessageGate:
    """Cooldown plus per-user FIFO serialisation for message updates."""

    #: Maximum updates one user may have running or waiting at once; extra
    #: messages that pass the cooldown are dropped instead of piling up.
    MAX_PENDING = 5

    def __init__(self, cooldown: MessageCooldown) -> None:
        self.cooldown = cooldown
        self._locks: dict[GateKey, asyncio.Lock] = {}
        self._pending: dict[GateKey, int] = {}

    def lock(self, key: GateKey) -> asyncio.Lock:
        """The ``asyncio.Lock`` serialising updates from one user."""
        lock = self._locks.get(key)
        if lock is None:
            if len(self._locks) > _PRUNE_THRESHOLD:
                self._locks = {k: v for k, v in self._locks.items() if v.locked()}
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def enter(self, key: GateKey) -> bool:
        """Reserve a queue slot for *key*; ``False`` when the queue is full."""
        pending = self._pending.get(key, 0)
        if pending >= self.MAX_PENDING:
            return False
        self._pending[key] = pending + 1
        return True

    def leave(self, key: GateKey) -> None:
        pending = self._pending.get(key, 0) - 1
        if pending > 0:
            self._pending[key] = pending
        else:
            self._pending.pop(key, None)


def _user_key(update: Update) -> int | None:
    """Sender id, else the channel/sender chat, else the chat id."""
    user = update.effective_user
    if user is not None:
        return user.id
    message = update.effective_message
    sender_chat = getattr(message, "sender_chat", None) if message is not None else None
    if sender_chat is not None:
        return sender_chat.id
    chat = update.effective_chat
    return chat.id if chat is not None else None


def _command_name(update: Update) -> str:
    """Command name for the update: ``/cm@Bot args`` -> ``cm``; ``""`` otherwise."""
    message = update.effective_message
    if message is None:
        return ""
    text = (message.text or message.caption or "").lstrip()
    if not text.startswith("/"):
        return ""
    token = text.split(maxsplit=1)[0][1:]
    return token.split("@", 1)[0].lower()


def _gate_key(update: Update) -> GateKey | None:
    """Gate key: ``(user, command)``; non-command messages use ``""``."""
    user = _user_key(update)
    if user is None:
        return None
    return (user, _command_name(update))


def _is_message_update(update: object) -> bool:
    """True only for real message updates — callback queries are NOT messages.

    ``Update.effective_message`` also returns ``callback_query.message``, so
    using it here would cooldown/queue button taps (spinner hangs, rapid clicks
    get dropped).  Gate only message / edited message / channel posts.
    """
    if not isinstance(update, Update):
        return False
    return bool(
        update.message
        or update.edited_message
        or update.channel_post
        or update.edited_channel_post
    )


class QueueApplication(Application):
    """PTB ``Application`` that gates message updates per user and command.

    ``process_update`` wraps the whole handler chain (all groups) for one
    update, so the key's lock is held until every handler for that update
    finishes and is released even when a handler raises.
    """

    async def process_update(self, update: object) -> None:
        gate: MessageGate | None = self.bot_data.get(GATE_KEY)
        if gate is None or not _is_message_update(update):
            await super().process_update(update)
            return
        key = _gate_key(update)  # type: ignore[arg-type]
        if key is None:
            await super().process_update(update)
            return
        if not gate.cooldown.allow(key):
            logger.debug("message gate: cooldown dropped update for key %s", key)
            return
        if not gate.enter(key):
            logger.debug("message gate: queue full for key %s", key)
            return
        try:
            async with gate.lock(key):
                await super().process_update(update)
        finally:
            gate.leave(key)


__all__ = [
    "GATE_KEY",
    "GateKey",
    "MessageCooldown",
    "MessageGate",
    "QueueApplication",
]
