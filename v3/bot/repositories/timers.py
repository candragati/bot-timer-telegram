"""Data access for the ``daftar_timer`` table."""
from __future__ import annotations

from dataclasses import dataclass

from .base import BaseRepository, id_text


@dataclass(frozen=True)
class TimerRow:
    """A row of ``daftar_timer``."""

    waktu: str
    pesan: str
    chat_id: int
    user_name: str
    sholat: str
    kota: str
    user_id: int


class TimerRepository(BaseRepository):
    """CRUD for scheduled timers / prayer schedules / bans."""

    async def schedule(
        self,
        *,
        waktu: str,
        chat_id: int,
        chat_type: str | None,
        user_id: int,
        user_name: str | None,
        pesan: str,
        sholat: str = "",
        kota: str = "",
    ) -> None:
        await self._db.execute(
            "INSERT INTO daftar_timer "
            "(waktu, chat_id, chat_type, user_id, user_name, pesan, done, sholat, kota) "
            "VALUES (?,?,?,?,?,?,0,?,?)",
            (waktu, chat_id, chat_type, user_id, user_name, pesan, sholat, kota),
        )

    async def due_timers(self, now_timestamp: str) -> list[TimerRow]:
        """Timers whose due time has arrived and that haven't been fired yet."""
        rows = await self._db.fetch_all(
            "SELECT waktu, pesan, chat_id, user_name, sholat, kota, user_id "
            "FROM daftar_timer WHERE done = 0 AND waktu <= ? ORDER BY waktu, rowid",
            (now_timestamp,),
        )
        return [
            TimerRow(
                waktu=str(row[0]),
                pesan=str(row[1]) if row[1] is not None else "",
                chat_id=int(row[2]),
                user_name=str(row[3]) if row[3] is not None else "",
                sholat=str(row[4]) if row[4] is not None else "",
                kota=str(row[5]) if row[5] is not None else "",
                user_id=int(row[6]) if row[6] is not None else 0,
            )
            for row in rows
        ]

    async def mark_done(self, waktu: str, chat_id: int) -> None:
        await self._db.execute(
            "UPDATE daftar_timer SET done = 1 WHERE waktu = ? AND CAST(chat_id AS TEXT) = ?",
            (waktu, id_text(chat_id)),
        )

    async def delete_for_member(self, chat_id: int, user_id: int, pesan: str) -> None:
        await self._db.execute(
            "DELETE FROM daftar_timer "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ? AND pesan = ?",
            (id_text(chat_id), id_text(user_id), pesan),
        )

    async def pending_for_user(self, chat_id: int, user_id: int) -> list[tuple]:
        return await self._db.fetch_all(
            "SELECT waktu, pesan, sholat, kota FROM daftar_timer "
            "WHERE CAST(user_id AS TEXT) = ? AND CAST(chat_id AS TEXT) = ? AND done = 0",
            (id_text(user_id), id_text(chat_id)),
        )

    async def mark_done_for_user(self, waktu: str, chat_id: int, user_id: int) -> None:
        await self._db.execute(
            "UPDATE daftar_timer SET done = 1 "
            "WHERE waktu = ? AND CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
            (waktu, id_text(chat_id), id_text(user_id)),
        )

    async def has_sholat_schedule(self, kota: str, tanggal: str, chat_id: int) -> bool:
        row = await self._db.fetch_one(
            "SELECT waktu FROM daftar_timer "
            "WHERE kota = ? AND DATE(waktu) = ? AND CAST(chat_id AS TEXT) = ?",
            (kota, tanggal, id_text(chat_id)),
        )
        return row is not None

    async def open_timer(self, chat_id: int, user_id: int) -> tuple[str, int] | None:
        row = await self._db.fetch_one(
            "SELECT waktu, done FROM daftar_timer "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ? AND done = 0",
            (id_text(chat_id), id_text(user_id)),
        )
        if row is None:
            return None
        return str(row[0]), int(row[1] or 0)

    async def reschedule_open_timers(self, chat_id: int, user_id: int, waktu: str) -> None:
        await self._db.execute(
            "UPDATE daftar_timer SET waktu = ? "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
            (waktu, id_text(chat_id), id_text(user_id)),
        )
