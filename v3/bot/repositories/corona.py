"""Data access for the KawalCorona subscription feature."""
from __future__ import annotations

from .base import BaseRepository, id_text


class CoronaRepository(BaseRepository):
    """Subscriptions (``kawalCoronaSub``) and history (``kawalCorona``)."""

    async def get_sub(self, chat_id: int, area: str) -> tuple | None:
        return await self._db.fetch_one(
            "SELECT area, langganan FROM kawalCoronaSub "
            "WHERE CAST(chat_id AS TEXT) = ? AND area = ?",
            (id_text(chat_id), area),
        )

    async def add_sub(
        self,
        *,
        waktu: str,
        chat_id: int,
        chat_type: str,
        area: str,
        positif: str,
        sembuh: str,
        meninggal: str,
        waktu_berikutnya: str,
    ) -> None:
        await self._db.execute(
            "INSERT INTO kawalCoronaSub (waktu, chat_id, chat_type, area, positif, sembuh, "
            "meninggal, langganan, waktu_berikutnya, done) VALUES (?,?,?,?,?,?,?,1,?,0)",
            (waktu, chat_id, chat_type, area, positif, sembuh, meninggal, waktu_berikutnya),
        )

    async def reactivate_sub(
        self,
        *,
        chat_id: int,
        area: str,
        waktu: str,
        positif: str,
        sembuh: str,
        meninggal: str,
        waktu_berikutnya: str,
    ) -> None:
        await self._db.execute(
            "UPDATE kawalCoronaSub SET waktu = ?, positif = ?, sembuh = ?, meninggal = ?, "
            "langganan = 1, waktu_berikutnya = ?, done = 0 "
            "WHERE CAST(chat_id AS TEXT) = ? AND area = ?",
            (waktu, positif, sembuh, meninggal, waktu_berikutnya, id_text(chat_id), area),
        )

    async def deactivate_sub(self, chat_id: int, area: str) -> None:
        await self._db.execute(
            "UPDATE kawalCoronaSub SET langganan = 0 "
            "WHERE CAST(chat_id AS TEXT) = ? AND area = ?",
            (id_text(chat_id), area),
        )

    async def update_snapshot(
        self,
        *,
        chat_id: int,
        area: str,
        waktu: str,
        positif: str,
        sembuh: str,
        meninggal: str,
        waktu_berikutnya: str,
    ) -> None:
        await self._db.execute(
            "UPDATE kawalCoronaSub SET waktu = ?, positif = ?, sembuh = ?, meninggal = ?, "
            "waktu_berikutnya = ? WHERE CAST(chat_id AS TEXT) = ? AND area = ?",
            (waktu, positif, sembuh, meninggal, waktu_berikutnya, id_text(chat_id), area),
        )

    async def active_subs(self) -> list[tuple]:
        return await self._db.fetch_all(
            "SELECT waktu, area, chat_id, positif, sembuh, meninggal, waktu_berikutnya "
            "FROM kawalCoronaSub WHERE langganan = 1"
        )

    async def set_next_time(self, chat_id: int, area: str, waktu_berikutnya: str) -> None:
        await self._db.execute(
            "UPDATE kawalCoronaSub SET waktu_berikutnya = ? "
            "WHERE CAST(chat_id AS TEXT) = ? AND area = ? AND langganan = 1",
            (waktu_berikutnya, id_text(chat_id), area),
        )

    async def history(self, chat_id: int, area: str) -> list[tuple]:
        return await self._db.fetch_all(
            "SELECT positif, sembuh, meninggal, strftime('%Y-%m-%d', tanggal) FROM kawalCorona "
            "WHERE CAST(chat_id AS TEXT) = ? AND area = ? "
            "GROUP BY strftime('%Y-%m-%d', tanggal)",
            (id_text(chat_id), area),
        )

    async def add_history(
        self, tanggal: str, chat_id: int, area: str, positif: str, sembuh: str, meninggal: str
    ) -> None:
        await self._db.execute(
            "INSERT INTO kawalCorona (tanggal, chat_id, area, positif, sembuh, meninggal) "
            "VALUES (?,?,?,?,?,?)",
            (tanggal, chat_id, area, positif, sembuh, meninggal),
        )
