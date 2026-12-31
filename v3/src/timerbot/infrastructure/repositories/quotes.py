"""Data access for quote-of-the-day (``qotd`` table)."""
from __future__ import annotations

from .base import BaseRepository, id_text


class QuoteRepository(BaseRepository):
    """Quotes stored per chat."""

    async def find_by_quote(self, chat_id: int, quote: str) -> int | None:
        """Find a quote, also matching rows stored with legacy ``''`` escaping."""
        legacy_escaped = quote.replace("'", "''")
        row = await self._db.fetch_one(
            "SELECT nomor FROM qotd WHERE CAST(chat_id AS TEXT) = ? AND (quote = ? OR quote = ?)",
            (id_text(chat_id), quote, legacy_escaped),
        )
        return int(row[0]) if row else None

    async def count(self, chat_id: int) -> int:
        count = await self._db.scalar(
            "SELECT COUNT(*) FROM qotd WHERE CAST(chat_id AS TEXT) = ?",
            (id_text(chat_id),),
        )
        return int(count or 0)

    async def add(
        self,
        *,
        nomor: int,
        waktu: str,
        chat_id: int,
        chat_type: str,
        user_id: int,
        user_name: str | None,
        quote: str,
    ) -> None:
        await self._db.execute(
            "INSERT INTO qotd (nomor, waktu, chat_id, chat_type, user_id, user_name, quote, hapus) "
            "VALUES (?,?,?,?,?,?,?,0)",
            (nomor, waktu, chat_id, chat_type, user_id, user_name, quote),
        )

    async def get(self, chat_id: int, nomor: int | str) -> tuple | None:
        return await self._db.fetch_one(
            "SELECT quote, user_id, nomor, user_name, hapus FROM qotd "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(nomor AS TEXT) = ?",
            (id_text(chat_id), id_text(nomor)),
        )

    async def hide(self, chat_id: int, nomor: int | str) -> None:
        await self._db.execute(
            "UPDATE qotd SET hapus = 1 WHERE CAST(chat_id AS TEXT) = ? AND CAST(nomor AS TEXT) = ?",
            (id_text(chat_id), id_text(nomor)),
        )

    async def increment_hit(self, chat_id: int, nomor: int | str) -> None:
        await self._db.execute(
            "UPDATE qotd SET hit = hit + 1 "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(nomor AS TEXT) = ?",
            (id_text(chat_id), id_text(nomor)),
        )

    async def random_nomor(self, chat_id: int) -> int | None:
        value = await self._db.scalar(
            "SELECT nomor FROM qotd "
            "WHERE CAST(chat_id AS TEXT) = ? AND hapus = 0 ORDER BY RANDOM() LIMIT 1",
            (id_text(chat_id),),
        )
        return int(value) if value is not None else None

    async def top_by_hits(self, chat_id: int, limit: int = 5) -> list[tuple]:
        return await self._db.fetch_all(
            "SELECT user_id, nomor, hit, user_name FROM qotd "
            "WHERE CAST(chat_id AS TEXT) = ? ORDER BY CAST(hit AS INTEGER) DESC LIMIT ?",
            (id_text(chat_id), limit),
        )

    async def top_members(self, chat_id: int, limit: int = 5) -> list[tuple]:
        return await self._db.fetch_all(
            "SELECT COUNT(user_id), user_id, user_name FROM qotd "
            "WHERE CAST(chat_id AS TEXT) = ? GROUP BY user_id ORDER BY COUNT(user_id) DESC LIMIT ?",
            (id_text(chat_id), limit),
        )

    async def top_by_user(self, chat_id: int, user_name: str, limit: int = 5) -> list[tuple]:
        return await self._db.fetch_all(
            "SELECT user_id, nomor, hit, user_name FROM qotd "
            "WHERE CAST(chat_id AS TEXT) = ? AND user_name = ? "
            "ORDER BY CAST(hit AS INTEGER) DESC LIMIT ?",
            (id_text(chat_id), user_name, limit),
        )

    async def all_rows(self, chat_id: int) -> list[tuple]:
        return await self._db.fetch_all(
            "SELECT nomor, waktu, user_name, quote FROM qotd WHERE CAST(chat_id AS TEXT) = ?",
            (id_text(chat_id),),
        )
