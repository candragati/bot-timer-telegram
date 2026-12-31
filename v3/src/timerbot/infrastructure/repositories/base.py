"""Shared repository utilities."""
from __future__ import annotations

from timerbot.infrastructure.database import Database


def id_text(value: object) -> str:
    """Normalise chat/user ids to text for affinity-safe comparisons.

    Legacy tables stored ids either as INTEGER or TEXT depending on the code
    path; comparing ``CAST(column AS TEXT) = ?`` matches both layouts.
    """
    return str(value)


class BaseRepository:
    """Base class holding the database handle."""

    def __init__(self, db: Database) -> None:
        self._db = db

    @property
    def db(self) -> Database:
        return self._db
