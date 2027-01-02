"""Data access for per-chat member profiles: AFK, bio, /me and reputation."""
from __future__ import annotations

from .base import BaseRepository, id_text


class ProfileRepository(BaseRepository):
    """AFK, bio, ``me`` info and reputation records."""

    # ------------------------------------------------------------------ AFK
    async def get_afk(self, chat_id: int, user_id: int) -> tuple[str | None, str | None] | None:
        row = await self._db.fetch_one(
            "SELECT user_name, teks FROM afk "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
            (id_text(chat_id), id_text(user_id)),
        )
        return (row[0], row[1]) if row else None

    async def get_active_afk(self, chat_id: int, user_id: int) -> tuple[str, str, int] | None:
        row = await self._db.fetch_one(
            "SELECT teks, user_name, user_id FROM afk "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ? AND hapus = 0",
            (id_text(chat_id), id_text(user_id)),
        )
        return (row[0], row[1], int(row[2])) if row else None

    async def get_active_afk_by_username(
        self, chat_id: int, username: str
    ) -> tuple[str, str, int] | None:
        row = await self._db.fetch_one(
            "SELECT teks, user_name, user_id FROM afk "
            "WHERE CAST(chat_id AS TEXT) = ? AND user_name = ? AND hapus = 0",
            (id_text(chat_id), username),
        )
        return (row[0], row[1], int(row[2])) if row else None

    async def set_afk(
        self, chat_id: int, chat_type: str, user_id: int, user_name: str, teks: str
    ) -> None:
        existing = await self.get_afk(chat_id, user_id)
        if existing is None:
            await self._db.execute(
                "INSERT INTO afk (chat_id, chat_type, user_id, user_name, teks, hapus) "
                "VALUES (?,?,?,?,?,0)",
                (chat_id, chat_type, user_id, user_name, teks),
            )
        else:
            await self._db.execute(
                "UPDATE afk SET teks = ?, hapus = 0 "
                "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
                (teks, id_text(chat_id), id_text(user_id)),
            )

    async def clear_afk(self, chat_id: int, user_id: int) -> None:
        await self._db.execute(
            "UPDATE afk SET hapus = 1 "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
            (id_text(chat_id), id_text(user_id)),
        )

    # ------------------------------------------------------------------ bio
    async def get_bio(self, chat_id: int, user_id: int) -> str | None:
        row = await self._db.fetch_one(
            "SELECT teks FROM bio WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
            (id_text(chat_id), id_text(user_id)),
        )
        return row[0] if row else None

    async def set_bio(
        self, chat_id: int, chat_type: str, user_id: int, user_name: str | None, teks: str
    ) -> None:
        existing = await self.get_bio(chat_id, user_id)
        if existing is None:
            await self._db.execute(
                "INSERT INTO bio (chat_id, chat_type, user_id, user_name, teks) VALUES (?,?,?,?,?)",
                (chat_id, chat_type, user_id, user_name, teks),
            )
        else:
            await self._db.execute(
                "UPDATE bio SET teks = ? WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
                (teks, id_text(chat_id), id_text(user_id)),
            )

    # ------------------------------------------------------------------- me
    async def get_me(self, chat_id: int, user_id: int) -> tuple[str | None, str | None] | None:
        row = await self._db.fetch_one(
            "SELECT user_name, teks FROM me "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
            (id_text(chat_id), id_text(user_id)),
        )
        return (row[0], row[1]) if row else None

    async def set_me(
        self, chat_id: int, chat_type: str, user_id: int, user_name: str | None, teks: str
    ) -> None:
        existing = await self.get_me(chat_id, user_id)
        if existing is None:
            await self._db.execute(
                "INSERT INTO me (chat_id, chat_type, user_id, user_name, teks) VALUES (?,?,?,?,?)",
                (chat_id, chat_type, user_id, user_name, teks),
            )
        else:
            await self._db.execute(
                "UPDATE me SET teks = ? WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
                (teks, id_text(chat_id), id_text(user_id)),
            )

    # ------------------------------------------------------------- reputasi
    async def add_reputation(
        self,
        *,
        kind: str,
        tanggal: str,
        chat_id: int,
        chat_type: str,
        user_id: int,
        user_name: str | None,
        alasan: str,
        user_id_from: int,
        user_name_from: str | None,
        username: str | None = None,
    ) -> None:
        if kind not in {"good", "bad"}:
            raise ValueError("kind must be 'good' or 'bad'")
        column = "reputasi_good" if kind == "good" else "reputasi_bad"
        await self._db.execute(
            f"INSERT INTO reputasi (tanggal, chat_id, chat_type, user_id, user_name, {column}, "
            "alasan, user_id_from, user_name_from, username) VALUES (?,?,?,?,?,1,?,?,?,?)",
            (
                tanggal,
                chat_id,
                chat_type,
                user_id,
                user_name,
                alasan,
                user_id_from,
                user_name_from,
                username,
            ),
        )

    async def find_user_by_username(self, username: str) -> tuple[int, str | None] | None:
        """Find (user_id, stored display name) from reputation rows by username."""
        row = await self._db.fetch_one(
            "SELECT user_id, user_name FROM reputasi "
            "WHERE lower(username) = lower(?) OR lower(user_name) = lower(?) "
            "ORDER BY tanggal DESC LIMIT 1",
            (username, username),
        )
        if row is None or row[0] is None:
            return None
        try:
            return int(row[0]), row[1]
        except (TypeError, ValueError):
            return None

    async def reputation_global(self, user_id: int) -> tuple[int, int, int]:
        """Cross-group reputation totals: (good, bad, number of groups)."""
        row = await self._db.fetch_one(
            "SELECT COALESCE(SUM(reputasi_good), 0), COALESCE(SUM(reputasi_bad), 0), "
            "COUNT(DISTINCT chat_id) FROM reputasi WHERE CAST(user_id AS TEXT) = ?",
            (id_text(user_id),),
        )
        if row is None:
            return 0, 0, 0
        return int(row[0] or 0), int(row[1] or 0), int(row[2] or 0)

    async def latest_reviews(self, user_id: int, limit: int = 5) -> list[dict]:
        """Most recent DISTINCT reputation entries (alasan + giver + kind).

        Identical rows (same reason from the same giver with the same kind,
        ignoring case/whitespace and date) are collapsed to their newest
        occurrence before applying ``limit``.
        """
        fetch_limit = max(int(limit) * 20, 50)
        rows = await self._db.fetch_all(
            "SELECT alasan, user_name_from, reputasi_good, reputasi_bad, tanggal "
            "FROM reputasi "
            "WHERE CAST(user_id AS TEXT) = ? AND alasan IS NOT NULL AND trim(alasan) <> '' "
            "ORDER BY tanggal DESC, rowid DESC LIMIT ?",
            (id_text(user_id), fetch_limit),
        )
        reviews: list[dict] = []
        seen: set[tuple[str, str, str]] = set()
        for row in rows or []:
            alasan = str(row[0] or "").strip()
            giver = str(row[1] or "").strip()
            kind = "good" if int(row[2] or 0) > 0 else "bad"
            key = (" ".join(alasan.casefold().split()), giver.casefold(), kind)
            if key in seen:
                continue
            seen.add(key)
            reviews.append(
                {
                    "alasan": alasan,
                    "from": giver,
                    "kind": kind,
                    "tanggal": str(row[4] or "").strip(),
                }
            )
            if len(reviews) >= int(limit):
                break
        return reviews

    async def reputation_summary(self, chat_id: int, user_id: int) -> tuple[int, int]:
        row = await self._db.fetch_one(
            "SELECT SUM(reputasi_good), SUM(reputasi_bad) FROM reputasi "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(user_id AS TEXT) = ?",
            (id_text(chat_id), id_text(user_id)),
        )
        if row is None:
            return 0, 0
        return int(row[0] or 0), int(row[1] or 0)
