"""Chat recording use cases (``/baca``, ``/tulis``, ``/judul`` and capture)."""
from __future__ import annotations

import datetime
from dataclasses import dataclass

from timerbot.domain.models import RecordingEntry, RecordingSession
from timerbot.domain.ports import PdfRendererPort, RekamRepositoryPort


@dataclass(frozen=True)
class StartResult:
    status: str  # "already_active" | "started"
    nomor: int = 0


@dataclass(frozen=True)
class FinishResult:
    status: str  # "no_session" | "invalid_bookmark" | "done"
    pdf_path: object | None = None
    nomor: int = 0


class RecordingService:
    """Business rules of the ``/baca`` .. ``/tulis`` recording session."""

    def __init__(self, rekam: RekamRepositoryPort, pdf: PdfRendererPort) -> None:
        self._rekam = rekam
        self._pdf = pdf

    async def active(self, chat_id: int) -> RecordingSession | None:
        row = await self._rekam.active(chat_id)
        if row is None:
            return None
        return RecordingSession(
            nomor=int(row[0]),
            chat_id=int(row[2]),
            baca_message_id=int(row[6] or 0),
            judul=str(row[5] or ""),
            author=str(row[9] or ""),
        )

    async def has_active(self, chat_id: int) -> bool:
        return await self._rekam.has_active(chat_id)

    async def start(
        self, *, chat_id: int, chat_type: str, chat_title: str, baca_message_id: int
    ) -> StartResult:
        if await self._rekam.has_active(chat_id):
            return StartResult(status="already_active")
        nomor = await self._rekam.count(chat_id) + 1
        await self._rekam.start(
            nomor=nomor,
            waktu=str(datetime.date.today()),
            chat_id=chat_id,
            chat_type=chat_type,
            chat_title=chat_title,
            baca=baca_message_id,
        )
        return StartResult(status="started", nomor=nomor)

    async def finish(self, chat_id: int, tulis_message_id: int) -> FinishResult:
        active = await self._rekam.active(chat_id)
        if active is None:
            return FinishResult(status="no_session")
        nomor, baca_id = int(active[0]), int(active[6] or 0)
        if baca_id > tulis_message_id:
            return FinishResult(status="invalid_bookmark", nomor=nomor)
        try:
            pdf_path = await self._pdf.build_rekam_pdf(chat_id)
        except Exception:
            await self._rekam.update_bookmark(nomor, chat_id, tulis_message_id, 0)
            raise
        await self._rekam.update_bookmark(nomor, chat_id, tulis_message_id, 1)
        return FinishResult(status="done", pdf_path=pdf_path, nomor=nomor)

    async def capture(self, chat_id: int, message_id: int, entry: RecordingEntry) -> None:
        """Append or update one captured message in the active session."""
        active = await self._rekam.active(chat_id)
        if active is None:
            return
        nomor = int(active[0])
        if await self._rekam.log_exists(nomor, chat_id, message_id):
            await self._rekam.update_log_text(nomor, chat_id, message_id, entry.message_chat)
            return
        await self._rekam.add_log(
            nomor=nomor,
            waktu=entry.waktu,
            chat_id=chat_id,
            user_id=entry.user_id,
            username=entry.username,
            nama=entry.nama,
            message_chat=entry.message_chat,
            message_media=entry.message_media,
            message_id=entry.message_id,
            reply_to=entry.reply_to,
            image_size=entry.image_size,
            forward_username=entry.forward_username,
            forward_name=entry.forward_name,
        )

    async def set_title(self, chat_id: int, judul: str, author: str, author_id: int) -> bool:
        active = await self._rekam.active(chat_id)
        if active is None:
            return False
        await self._rekam.set_title(int(active[0]), chat_id, judul, author, author_id)
        return True
