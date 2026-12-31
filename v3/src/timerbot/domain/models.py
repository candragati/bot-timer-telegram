"""Pure domain models shared by the application and infrastructure layers."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Timer:
    """A row of the ``daftar_timer`` table.

    ``id`` is the SQLite ``rowid``; it is the stable handle shown to users in
    ``/agenda`` and accepted by ``/hapus``.
    """

    id: int
    waktu: str
    chat_id: int
    user_id: int
    user_name: str
    pesan: str
    sholat: str = ""
    kota: str = ""
    done: bool = False
    repeat_seconds: int = 0

    @property
    def is_repeating(self) -> bool:
        """True when the timer reschedules itself after firing."""
        return self.repeat_seconds > 0

    @property
    def is_prayer(self) -> bool:
        """True for sholat / tahajud reminders."""
        return bool(self.sholat)

    @property
    def is_ban(self) -> bool:
        """True for the ASL ``banned <user_id>`` countdown timers."""
        return not self.sholat and self.pesan.startswith("banned ")

    @property
    def ban_target_id(self) -> int | None:
        """User id embedded in a ``banned <id>`` timer, if any."""
        if not self.is_ban:
            return None
        parts = self.pesan.split()
        if len(parts) < 2:
            return None
        try:
            return int(parts[1])
        except ValueError:
            return None


@dataclass(frozen=True)
class AgendaEntry:
    """One ``/agenda`` line: the timer plus whether its due time has passed."""

    timer: Timer
    overdue: bool


@dataclass(frozen=True)
class MediaDescriptor:
    """How a Telegram message's media is stored in the ``media`` table."""

    file_id: str
    media_type: str
    thumb_id: str
    image_size: str


@dataclass(frozen=True)
class MediaEntry:
    """A saved media row looked up by keyword or number."""

    media_type: str
    media_id: str
    keyword: str = ""


@dataclass(frozen=True)
class QuoteRecord:
    """A stored quote as returned by the quote repository."""

    quote: str
    user_id: int
    nomor: int
    user_name: str
    hidden: bool


@dataclass(frozen=True)
class RecordingSession:
    """An in-progress ``/baca`` .. ``/tulis`` session."""

    nomor: int
    chat_id: int
    baca_message_id: int
    judul: str = ""
    author: str = ""


@dataclass(frozen=True)
class RecordingEntry:
    """A single captured chat message for the recording PDF."""

    waktu: str
    user_id: int
    username: str | None
    nama: str | None
    message_chat: str | None
    message_media: str
    message_id: int
    reply_to: int
    image_size: str
    forward_username: str | None = None
    forward_name: str | None = None


@dataclass(frozen=True)
class City:
    """A prayer-time API city entry."""

    city_id: str
    name: str
