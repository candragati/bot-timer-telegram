"""Data access for the chat reader/writer feature (``rekam`` tables)."""
from __future__ import annotations

from .base import BaseRepository, id_text


class RekamRepository(BaseRepository):
    """Recording sessions (``rekam``) and their captured messages (``rekam_log``)."""

    async def count(self, chat_id: int) -> int:
        value = await self._db.scalar(
            "SELECT COUNT(*) FROM rekam WHERE CAST(chat_id AS TEXT) = ?",
            (id_text(chat_id),),
        )
        return int(value or 0)

    async def active(self, chat_id: int) -> tuple | None:
        """The in-progress session row, if any."""
        return await self._db.fetch_one(
            "SELECT nomor, waktu, chat_id, chat_type, chat_title, judul, baca, tulis, done, "
            "author, author_id FROM rekam "
            "WHERE CAST(chat_id AS TEXT) = ? AND done = 0",
            (id_text(chat_id),),
        )

    async def has_active(self, chat_id: int) -> bool:
        return await self.active(chat_id) is not None

    async def start(
        self,
        *,
        nomor: int,
        waktu: str,
        chat_id: int,
        chat_type: str,
        chat_title: str | None,
        baca: int,
    ) -> None:
        await self._db.execute(
            "INSERT INTO rekam (nomor, waktu, chat_id, chat_type, chat_title, judul, baca, "
            "tulis, done) VALUES (?,?,?,?,?,?,?,?,?)",
            (nomor, waktu, chat_id, chat_type, chat_title, 0, baca, 0, 0),
        )

    async def update_bookmark(self, nomor: int, chat_id: int, tulis: int, done: int) -> None:
        await self._db.execute(
            "UPDATE rekam SET tulis = ?, done = ? WHERE CAST(nomor AS TEXT) = ? AND CAST(chat_id AS TEXT) = ?",
            (tulis, done, id_text(nomor), id_text(chat_id)),
        )

    async def set_title(self, nomor: int, chat_id: int, judul: str, author: str, author_id: int) -> None:
        await self._db.execute(
            "UPDATE rekam SET judul = ?, author = ?, author_id = ? "
            "WHERE CAST(nomor AS TEXT) = ? AND CAST(chat_id AS TEXT) = ?",
            (judul, author, author_id, id_text(nomor), id_text(chat_id)),
        )

    async def pdf_source(self, chat_id: int) -> tuple | None:
        """Data for the PDF header: (nomor, waktu, judul, author, chat_title)."""
        return await self._db.fetch_one(
            "SELECT nomor, waktu, judul, author, chat_title FROM rekam "
            "WHERE CAST(chat_id AS TEXT) = ? AND done = 0",
            (id_text(chat_id),),
        )

    async def log_exists(self, nomor: int, chat_id: int, message_id: int) -> bool:
        row = await self._db.fetch_one(
            "SELECT message_id FROM rekam_log "
            "WHERE CAST(nomor AS TEXT) = ? AND CAST(chat_id AS TEXT) = ? "
            "AND CAST(message_id AS TEXT) = ?",
            (id_text(nomor), id_text(chat_id), id_text(message_id)),
        )
        return row is not None

    async def add_log(
        self,
        *,
        nomor: int,
        waktu: object,
        chat_id: int,
        user_id: int,
        username: str | None,
        nama: str | None,
        message_chat: str | None,
        message_media: str,
        message_id: int,
        reply_to: int,
        image_size: str,
        forward_username: str | None = None,
        forward_name: str | None = None,
    ) -> None:
        await self._db.execute(
            "INSERT INTO rekam_log (nomor, waktu, chat_id, user_id, username, nama, message_chat, "
            "message_media, message_id, reply_to, edited, image_size, forward_username, "
            "forward_name) VALUES (?,?,?,?,?,?,?,?,?,?,0,?,?,?)",
            (
                nomor,
                waktu,
                chat_id,
                user_id,
                username,
                nama,
                message_chat,
                message_media,
                message_id,
                reply_to,
                image_size,
                forward_username,
                forward_name,
            ),
        )

    async def update_log_text(
        self, nomor: int, chat_id: int, message_id: int, message_chat: str | None
    ) -> None:
        await self._db.execute(
            "UPDATE rekam_log SET message_chat = ?, edited = 1 "
            "WHERE CAST(nomor AS TEXT) = ? AND CAST(chat_id AS TEXT) = ? "
            "AND CAST(message_id AS TEXT) = ?",
            (message_chat, id_text(nomor), id_text(chat_id), id_text(message_id)),
        )

    async def log_rows(self, nomor: int | str, chat_id: int) -> list[tuple]:
        """Rows used to render the PDF body."""
        return await self._db.fetch_all(
            "SELECT waktu, nama, message_chat, message_media, message_id, reply_to, username, "
            "forward_username, forward_name, image_size FROM rekam_log "
            "WHERE CAST(nomor AS TEXT) = ? AND CAST(chat_id AS TEXT) = ?",
            (id_text(nomor), id_text(chat_id)),
        )

    async def log_by_message(
        self, nomor: int | str, chat_id: int, message_id: int | str
    ) -> tuple | None:
        return await self._db.fetch_one(
            "SELECT waktu, nama, message_chat FROM rekam_log "
            "WHERE CAST(nomor AS TEXT) = ? AND CAST(chat_id AS TEXT) = ? "
            "AND CAST(message_id AS TEXT) = ?",
            (id_text(nomor), id_text(chat_id), id_text(message_id)),
        )
