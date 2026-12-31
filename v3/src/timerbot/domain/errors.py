"""Domain errors raised by application services.

Handlers catch these and render a localised message (see ``domain.kamus``);
infrastructure code translates library errors into them.
"""
from __future__ import annotations


class DomainError(Exception):
    """Base class for expected, user-facing failures."""


class ValidationError(DomainError):
    """An argument supplied by the user is invalid."""


class InvalidDelayError(ValidationError):
    """``/set`` delay is zero or negative."""


class InvalidRepeatIntervalError(ValidationError):
    """``/repeat`` interval is below the allowed minimum."""


class InvalidRepeatMessageError(ValidationError):
    """``/repeat`` was called without a message body."""


class RepeatLimitError(DomainError):
    """The user already has the maximum number of active repeating timers."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"maximum active repeating timers reached ({limit})")
        self.limit = limit


class TimerNotFoundError(DomainError):
    """No timer with that id exists for this chat and user."""


class PdfError(DomainError):
    """Raised when a PDF cannot be produced (e.g. no data to render)."""


class NsfwUnavailableError(DomainError):
    """Raised when the optional ``nudenet`` dependency is not installed."""
