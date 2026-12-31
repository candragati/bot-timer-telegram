"""Telegram adapter for the :class:`MessengerPort` used by application services."""
from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

from telegram import ChatPermissions

from timerbot.infrastructure.fileio import open_binary

ADMIN_STATUSES = frozenset(
    {"administrator", "creator", "ChatMemberStatus.ADMINISTRATOR", "ChatMemberStatus.OWNER"}
)
MUTED_PERMISSIONS = ChatPermissions(
    can_send_messages=False,
    can_send_polls=False,
    can_send_other_messages=False,
    can_add_web_page_previews=False,
    can_change_info=False,
    can_invite_users=False,
    can_pin_messages=False,
)


class TelegramMessenger:
    """Thin async adapter over a PTB ``Bot`` (or a duck-typed test double)."""

    def __init__(self, bot: Any) -> None:
        self._bot = bot

    async def send_message(
        self, chat_id: int, text: str, *, parse_mode: str | None = None,
        reply_to_message_id: int | None = None,
    ) -> None:
        kwargs: dict[str, Any] = {}
        if parse_mode:
            kwargs["parse_mode"] = parse_mode
        if reply_to_message_id is not None:
            kwargs["reply_to_message_id"] = reply_to_message_id
        await self._bot.send_message(chat_id, text, **kwargs)

    async def send_sticker(
        self, chat_id: int, sticker: str, *, reply_to_message_id: int | None = None
    ) -> None:
        kwargs: dict[str, Any] = {}
        if reply_to_message_id is not None:
            kwargs["reply_to_message_id"] = reply_to_message_id
        await self._bot.send_sticker(chat_id, sticker, **kwargs)

    async def send_photo(
        self, chat_id: int, photo_path: Path, *, caption: str = "",
        parse_mode: str | None = None,
    ) -> None:
        async with open_binary(photo_path) as handle:
            await self._bot.send_photo(
                chat_id, photo=handle, caption=caption, parse_mode=parse_mode
            )

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        await self._bot.delete_message(chat_id, message_id)

    async def ban_member(self, chat_id: int, user_id: int) -> None:
        await self._bot.ban_chat_member(chat_id, user_id)

    async def restrict_member(
        self, chat_id: int, user_id: int, until: datetime.datetime
    ) -> None:
        await self._bot.restrict_chat_member(chat_id, user_id, MUTED_PERMISSIONS, until_date=until)

    async def is_admin(self, chat_id: int, user_id: int) -> bool | None:
        """``True``/``False`` for admin status, ``None`` when the lookup fails."""
        try:
            member = await self._bot.get_chat_member(chat_id, user_id)
        except Exception:
            return None
        return str(member.status) in ADMIN_STATUSES


class UnboundMessenger:
    """Placeholder used when the runtime is built without a bot (tests, tools)."""

    async def _fail(self, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("messenger is not bound to a Telegram bot")

    send_message = send_sticker = send_photo = _fail
    delete_message = ban_member = restrict_member = _fail

    async def is_admin(self, chat_id: int, user_id: int) -> bool | None:
        return None
