"""Data access for the saved-media catalogue (``media`` table)."""
from __future__ import annotations

from .base import BaseRepository, id_text


class MediaRepository(BaseRepository):
    """Media file ids saved by keyword per chat."""

    async def keyword_exists(self, chat_id: int, keyword: str) -> bool:
        row = await self._db.fetch_one(
            "SELECT media_keyword FROM media "
            "WHERE CAST(chat_id AS TEXT) = ? AND media_keyword = ?",
            (id_text(chat_id), keyword),
        )
        return row is not None

    async def next_number(self, chat_id: int) -> int:
        count = await self._db.scalar(
            "SELECT COUNT(*) FROM media WHERE CAST(chat_id AS TEXT) = ?",
            (id_text(chat_id),),
        )
        return int(count or 0) + 1

    async def add(
        self,
        *,
        nomor: int,
        waktu: str,
        chat_id: int,
        chat_type: str,
        media_tipe: str,
        media_keyword: str,
        media_id: str,
        thumb_id: str,
        image_size: str,
    ) -> None:
        await self._db.execute(
            "INSERT INTO media (nomor, waktu, chat_id, chat_type, media_tipe, media_keyword, "
            "media_id, thumb_id, image_size) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                nomor,
                waktu,
                chat_id,
                chat_type,
                media_tipe,
                media_keyword,
                media_id,
                thumb_id,
                image_size,
            ),
        )

    async def get_by_keyword(self, chat_id: int, keyword: str) -> tuple | None:
        return await self._db.fetch_one(
            "SELECT media_tipe, media_id FROM media "
            "WHERE CAST(chat_id AS TEXT) = ? AND media_keyword = ?",
            (id_text(chat_id), keyword),
        )

    async def get_by_number(self, chat_id: int, nomor: int | str) -> tuple | None:
        return await self._db.fetch_one(
            "SELECT media_tipe, media_id, media_keyword FROM media "
            "WHERE CAST(chat_id AS TEXT) = ? AND CAST(nomor AS TEXT) = ?",
            (id_text(chat_id), id_text(nomor)),
        )

    async def numbers(self, chat_id: int) -> list[int]:
        rows = await self._db.fetch_all(
            "SELECT nomor FROM media WHERE CAST(chat_id AS TEXT) = ?",
            (id_text(chat_id),),
        )
        return [int(row[0]) for row in rows]

    async def listing(self, chat_id: int) -> list[tuple]:
        """Rows used by the media PDF export."""
        return await self._db.fetch_all(
            "SELECT nomor, waktu, media_tipe, media_keyword, thumb_id, image_size FROM media "
            "WHERE CAST(chat_id AS TEXT) = ?",
            (id_text(chat_id),),
        )

    async def download_rows(self, chat_id: int) -> list[tuple]:
        """Rows used by ``/xmedia``: (nomor, waktu, tipe, keyword, media_id, thumb_id)."""
        return await self._db.fetch_all(
            "SELECT nomor, waktu, media_tipe, media_keyword, media_id, thumb_id FROM media "
            "WHERE CAST(chat_id AS TEXT) = ?",
            (id_text(chat_id),),
        )

    async def without_image_size(self, chat_id: int) -> list[tuple]:
        """Legacy umedia lookup: (media_id, media_keyword, media_tipe)."""
        return await self._db.fetch_all(
            "SELECT media_id, media_keyword, media_tipe FROM media "
            "WHERE CAST(chat_id AS TEXT) = ? AND image_size IS NULL",
            (id_text(chat_id),),
        )

    async def update_by_keyword(
        self, media_keyword: str, media_id: str, thumb_id: str, image_size: str
    ) -> None:
        await self._db.execute(
            "UPDATE media SET thumb_id = ?, image_size = ?, media_id = ? WHERE media_keyword = ?",
            (thumb_id, image_size, media_id, media_keyword),
        )
