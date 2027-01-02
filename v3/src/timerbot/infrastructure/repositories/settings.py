"""Data access for chat-level settings and the English-day blacklist."""
from __future__ import annotations

from typing import Any

from .base import BaseRepository, id_text

#: Columns that may be updated through :meth:`SettingRepository.upsert_field`.
SETTING_FIELDS = frozenset({"english_day", "asl", "spam", "nsfw", "sosmed", "youtube", "reddit"})


class SettingRepository(BaseRepository):
    """Per-chat switches (``setting`` table)."""

    async def get(self, chat_id: int) -> dict[str, Any] | None:
        row = await self._db.fetch_one(
            "SELECT english_day, asl, spam, nsfw, sosmed, youtube, reddit FROM setting WHERE CAST(chat_id AS TEXT) = ?",
            (id_text(chat_id),),
        )
        if row is None:
            return None
        return {"english_day": row[0], "asl": row[1], "spam": row[2], "nsfw": row[3], "sosmed": row[4], "youtube": row[5], "reddit": row[6]}

    async def get_english_day(self, chat_id: int) -> str | None:
        settings = await self.get(chat_id)
        return settings["english_day"] if settings else None

    async def get_flag(self, chat_id: int, field: str) -> str | None:
        if field not in SETTING_FIELDS:
            raise ValueError(f"unknown setting field: {field}")
        settings = await self.get(chat_id)
        return settings[field] if settings else None

    async def upsert_field(self, chat_id: int, chat_type: str, field: str, value: object) -> None:
        """Insert a settings row or update ``field`` for ``chat_id``."""
        if field not in SETTING_FIELDS:
            raise ValueError(f"unknown setting field: {field}")
        # One transaction: two concurrent /setting calls for a new chat would
        # otherwise both see "no row" and hit the chat_id PRIMARY KEY.
        async with self._db.transaction() as tx:
            existing = await tx.fetch_one(
                "SELECT chat_id FROM setting WHERE CAST(chat_id AS TEXT) = ?",
                (id_text(chat_id),),
            )
            if existing is None:
                await tx.execute(
                    f"INSERT INTO setting (chat_id, chat_type, {field}) VALUES (?,?,?)",
                    (chat_id, chat_type, value),
                )
            else:
                await tx.execute(
                    f"UPDATE setting SET {field} = ? WHERE CAST(chat_id AS TEXT) = ?",
                    (value, id_text(chat_id)),
                )

    async def clear_english_day(self, chat_id: int) -> None:
        await self._db.execute(
            "UPDATE setting SET english_day = NULL WHERE CAST(chat_id AS TEXT) = ?",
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
