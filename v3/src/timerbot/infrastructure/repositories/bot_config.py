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
#: Key holding the JSON list of chats where /cm and /cyt are allowed.
ALLOWED_CHATS_KEY = "allowed_chats"
#: Default whitelist used until /allow_chat changes it.
DEFAULT_ALLOWED_CHATS: tuple[int, ...] = (-1001162202776, -1001149709623)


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

    async def get_allowed_chats(self) -> list[int]:
        """Chat ids allowed to run /cm and /cyt (defaults when unset)."""
        raw = await self.get(ALLOWED_CHATS_KEY)
        if raw is None:
            return list(DEFAULT_ALLOWED_CHATS)
        try:
            return [int(item) for item in json.loads(raw)]
        except Exception:
            return list(DEFAULT_ALLOWED_CHATS)

    async def set_allowed_chats(self, chats: list[int]) -> None:
        await self.set(ALLOWED_CHATS_KEY, json.dumps(sorted({int(c) for c in chats})))
