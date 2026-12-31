"""Parsing of ``/set`` timer arguments.

Supported forms (identical to the legacy bot):

* ``<angka>[s|d|m|h|j]`` – relative delay (``s``/``d`` seconds, ``m`` minutes,
  ``h``/``j`` hours; a bare number means seconds).
* ``HH:MM:SS`` – today at that clock time.
* ``YYYY-MM-DD HH:MM:SS`` – that exact date and time.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Sequence

TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"
DATE_FORMAT = "%Y-%m-%d"

_DURATION_RE = re.compile(r"^([0-9]+)([a-zA-Z]*)$")
_UNIT_SECONDS: dict[str, int] = {"": 1, "s": 1, "d": 1, "m": 60, "h": 3600, "j": 3600}

CLOCK_PATTERN = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class InvalidUnitError(ValueError):
    """Raised when a duration token uses an unknown unit suffix."""


@dataclass(frozen=True)
class TimerSchedule:
    """Result of parsing ``/set`` arguments."""

    due_seconds: int
    message: str


def format_timestamp(moment: dt.datetime) -> str:
    """Format a datetime the way the ``daftar_timer.waktu`` column expects."""
    return moment.strftime(TIMESTAMP_FORMAT)


def duration_seconds(token: str) -> tuple[str, int | None]:
    """Classify a duration token.

    Returns ``("ok", seconds)``, ``("bad_unit", None)`` for a numeric token
    with an unknown suffix, or ``("not_duration", None)`` when the token is
    not a duration at all (e.g. a clock time or date).
    """
    match = _DURATION_RE.match(token)
    if not match:
        return "not_duration", None
    unit = match.group(2).lower()
    if unit not in _UNIT_SECONDS:
        return "bad_unit", None
    return "ok", int(match.group(1)) * _UNIT_SECONDS[unit]


def seconds_until_clock(args: Sequence[str], now: dt.datetime) -> int | None:
    """Seconds until ``HH:MM:SS`` today (``None`` when ``args[0]`` isn't a clock time)."""
    if not args or not CLOCK_PATTERN.match(args[0]):
        return None
    clock = args[0]
    if len(clock.split(":")) == 2:
        clock = f"{clock}:00"
    try:
        target = dt.datetime.strptime(f"{now:%Y-%m-%d} {clock}", TIMESTAMP_FORMAT)
    except ValueError:
        return None
    return int((target - now).total_seconds()) + 1


def seconds_until_datetime(args: Sequence[str], now: dt.datetime) -> int | None:
    """Seconds until ``YYYY-MM-DD HH:MM:SS`` (``None`` when unparseable)."""
    if len(args) < 2 or not DATE_PATTERN.match(args[0]) or not CLOCK_PATTERN.match(args[1]):
        return None
    clock = args[1]
    if len(clock.split(":")) == 2:
        clock = f"{clock}:00"
    try:
        target = dt.datetime.strptime(f"{args[0]} {clock}", TIMESTAMP_FORMAT)
    except ValueError:
        return None
    return int((target - now).total_seconds()) + 1


def parse_interval(token: str) -> int:
    """Parse a ``/repeat`` interval: a duration token (``5m``) or ``HH:MM[:SS]``.

    Raises :class:`ValueError` for anything else (including unknown units).
    """
    status, seconds = duration_seconds(token)
    if status == "ok" and seconds is not None:
        return seconds
    if CLOCK_PATTERN.match(token):
        parts = [int(part) for part in token.split(":")]
        if len(parts) == 2:
            hours, minutes, secs = parts[0], parts[1], 0
        else:
            hours, minutes, secs = parts[0], parts[1], parts[2]
        return hours * 3600 + minutes * 60 + secs
    raise ValueError(f"cannot parse interval: {token!r}")


def format_duration(seconds: int) -> str:
    """Render a repeat interval for humans (``5s``, ``2m``, ``1h30m``)."""
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    minutes, sec = divmod(seconds, 60)
    if sec:
        return f"{minutes}m{sec}s"
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h" if minutes == 0 else f"{hours}h{minutes}m"


def parse_schedule(args: Sequence[str], now: dt.datetime) -> TimerSchedule:
    """Resolve ``/set`` arguments into a delay + message.

    Raises :class:`InvalidUnitError` for an unknown unit suffix and
    :class:`ValueError` when the time specification cannot be parsed.
    """
    if not args:
        raise ValueError("no arguments")
    status, seconds = duration_seconds(args[0])
    if status == "ok" and seconds is not None:
        return TimerSchedule(due_seconds=seconds, message=" ".join(args[1:]))
    if status == "bad_unit":
        raise InvalidUnitError(args[0])
    due = seconds_until_clock(args, now)
    if due is not None:
        return TimerSchedule(due_seconds=due, message=" ".join(args[1:]))
    due = seconds_until_datetime(args, now)
    if due is not None:
        return TimerSchedule(due_seconds=due, message=" ".join(args[2:]))
    raise ValueError(f"cannot parse time specification: {list(args)!r}")
