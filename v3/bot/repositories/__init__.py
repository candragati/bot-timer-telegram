"""Repository classes grouped per domain table."""
from __future__ import annotations

from dataclasses import dataclass

from ..db import Database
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
    "BlacklistRepository",
    "CoronaRepository",
    "MediaRepository",
    "MemberRepository",
    "ProfileRepository",
    "QuoteRepository",
    "RekamRepository",
    "Repositories",
    "SettingRepository",
    "TimerRepository",
]


@dataclass(frozen=True)
class Repositories:
    """Bundle of every repository, injected into handlers via the runtime."""

    timers: TimerRepository
    settings: SettingRepository
    blacklist: BlacklistRepository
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
            members=MemberRepository(db),
            profiles=ProfileRepository(db),
            quotes=QuoteRepository(db),
            media=MediaRepository(db),
            rekam=RekamRepository(db),
            corona=CoronaRepository(db),
        )
