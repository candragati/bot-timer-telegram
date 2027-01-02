"""Chat setting use cases (``/setting``)."""
from __future__ import annotations

import calendar

from timerbot.domain.errors import ValidationError
from timerbot.domain.ports import SettingRepositoryPort

#: Accepted values per boolean feature.
VALID_VALUES: dict[str, tuple[str, ...]] = {
    "asl": ("ON", "OFF", "UMUR"),
    "spam": ("ON", "OFF"),
    "nsfw": ("ON", "OFF"),
    "youtube": ("ON", "OFF"),
    "reddit": ("ON", "OFF"),
    "ig": ("ON", "OFF"),
    "fb": ("ON", "OFF"),
    "tiktok": ("ON", "OFF"),
    "twitter": ("ON", "OFF"),
    "threads": ("ON", "OFF"),
}


class SettingsService:
    """Reads and writes the per-chat feature switches."""

    def __init__(self, settings: SettingRepositoryPort) -> None:
        self._settings = settings

    async def flag(self, chat_id: int, field: str) -> str | None:
        return await self._settings.get_flag(chat_id, field)

    async def all_flags(self, chat_id: int) -> dict[str, str | None]:
        """Every per-chat flag in a single query (``english_day`` included)."""
        return dict(await self._settings.get(chat_id) or {})

    async def is_on(self, chat_id: int, field: str) -> bool:
        return await self._settings.get_flag(chat_id, field) == "ON"

    async def feature_enabled(self, chat_id: int, field: str) -> bool:
        """Per-chat source switch: OFF by default (only ON enables)."""
        return (await self._settings.get_flag(chat_id, field)) == "ON"

    async def english_day(self, chat_id: int) -> str | None:
        return await self._settings.get_english_day(chat_id)

    async def set_flag(self, chat_id: int, chat_type: str, field: str, value: str) -> None:
        """Validate and store ``field=value``; raises :class:`ValidationError`."""
        if field not in VALID_VALUES:
            raise ValidationError(f"unknown setting: {field}")
        upper = value.upper()
        if upper not in VALID_VALUES[field]:
            raise ValidationError("pilih " + "|".join(VALID_VALUES[field]))
        await self._settings.upsert_field(chat_id, chat_type, field, upper)

    async def set_english_day(self, chat_id: int, chat_type: str, day_name: str) -> str:
        """Store the English-day weekday; returns its full name.

        Raises :class:`ValidationError` listing the accepted abbreviations.
        """
        days = list(calendar.day_abbr)
        try:
            index = days.index(day_name.title())
        except ValueError as exc:
            raise ValidationError(f"choose one from {days}") from exc
        await self._settings.upsert_field(chat_id, chat_type, "english_day", day_name.title())
        return calendar.day_name[index]

    async def clear_english_day(self, chat_id: int) -> None:
        await self._settings.clear_english_day(chat_id)
