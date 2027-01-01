"""SQLite repository implementations of the domain ports."""
from __future__ import annotations

from dataclasses import dataclass

from timerbot.infrastructure.database import Database

from .base import BaseRepository, id_text
from .bot_config import YOUTUBE_COOKIES_KEY, BotConfigRepository
from .corona import CoronaRepository
from .media import MediaRepository
from .members import MemberRepository
from .profiles import ProfileRepository
from .quotes import QuoteRepository
from .rekam import RekamRepository
from .settings import BlacklistRepository, SettingRepository
from .timers import TimerRepository

__all__ = [
    "BaseRepository",
    "Repositories",
    "BotConfigRepository",
    "YOUTUBE_COOKIES_KEY",
    "BlacklistRepository",
    "CoronaRepository",
    "MediaRepository",
    "MemberRepository",
    "ProfileRepository",
    "QuoteRepository",
    "RekamRepository",
    "SettingRepository",
    "TimerRepository",
    "id_text",
]


@dataclass(frozen=True)
class Repositories:
    """Infrastructure bundle wiring one repository object per table group."""

    timers: TimerRepository
    settings: SettingRepository
    blacklist: BlacklistRepository
    bot_config: BotConfigRepository
    members: MemberRepository
    profiles: ProfileRepository
    quotes: QuoteRepository
    media: MediaRepository
    rekam: RekamRepository
    corona: CoronaRepository

    @classmethod
    def build(cls, db: Database) -> "Repositories":
        return cls(
            timers=TimerRepository(db),
            settings=SettingRepository(db),
            blacklist=BlacklistRepository(db),
            bot_config=BotConfigRepository(db),
            members=MemberRepository(db),
            profiles=ProfileRepository(db),
            quotes=QuoteRepository(db),
            media=MediaRepository(db),
            rekam=RekamRepository(db),
            corona=CoronaRepository(db),
        )
