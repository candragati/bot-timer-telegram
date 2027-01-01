"""Timer use cases: schedule, repeat, list, cancel and deliver timers.

All persistence goes through :class:`TimerRepositoryPort`; delivery talks to
Telegram through :class:`MessengerPort`. Handlers call these services and only
render the results.
"""
from __future__ import annotations

import datetime
from dataclasses import replace

from timerbot.domain.errors import (
    InvalidDelayError,
    InvalidRepeatIntervalError,
    InvalidRepeatMessageError,
    RepeatLimitError,
)
from timerbot.domain.kamus import kamus
from timerbot.domain.models import AgendaEntry, Timer
from timerbot.domain.ports import (
    MemberRepositoryPort,
    MessengerPort,
    TimerRepositoryPort,
)
from timerbot.domain.timeparse import format_timestamp

#: Smallest accepted interval for ``/repeat`` (seconds).
MIN_REPEAT_SECONDS = 5
#: Maximum number of pending repeating timers a user may own per chat.
MAX_REPEATS_PER_USER = 10

BANHAMMER_STICKER = "CAADBQADSQ4AAs_rwQcgxkK2JzKWwhYE"
BAN_FAILED_STICKER = "CAACAgUAAxkBAAIVY18FFska2MmU5E4nPNco6m0RTRQhAALaAAM_5Bom20PZpUJeLM8aBA"


class TimerService:
    """Scheduling and ownership-preserving management of ``daftar_timer``."""

    def __init__(self, timers: TimerRepositoryPort) -> None:
        self._timers = timers

    async def schedule(
        self,
        *,
        chat_id: int,
        chat_type: str | None,
        user_id: int,
        user_name: str | None,
        due_seconds: int,
        pesan: str,
        now: datetime.datetime | None = None,
    ) -> Timer:
        """Schedule a one-shot timer ``due_seconds`` from now."""
        if due_seconds <= 0:
            raise InvalidDelayError("delay must be positive")
        moment = now or datetime.datetime.now()
        waktu = format_timestamp(moment + datetime.timedelta(seconds=due_seconds))
        return await self.schedule_at(
            waktu=waktu,
            chat_id=chat_id,
            chat_type=chat_type,
            user_id=user_id,
            user_name=user_name,
            pesan=pesan,
        )

    async def schedule_at(
        self,
        *,
        waktu: str,
        chat_id: int,
        chat_type: str | None,
        user_id: int,
        user_name: str | None,
        pesan: str,
        sholat: str = "",
        kota: str = "",
        repeat_seconds: int = 0,
    ) -> Timer:
        """Insert a timer due at an explicit timestamp (used by prayer schedules)."""
        timer_id = await self._timers.schedule(
            waktu=waktu,
            chat_id=chat_id,
            chat_type=chat_type,
            user_id=user_id,
            user_name=user_name,
            pesan=pesan,
            sholat=sholat,
            kota=kota,
            repeat_seconds=repeat_seconds,
        )
        return Timer(
            id=timer_id,
            waktu=waktu,
            chat_id=chat_id,
            user_id=user_id,
            user_name=user_name or "",
            pesan=pesan,
            sholat=sholat,
            kota=kota,
            repeat_seconds=repeat_seconds,
        )

    async def schedule_repeat(
        self,
        *,
        chat_id: int,
        chat_type: str | None,
        user_id: int,
        user_name: str | None,
        interval_seconds: int,
        pesan: str,
        now: datetime.datetime | None = None,
    ) -> Timer:
        """Schedule a timer that fires every ``interval_seconds`` forever.

        Raises :class:`InvalidRepeatIntervalError` below
        :data:`MIN_REPEAT_SECONDS`, :class:`InvalidRepeatMessageError` for an
        empty message and :class:`RepeatLimitError` when the user already owns
        :data:`MAX_REPEATS_PER_USER` active repeating timers in this chat.
        """
        if interval_seconds < MIN_REPEAT_SECONDS:
            raise InvalidRepeatIntervalError(
                f"repeat interval must be >= {MIN_REPEAT_SECONDS} seconds"
            )
        if not pesan.strip():
            raise InvalidRepeatMessageError("repeat needs a message")
        moment = now or datetime.datetime.now()
        waktu = format_timestamp(moment + datetime.timedelta(seconds=interval_seconds))
        # The count and the insert happen in one transaction inside the
        # repository, so two concurrent /repeat cannot exceed the limit.
        timer_id = await self._timers.schedule_repeat_below_limit(
            limit=MAX_REPEATS_PER_USER,
            waktu=waktu,
            chat_id=chat_id,
            chat_type=chat_type,
            user_id=user_id,
            user_name=user_name,
            pesan=pesan,
            repeat_seconds=interval_seconds,
        )
        if timer_id is None:
            raise RepeatLimitError(MAX_REPEATS_PER_USER)
        return Timer(
            id=timer_id,
            waktu=waktu,
            chat_id=chat_id,
            user_id=user_id,
            user_name=user_name or "",
            pesan=pesan,
            repeat_seconds=interval_seconds,
        )

    async def agenda(
        self, chat_id: int, user_id: int, *, now: datetime.datetime | None = None
    ) -> list[AgendaEntry]:
        """Return the user's pending timers; overdue one-shots are marked done."""
        now_text = format_timestamp(now or datetime.datetime.now())
        entries: list[AgendaEntry] = []
        for timer in await self._timers.pending_for_user(chat_id, user_id):
            overdue = now_text > timer.waktu
            if overdue and not timer.is_repeating:
                await self._timers.mark_done(timer.id)
            entries.append(AgendaEntry(timer=timer, overdue=overdue))
        return entries

    async def pending_count(self, chat_id: int, user_id: int) -> int:
        return await self._timers.count_pending_for_user(chat_id, user_id)

    async def open_timer(self, chat_id: int, user_id: int) -> tuple[str, int] | None:
        """Earliest pending timer ``(waktu, done)`` of the user, if any."""
        return await self._timers.open_timer(chat_id, user_id)

    async def reschedule_open_timers(self, chat_id: int, user_id: int, waktu: str) -> None:
        """Move every pending timer of the user to ``waktu`` (ASL retry)."""
        await self._timers.reschedule_open_timers(chat_id, user_id, waktu)

    async def cancel_ban_timer(self, chat_id: int, user_id: int) -> None:
        """Cancel the ASL countdown timer owned by ``user_id`` in ``chat_id``."""
        await self._timers.delete_for_member(chat_id, user_id, "banned %s" % user_id)

    async def has_prayer_schedule(self, kota: str, tanggal: str, chat_id: int) -> bool:
        """True when prayer reminders for ``kota`` were already scheduled today."""
        return await self._timers.has_sholat_schedule(kota, tanggal, chat_id)

    async def cancel(self, chat_id: int, user_id: int, timer_id: int) -> bool:
        """Delete one of the caller's timers (pending, done or repeating).

        Returns ``False`` when the id does not exist for this chat + user.
        """
        return await self._timers.delete(timer_id, chat_id, user_id)

    async def cancel_all(self, chat_id: int, user_id: int) -> int:
        """Delete every timer owned by the caller in this chat."""
        return await self._timers.delete_all_for_user(chat_id, user_id)

    async def due(self, now: datetime.datetime) -> list[Timer]:
        return await self._timers.due_timers(format_timestamp(now))

    async def claim(self, timer_id: int, now_timestamp: str, next_waktu: str | None) -> bool:
        """Atomically claim a due timer (see :meth:`TimerRepositoryPort.claim`)."""
        return await self._timers.claim(timer_id, now_timestamp, next_waktu)

    async def complete(self, timer: Timer, now: datetime.datetime) -> Timer | None:
        """Finish a delivered timer: repeating timers are rescheduled.

        Returns the updated timer when it repeats again, otherwise ``None``.
        """
        if timer.is_repeating:
            next_waktu = format_timestamp(now + datetime.timedelta(seconds=timer.repeat_seconds))
            await self._timers.reschedule(timer.id, next_waktu)
            return replace(timer, waktu=next_waktu)
        await self._timers.mark_done(timer.id)
        return None

    async def purge_done(self, now: datetime.datetime, retain_days: int) -> int:
        """Delete ``done = 1`` rows older than ``retain_days``.

        ``claim()`` leaves finished one-shot timers in ``daftar_timer``; the daily
        cleanup job trims them so the 1 s poll stays cheap. A non-positive
        ``retain_days`` disables the sweep and returns 0.
        """
        if retain_days <= 0:
            return 0
        cutoff = format_timestamp(now - datetime.timedelta(days=retain_days))
        return await self._timers.purge_done(cutoff)


class TimerDeliveryService:
    """Turns a due :class:`Timer` into a Telegram message and advances it."""

    def __init__(
        self,
        timers: TimerService,
        members: MemberRepositoryPort,
        messenger: MessengerPort,
    ) -> None:
        self._timers = timers
        self._members = members
        self._messenger = messenger

    async def deliver(self, timer: Timer, now: datetime.datetime) -> Timer | None:
        """Deliver one due timer row (prayer reminder, ban, or plain message).

        The row is claimed atomically *before* sending, so a slow send (or a
        second bot instance) can never deliver the same timer twice. Returns
        the rescheduled timer for repeats, ``None`` for one-shots or when the
        row was already claimed.
        """
        next_waktu = (
            format_timestamp(now + datetime.timedelta(seconds=timer.repeat_seconds))
            if timer.is_repeating
            else None
        )
        if not await self._timers.claim(timer.id, format_timestamp(now), next_waktu):
            return None
        text = await self._build_text(timer, now)
        try:
            await self._messenger.send_message(timer.chat_id, text, parse_mode="Markdown")
        except Exception:
            await self._messenger.send_message(timer.chat_id, text)
        return replace(timer, waktu=next_waktu) if next_waktu is not None else None

    async def _build_text(self, timer: Timer, now: datetime.datetime) -> str:
        if len(timer.sholat) > 1:
            return self._prayer_text(timer, now)
        if timer.is_ban:
            return await self._ban(timer)
        return "%s - [%s](tg://user?id=%s)" % (timer.pesan, timer.user_name, timer.user_id)

    def _prayer_text(self, timer: Timer, now: datetime.datetime) -> str:
        kata = ""
        if timer.pesan == "sholat":
            kata = "\n\n%s" % kamus("sholat_footnote")
        if now.strftime("%a") == "Sun":
            sholat_waktu = "time" if timer.pesan == "waktu" else "prayer"
            sholat_name = "sunrise" if timer.sholat == "terbit" else timer.sholat
            return kamus("sholat_teks") % (
                sholat_name, sholat_waktu, timer.kota, timer.user_name, kata
            )
        return kamus("sholat_teks") % (
            timer.pesan, timer.sholat, timer.kota, timer.user_name, kata
        )

    async def _ban(self, timer: Timer) -> str:
        target = timer.ban_target_id
        try:
            if target is None:
                raise ValueError("banned timer without user id")
            await self._messenger.send_sticker(timer.chat_id, BANHAMMER_STICKER)
            await self._messenger.ban_member(timer.chat_id, target)
            return "banned [%s](tg://user?id=%s)" % (timer.user_name, target)
        except Exception:
            await self._messenger.send_sticker(timer.chat_id, BAN_FAILED_STICKER)
            await self._members.reset_verification(timer.chat_id, timer.user_id)
            return "ane gagal %s - [%s](tg://user?id=%s)" % (
                timer.pesan, timer.user_name, timer.user_id
            )
