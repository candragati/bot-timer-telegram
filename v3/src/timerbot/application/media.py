"""Saved-media use cases (``/media`` family)."""
from __future__ import annotations

import random

from timerbot.domain.models import MediaDescriptor, MediaEntry
from timerbot.domain.ports import MediaRepositoryPort, RekamRepositoryPort


class MediaService:
    """Stores and retrieves the per-chat media catalogue."""

    def __init__(self, media: MediaRepositoryPort, rekam: RekamRepositoryPort) -> None:
        self._media = media
        self._rekam = rekam

    async def is_recording(self, chat_id: int) -> bool:
        """``/media`` is disabled while a ``/baca`` session is active."""
        return await self._rekam.has_active(chat_id)

    async def save(
        self,
        *,
        chat_id: int,
        chat_type: str,
        waktu: str,
        descriptor: MediaDescriptor,
        keyword: str,
    ) -> bool:
        """Save media under ``keyword``; returns ``False`` when it already exists."""
        if await self._media.keyword_exists(chat_id, keyword):
            return False
        nomor = await self._media.next_number(chat_id)
        await self._media.add(
            nomor=nomor,
            waktu=waktu,
            chat_id=chat_id,
            chat_type=chat_type,
            media_tipe=descriptor.media_type,
            media_keyword=keyword,
            media_id=descriptor.file_id,
            thumb_id=descriptor.thumb_id,
            image_size=descriptor.image_size,
        )
        return True

    async def lookup(self, chat_id: int, keyword: str) -> MediaEntry | None:
        row = await self._media.get_by_keyword(chat_id, keyword)
        if row is None:
            return None
        return MediaEntry(media_type=str(row[0]), media_id=str(row[1]), keyword=keyword)

    async def random_entry(self, chat_id: int) -> MediaEntry | None:
        numbers = await self._media.numbers(chat_id)
        if not numbers:
            return None
        chosen = str(random.choice(numbers))
        row = await self._media.get_by_number(chat_id, chosen)
        if row is None:
            return None
        return MediaEntry(media_type=str(row[0]), media_id=str(row[1]), keyword=str(row[2]))

    async def download_rows(self, chat_id: int) -> list[tuple]:
        return await self._media.download_rows(chat_id)

    async def update_by_keyword(
        self, keyword: str, media_id: str, thumb_id: str, image_size: str
    ) -> None:
        await self._media.update_by_keyword(keyword, media_id, thumb_id, image_size)

    async def rows_without_image_size(self, chat_id: int) -> list[tuple]:
        return await self._media.without_image_size(chat_id)
