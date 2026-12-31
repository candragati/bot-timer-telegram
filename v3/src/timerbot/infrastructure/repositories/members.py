"""Data access for member verification (``new_members`` table)."""
from __future__ import annotations

from .base import BaseRepository, id_text


class MemberRepository(BaseRepository):
    """ASL / age verification records."""

    async def is_verified(self, chat_id: int, user_id: int) -> bool:
        row = await self._db.fetch_one(
            "SELECT age FROM new_members "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ? AND done = 1",
            (id_text(chat_id), id_text(user_id)),
        )
        return row is not None

    async def add_pending(
        self, chat_id: int, chat_type: str | None, user_id: int, user_name: str | None, tanggal: str
    ) -> None:
        await self._db.execute(
            "INSERT INTO new_members (chat_id, chat_type, user_id, user_name, age, done, waktu) "
            "VALUES (?,?,?,?,?,0,?)",
            (chat_id, chat_type, user_id, user_name, 0, tanggal),
        )

    async def has_pending(self, chat_id: int, user_id: int) -> bool:
        row = await self._db.fetch_one(
            "SELECT age FROM new_members "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ? AND done = 0 AND age = 0",
            (id_text(chat_id), id_text(user_id)),
        )
        return row is not None

    async def mark_verified(self, chat_id: int, user_id: int, age: str) -> None:
        await self._db.execute(
            "UPDATE new_members SET done = 1, age = ? "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
            (age, id_text(chat_id), id_text(user_id)),
        )

    async def reset_verification(self, chat_id: int, user_id: int) -> None:
        """Undo verification after a failed ban (legacy timer failure path)."""
        await self._db.execute(
            "UPDATE new_members SET done = 1, age = '0' "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
            (id_text(chat_id), id_text(user_id)),
        )

    async def history(self, user_id: int) -> list[tuple]:
        """Verified rows for a user across all chats (legacy query ignored chat)."""
        return await self._db.fetch_all(
            "SELECT age, waktu FROM new_members "
            "WHERE CAST(user_id AS TEXT) = ? AND done = 1",
            (id_text(user_id),),
        )

    async def record(self, user_id: int) -> tuple | None:
        return await self._db.fetch_one(
            "SELECT age, waktu FROM new_members WHERE CAST(user_id AS TEXT) = ? ORDER BY rowid",
            (id_text(user_id),),
        )

    async def set_age_manual(
        self,
        chat_id: int,
        chat_type: str,
        user_id: int,
        user_name: str | None,
        age: str,
        tanggal: str,
    ) -> None:
        """``/setUmur``: replace or insert the user's recorded age."""
        async with self._db.transaction() as tx:
            existing = await tx.fetch_one(
                "SELECT age FROM new_members WHERE CAST(user_id AS TEXT) = ?",
                (id_text(user_id),),
            )
            if existing is None:
                await tx.execute(
                    "INSERT INTO new_members (chat_id, chat_type, user_id, user_name, age, done, waktu) "
                    "VALUES (?,?,?,?,?,1,?)",
                    (chat_id, chat_type, user_id, user_name, age, tanggal),
                )
            else:
                await tx.execute(
                    "UPDATE new_members SET done = 1, age = ?, waktu = ? "
                    "WHERE CAST(user_id AS TEXT) = ?",
                    (age, tanggal, id_text(user_id)),
                )
