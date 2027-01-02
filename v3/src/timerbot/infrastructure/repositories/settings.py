"""Data access for chat-level settings and the English-day blacklist."""
from __future__ import annotations

from typing import Any

from .base import BaseRepository, id_text

#: Feature names allowed in ``setting.fitur``.
SETTING_FIELDS = frozenset({
    "english_day", "asl", "spam", "nsfw", "sosmed", "youtube", "reddit",
    "ig", "fb", "tiktok", "twitter", "threads", "capcut",
})


class SettingRepository(BaseRepository):
    """Per-chat switches (``setting`` table: chat_id, chat_type, fitur, variabel)."""

    async def get(self, chat_id: int) -> dict[str, Any] | None:
        rows = await self._db.fetch_all(
            "SELECT fitur, variabel FROM setting WHERE CAST(chat_id AS TEXT) = ?",
            (id_text(chat_id),),
        )
        if not rows:
            return None
        data: dict[str, Any] = {field: None for field in SETTING_FIELDS}
        for fitur, variabel in rows:
            data[fitur] = variabel
        return data

    async def get_english_day(self, chat_id: int) -> str | None:
        return await self.get_flag(chat_id, "english_day")

    async def get_flag(self, chat_id: int, field: str) -> str | None:
        if field not in SETTING_FIELDS:
            raise ValueError(f"unknown setting field: {field}")
        row = await self._db.fetch_one(
            "SELECT variabel FROM setting WHERE CAST(chat_id AS TEXT) = ? AND fitur = ?",
            (id_text(chat_id), field),
        )
        return row[0] if row is not None else None

    async def upsert_field(self, chat_id: int, chat_type: str, field: str, value: object) -> None:
        """Insert or update one ``(chat, fitur)`` row."""
        if field not in SETTING_FIELDS:
            raise ValueError(f"unknown setting field: {field}")
        await self._db.execute(
            "INSERT INTO setting (chat_id, chat_type, fitur, variabel) VALUES (?,?,?,?) "
            "ON CONFLICT(chat_id, fitur) DO UPDATE SET "
            "variabel = excluded.variabel, chat_type = excluded.chat_type",
            (chat_id, chat_type, field, value),
        )

    async def clear_english_day(self, chat_id: int) -> None:
        await self._db.execute(
            "DELETE FROM setting WHERE CAST(chat_id AS TEXT) = ? AND fitur = 'english_day'",
            (id_text(chat_id),),
        )


class BlacklistRepository(BaseRepository):
    """English-day violation tracker (``blacklist`` table)."""

    async def get_entry(self, chat_id: int, user_id: int, tanggal: str) -> tuple[int, int] | None:
        row = await self._db.fetch_one(
            "SELECT user_id, mute FROM blacklist "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ? AND tanggal = ?",
            (id_text(chat_id), id_text(user_id), tanggal),
        )
        if row is None:
            return None
        return int(row[0]), int(row[1] or 0)

    async def add_entry(
        self, chat_id: int, chat_type: str, user_id: int, user_name: str | None, tanggal: str
    ) -> None:
        await self._db.execute(
            "INSERT INTO blacklist (chat_id, chat_type, user_id, user_name, mute, tanggal) "
            "VALUES (?,?,?,?,0,?)",
            (chat_id, chat_type, user_id, user_name, tanggal),
        )

    async def increment_mute(self, chat_id: int, user_id: int, tanggal: str) -> None:
        await self._db.execute(
            "UPDATE blacklist SET mute = mute + 1 "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ? AND tanggal = ?",
            (id_text(chat_id), id_text(user_id), tanggal),
        )

    async def set_mute_until(
        self, until: str, chat_id: int, user_id: int, tanggal: str
    ) -> None:
        await self._db.execute(
            "UPDATE blacklist SET mute_sampe_tanggal = ? "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ? AND tanggal = ?",
            (until, id_text(chat_id), id_text(user_id), tanggal),
        )
