"""Bot-wide key/value storage (``bot_config`` table).

Used for state that is not per-chat: currently the absolute path of the
stored YouTube cookies file (``youtube_cookies``) shared by every ``/cyt``
call. Values are plain strings; callers keep the key names in one place.
"""
from __future__ import annotations

import datetime
import json

from .base import BaseRepository

#: Key holding the absolute path of the stored YouTube cookies file.
YOUTUBE_COOKIES_KEY = "youtube_cookies"


class BotConfigRepository(BaseRepository):
    """Simple ``key -> value`` store for bot-level settings."""

    async def get(self, key: str) -> str | None:
        row = await self._db.fetch_one(
            "SELECT value FROM bot_config WHERE key = ?", (key,)
        )
        return str(row[0]) if row and row[0] is not None else None

    async def set(self, key: str, value: str) -> None:
        await self._db.execute(
            "INSERT INTO bot_config (key, value, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
            "updated_at = excluded.updated_at",
            (key, value, datetime.datetime.now().isoformat(timespec="seconds")),
        )

    async def delete(self, key: str) -> None:
        await self._db.execute("DELETE FROM bot_config WHERE key = ?", (key,))

    async def get_youtube_cookies(self) -> str | None:
        return await self.get(YOUTUBE_COOKIES_KEY)

    async def set_youtube_cookies(self, path: str) -> None:
        await self.set(YOUTUBE_COOKIES_KEY, path)

    async def clear_youtube_cookies(self) -> None:
        await self.delete(YOUTUBE_COOKIES_KEY)
