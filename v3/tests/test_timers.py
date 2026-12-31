"""Tests for the timer use cases: schedule, repeat, agenda, cancel and limits."""
from __future__ import annotations

import datetime
import unittest

from timerbot.application.timers import (
    MAX_REPEATS_PER_USER,
    MIN_REPEAT_SECONDS,
    TimerService,
)
from timerbot.domain.errors import (
    InvalidDelayError,
    InvalidRepeatIntervalError,
    InvalidRepeatMessageError,
    RepeatLimitError,
)
from timerbot.infrastructure.database import Database
from timerbot.infrastructure.repositories import Repositories

NOW = datetime.datetime(2026, 12, 31, 10, 0, 0)
OWNER = dict(chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi")


class TimerServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = Database(":memory:")
        await self.db.connect()
        self.repos = Repositories.build(self.db)
        self.service = TimerService(self.repos.timers)

    async def asyncTearDown(self) -> None:
        await self.db.close()

    async def test_schedule_creates_pending_timer_with_id(self) -> None:
        timer = await self.service.schedule(due_seconds=30, pesan="halo", now=NOW, **OWNER)
        self.assertGreater(timer.id, 0)
        self.assertEqual(timer.waktu, "2026-12-31 10:00:30")
        self.assertFalse(timer.is_repeating)
        entries = await self.service.agenda(-100, 42, now=NOW)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].timer.id, timer.id)
        self.assertFalse(entries[0].overdue)

    async def test_schedule_rejects_non_positive_delay(self) -> None:
        with self.assertRaises(InvalidDelayError):
            await self.service.schedule(due_seconds=0, pesan="x", now=NOW, **OWNER)
        with self.assertRaises(InvalidDelayError):
            await self.service.schedule(due_seconds=-5, pesan="x", now=NOW, **OWNER)
        self.assertEqual(await self.service.pending_count(-100, 42), 0)

    async def test_schedule_repeat_persists_interval(self) -> None:
        timer = await self.service.schedule_repeat(
            interval_seconds=300, pesan="minum obat", now=NOW, **OWNER
        )
        self.assertTrue(timer.is_repeating)
        self.assertEqual(timer.repeat_seconds, 300)
        self.assertEqual(timer.waktu, "2026-12-31 10:05:00")
        entries = await self.service.agenda(-100, 42, now=NOW)
        self.assertEqual(entries[0].timer.repeat_seconds, 300)

    async def test_schedule_repeat_min_interval_guard(self) -> None:
        with self.assertRaises(InvalidRepeatIntervalError):
            await self.service.schedule_repeat(
                interval_seconds=MIN_REPEAT_SECONDS - 1, pesan="x", now=NOW, **OWNER
            )
        timer = await self.service.schedule_repeat(
            interval_seconds=MIN_REPEAT_SECONDS, pesan="x", now=NOW, **OWNER
        )
        self.assertEqual(timer.repeat_seconds, MIN_REPEAT_SECONDS)

    async def test_schedule_repeat_requires_message(self) -> None:
        with self.assertRaises(InvalidRepeatMessageError):
            await self.service.schedule_repeat(
                interval_seconds=60, pesan="   ", now=NOW, **OWNER
            )

    async def test_schedule_repeat_limit_per_user(self) -> None:
        for index in range(MAX_REPEATS_PER_USER):
            await self.service.schedule_repeat(
                interval_seconds=60, pesan=f"r{index}", now=NOW, **OWNER
            )
        with self.assertRaises(RepeatLimitError) as ctx:
            await self.service.schedule_repeat(
                interval_seconds=60, pesan="one too many", now=NOW, **OWNER
            )
        self.assertEqual(ctx.exception.limit, MAX_REPEATS_PER_USER)
        # Another user in the same chat is unaffected.
        other = dict(OWNER, user_id=7, user_name="ani")
        timer = await self.service.schedule_repeat(
            interval_seconds=60, pesan="punya ani", now=NOW, **other
        )
        self.assertTrue(timer.is_repeating)
        # Cancelling one frees a slot.
        entries = await self.service.agenda(-100, 42, now=NOW)
        await self.service.cancel(-100, 42, entries[0].timer.id)
        await self.service.schedule_repeat(interval_seconds=60, pesan="baru", now=NOW, **OWNER)

    async def test_cancel_enforces_ownership(self) -> None:
        timer = await self.service.schedule(due_seconds=60, pesan="halo", now=NOW, **OWNER)
        self.assertFalse(await self.service.cancel(-100, 7, timer.id))
        self.assertFalse(await self.service.cancel(-200, 42, timer.id))
        self.assertEqual(await self.service.pending_count(-100, 42), 1)
        self.assertTrue(await self.service.cancel(-100, 42, timer.id))
        self.assertEqual(await self.service.pending_count(-100, 42), 0)
        self.assertFalse(await self.service.cancel(-100, 42, timer.id))

    async def test_cancel_works_on_done_and_repeating_rows(self) -> None:
        done = await self.service.schedule(due_seconds=60, pesan="done", now=NOW, **OWNER)
        await self.service.complete(done, NOW)
        repeating = await self.service.schedule_repeat(
            interval_seconds=60, pesan="rep", now=NOW, **OWNER
        )
        self.assertTrue(await self.service.cancel(-100, 42, done.id))
        self.assertTrue(await self.service.cancel(-100, 42, repeating.id))
        self.assertEqual(await self.service.pending_count(-100, 42), 0)

    async def test_cancel_all_returns_deleted_count(self) -> None:
        first = await self.service.schedule(due_seconds=60, pesan="a", now=NOW, **OWNER)
        await self.service.schedule_repeat(interval_seconds=60, pesan="b", now=NOW, **OWNER)
        await self.service.schedule(due_seconds=60, pesan="c", now=NOW, **OWNER)
        await self.service.complete(first, NOW)  # done rows are deleted too
        await self.service.schedule(due_seconds=60, pesan="other", now=NOW, **dict(OWNER, user_id=7))
        self.assertEqual(await self.service.cancel_all(-100, 42), 3)
        self.assertEqual(await self.service.pending_count(-100, 42), 0)
        self.assertEqual(await self.service.pending_count(-100, 7), 1)

    async def test_agenda_marks_overdue_once_but_keeps_repeating(self) -> None:
        await self.service.schedule(due_seconds=30, pesan="lewat", now=NOW, **OWNER)
        await self.service.schedule_repeat(interval_seconds=60, pesan="rep", now=NOW, **OWNER)
        future = NOW + datetime.timedelta(minutes=5)
        entries = await self.service.agenda(-100, 42, now=future)
        self.assertEqual({entry.timer.pesan for entry in entries}, {"lewat", "rep"})
        self.assertTrue(all(entry.overdue for entry in entries))
        # The one-shot is now done; the repeating one stays pending.
        entries_after = await self.service.agenda(-100, 42, now=future)
        self.assertEqual([entry.timer.pesan for entry in entries_after], ["rep"])

    async def test_complete_reschedules_repeat_and_finishes_one_shot(self) -> None:
        one_shot = await self.service.schedule(due_seconds=30, pesan="sekali", now=NOW, **OWNER)
        result = await self.service.complete(one_shot, NOW + datetime.timedelta(seconds=30))
        self.assertIsNone(result)
        repeating = await self.service.schedule_repeat(
            interval_seconds=90, pesan="ulang", now=NOW, **OWNER
        )
        later = NOW + datetime.timedelta(seconds=90)
        updated = await self.service.complete(repeating, later)
        self.assertIsNotNone(updated)
        # Rescheduled relative to delivery time: later (10:01:30) + 90s.
        self.assertEqual(updated.waktu, "2026-12-31 10:03:00")
        self.assertEqual(updated.id, repeating.id)
        self.assertEqual(updated.repeat_seconds, 90)


if __name__ == "__main__":
    unittest.main()
