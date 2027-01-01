"""SQLite implementation of :class:`timerbot.domain.ports.TimerRepositoryPort`."""
from __future__ import annotations

from timerbot.domain.models import Timer
from timerbot.infrastructure.repositories.base import BaseRepository, id_text

_SELECT_COLUMNS = (
    "rowid, waktu, chat_id, user_id, user_name, pesan, sholat, kota, done, repeat_seconds"
)


def _to_timer(row: tuple) -> Timer:
    """Map a ``daftar_timer`` row (with rowid first) to a :class:`Timer`."""
    return Timer(
        id=int(row[0]),
        waktu=str(row[1]),
        chat_id=int(row[2]) if row[2] is not None else 0,
        user_id=int(row[3]) if row[3] is not None else 0,
        user_name=str(row[4]) if row[4] is not None else "",
        pesan=str(row[5]) if row[5] is not None else "",
        sholat=str(row[6]) if row[6] is not None else "",
        kota=str(row[7]) if row[7] is not None else "",
        done=bool(row[8]),
        repeat_seconds=int(row[9] or 0),
    )


class TimerRepository(BaseRepository):
    """CRUD for scheduled timers, prayer reminders, bans and repeating timers."""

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
        repeat_seconds: int = 0,
    ) -> int:
        """Insert a timer row and return its rowid (the user-facing timer id)."""
        return await self._db.insert(
            "INSERT INTO daftar_timer "
            "(waktu, chat_id, chat_type, user_id, user_name, pesan, done, sholat, kota, "
            "repeat_seconds) VALUES (?,?,?,?,?,?,0,?,?,?)",
            (waktu, chat_id, chat_type, user_id, user_name, pesan, sholat, kota, int(repeat_seconds)),
        )

    async def due_timers(self, now_timestamp: str) -> list[Timer]:
        """Timers whose due time has arrived and that haven't been fired yet."""
        rows = await self._db.fetch_all(
            f"SELECT {_SELECT_COLUMNS} FROM daftar_timer "
            "WHERE done = 0 AND waktu <= ? ORDER BY waktu, rowid",
            (now_timestamp,),
        )
        return [_to_timer(row) for row in rows]

    async def pending_for_user(self, chat_id: int, user_id: int) -> list[Timer]:
        """Pending timers owned by ``user_id`` in ``chat_id`` (oldest first)."""
        rows = await self._db.fetch_all(
            f"SELECT {_SELECT_COLUMNS} FROM daftar_timer "
            "WHERE CAST(user_id AS TEXT) = ? AND CAST(chat_id AS TEXT) = ? AND done = 0 "
            "ORDER BY waktu, rowid",
            (id_text(user_id), id_text(chat_id)),
        )
        return [_to_timer(row) for row in rows]

    async def count_pending_for_user(self, chat_id: int, user_id: int) -> int:
        value = await self._db.scalar(
            "SELECT COUNT(*) FROM daftar_timer "
            "WHERE CAST(user_id AS TEXT) = ? AND CAST(chat_id AS TEXT) = ? AND done = 0",
            (id_text(user_id), id_text(chat_id)),
        )
        return int(value or 0)

    async def count_active_repeats(self, chat_id: int, user_id: int) -> int:
        """Number of pending repeating timers owned by the user in this chat."""
        value = await self._db.scalar(
            "SELECT COUNT(*) FROM daftar_timer "
            "WHERE CAST(user_id AS TEXT) = ? AND CAST(chat_id AS TEXT) = ? "
            "AND done = 0 AND repeat_seconds > 0",
            (id_text(user_id), id_text(chat_id)),
        )
        return int(value or 0)

    async def delete(self, timer_id: int, chat_id: int, user_id: int) -> bool:
        """Delete ``timer_id`` only when it belongs to ``chat_id`` + ``user_id``.

        Any row state (pending, done, repeating) is deletable; the ownership
        predicate is part of the SQL so a forged id cannot touch other users.
        """
        rowcount = await self._db.execute(
            "DELETE FROM daftar_timer WHERE rowid = ? "
            "AND CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
            (int(timer_id), id_text(chat_id), id_text(user_id)),
        )
        return rowcount > 0

    async def delete_all_for_user(self, chat_id: int, user_id: int) -> int:
        return await self._db.execute(
            "DELETE FROM daftar_timer "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
            (id_text(chat_id), id_text(user_id)),
        )

    async def claim(self, timer_id: int, now_timestamp: str, next_waktu: str | None) -> bool:
        """Atomically take ownership of a due timer before delivering it.

        One-shot timers are marked done, repeating ones are moved to
        ``next_waktu``; both updates only match a row that is still pending and
        due. Returns ``False`` when another poll claimed it first, so a timer is
        never delivered twice.
        """
        if next_waktu is None:
            rowcount = await self._db.execute(
                "UPDATE daftar_timer SET done = 1 "
                "WHERE rowid = ? AND done = 0 AND waktu <= ?",
                (int(timer_id), now_timestamp),
            )
        else:
            rowcount = await self._db.execute(
                "UPDATE daftar_timer SET waktu = ?, done = 0 "
                "WHERE rowid = ? AND done = 0 AND waktu <= ?",
                (next_waktu, int(timer_id), now_timestamp),
            )
        return rowcount > 0

    async def schedule_repeat_below_limit(
        self,
        *,
        limit: int,
        waktu: str,
        chat_id: int,
        chat_type: str | None,
        user_id: int,
        user_name: str | None,
        pesan: str,
        repeat_seconds: int,
    ) -> int | None:
        """Insert a repeating timer only when the user owns fewer than ``limit``.

        The count and the insert run in one transaction: two concurrent
        ``/repeat`` commands cannot both pass the check and exceed the limit.
        Returns the new rowid, or ``None`` when the limit is reached.
        """
        async with self._db.transaction() as tx:
            active = await tx.scalar(
                "SELECT COUNT(*) FROM daftar_timer "
                "WHERE CAST(user_id AS TEXT) = ? AND CAST(chat_id AS TEXT) = ? "
                "AND done = 0 AND repeat_seconds > 0",
                (id_text(user_id), id_text(chat_id)),
            )
            if int(active or 0) >= limit:
                return None
            return await tx.insert(
                "INSERT INTO daftar_timer "
                "(waktu, chat_id, chat_type, user_id, user_name, pesan, done, sholat, kota, "
                "repeat_seconds) VALUES (?,?,?,?,?,?,0,'','',?)",
                (waktu, chat_id, chat_type, user_id, user_name, pesan, int(repeat_seconds)),
            )

    async def mark_done(self, timer_id: int) -> None:
        await self._db.execute("UPDATE daftar_timer SET done = 1 WHERE rowid = ?", (int(timer_id),))

    async def reschedule(self, timer_id: int, waktu: str) -> None:
        """Move a repeating timer's next due time."""
        await self._db.execute(
            "UPDATE daftar_timer SET waktu = ? WHERE rowid = ?", (waktu, int(timer_id))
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

    async def delete_for_member(self, chat_id: int, user_id: int, pesan: str) -> None:
        await self._db.execute(
            "DELETE FROM daftar_timer "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ? AND pesan = ?",
            (id_text(chat_id), id_text(user_id), pesan),
        )

    async def purge_done(self, before: str) -> int:
        """Delete completed one-shot timers whose due time is older than ``before``.

        ``claim()`` only flips ``done = 1``; without this sweep those rows stay in
        ``daftar_timer`` forever and every 1 s poll pays for them. Returns the
        number of rows removed.
        """
        return await self._db.execute(
            "DELETE FROM daftar_timer WHERE done = 1 AND waktu < ?",
            (before,),
        )
