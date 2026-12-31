"""Moderation use cases: spam bans and feature gating for the filters."""
from __future__ import annotations

import logging

from timerbot.application.settings import SettingsService
from timerbot.domain.ports import MessengerPort
from timerbot.domain.spam import is_spam_text

logger = logging.getLogger(__name__)

BAN_STICKER = "CAACAgUAAxkBAAIVY18FFska2MmU5E4nPNco6m0RTRQhAALaAAM_5Bom20PZpUJeLM8aBA"


def looks_like_spam(text: str, custom_emoji_count: int = 0) -> bool:
    """Shared spam heuristic: non-Latin text or too many custom emoji."""
    return is_spam_text(text) or custom_emoji_count > 5


class ModerationService:
    """Applies bans and exposes the enabled/disabled state of the filters."""

    def __init__(self, settings: SettingsService, messenger: MessengerPort) -> None:
        self._settings = settings
        self._messenger = messenger

    async def spam_enabled(self, chat_id: int) -> bool:
        return await self._settings.is_on(chat_id, "spam")

    async def nsfw_enabled(self, chat_id: int) -> bool:
        return await self._settings.is_on(chat_id, "nsfw")

    async def ban_author(
        self,
        *,
        chat_id: int,
        user_id: int,
        user_name: str,
        reply_to_message_id: int | None = None,
    ) -> bool:
        """Ban a spammer and report to the chat; returns ``True`` on success."""
        try:
            await self._messenger.ban_member(chat_id, user_id)
            await self._messenger.send_message(
                chat_id,
                "banned [%s](tg://user?id=%s)" % (user_name, user_id),
                parse_mode="Markdown",
            )
            await self._messenger.send_message(
                chat_id,
                "member sudah dikubur...",
                parse_mode="Markdown",
                reply_to_message_id=reply_to_message_id,
            )
            return True
        except Exception:
            logger.exception("spam ban failed for user %s", user_id)
            try:
                await self._messenger.send_sticker(
                    chat_id, BAN_STICKER, reply_to_message_id=reply_to_message_id
                )
                await self._messenger.send_message(
                    chat_id,
                    "ane gagal banned orang ini [%s](tg://user?id=%s)" % (user_name, user_id),
                    parse_mode="Markdown",
                    reply_to_message_id=reply_to_message_id,
                )
            except Exception:
                logger.exception("spam ban failure report failed")
            return False
