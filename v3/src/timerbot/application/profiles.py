"""Profile and AFK use cases (``/bio``, ``/me``, ``/afk``)."""
from __future__ import annotations

from timerbot.domain.ports import ProfileRepositoryPort


class ProfileService:
    """Per-chat bios and ``/me`` info."""

    def __init__(self, profiles: ProfileRepositoryPort) -> None:
        self._profiles = profiles

    async def bio(self, chat_id: int, user_id: int) -> str | None:
        return await self._profiles.get_bio(chat_id, user_id)

    async def set_bio(
        self, chat_id: int, chat_type: str, user_id: int, user_name: str | None, text: str
    ) -> None:
        await self._profiles.set_bio(chat_id, chat_type, user_id, user_name, text)

    async def me(self, chat_id: int, user_id: int) -> tuple[str | None, str | None] | None:
        return await self._profiles.get_me(chat_id, user_id)

    async def set_me(
        self, chat_id: int, chat_type: str, user_id: int, user_name: str | None, text: str
    ) -> None:
        await self._profiles.set_me(chat_id, chat_type, user_id, user_name, text)


class AfkService:
    """Away-from-keyboard markers per chat."""

    def __init__(self, profiles: ProfileRepositoryPort) -> None:
        self._profiles = profiles

    async def set_afk(
        self, chat_id: int, chat_type: str, user_id: int, user_name: str, reason: str
    ) -> None:
        await self._profiles.set_afk(chat_id, chat_type, user_id, user_name, reason)

    async def active(self, chat_id: int, user_id: int) -> tuple[str, str, int] | None:
        return await self._profiles.get_active_afk(chat_id, user_id)

    async def active_by_username(self, chat_id: int, username: str) -> tuple[str, str, int] | None:
        return await self._profiles.get_active_afk_by_username(chat_id, username)

    async def clear(self, chat_id: int, user_id: int) -> None:
        await self._profiles.clear_afk(chat_id, user_id)
