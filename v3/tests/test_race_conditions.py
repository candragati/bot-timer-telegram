"""Concurrency/race tests for the SQLite layer and timer use cases.

These exercise interleaving at ``await`` points: without the atomic
``Database.insert``, the ``claim`` update or the ``transaction`` blocks these
tests can observe duplicated ids, double delivery or exceeded limits.
"""
from __future__ import annotations

import asyncio
import datetime
import unittest

from timerbot.application.timers import MAX_REPEATS_PER_USER, TimerService
from timerbot.config import Settings
from timerbot.domain.errors import RepeatLimitError
from timerbot.infrastructure.database import Database
from timerbot.infrastructure.repositories import Repositories
from timerbot.infrastructure.telegram.runtime import build_runtime

NOW = datetime.datetime(2026, 12, 31, 10, 0, 0)
NOW_TEXT = NOW.strftime("%Y-%m-%d %H:%M:%S")
OWNER = dict(chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi")


class FakeBot:
    """Counts the messages a delivery would send."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.messages.append(text)


class RaceConditionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = Database(":memory:")
        await self.db.connect()
        self.repos = Repositories.build(self.db)
        self.service = TimerService(self.repos.timers)

    async def asyncTearDown(self) -> None:
        await self.db.close()

    async def test_concurrent_schedule_returns_matching_ids(self) -> None:
        """The id returned by /set must belong to that /set, even concurrently."""
        timers = await asyncio.gather(
            *(
                self.service.schedule(
                    due_seconds=60 + index, pesan=f"pesan-{index}", now=NOW, **OWNER
                )
                for index in range(20)
            )
        )
        self.assertEqual(len({timer.id for timer in timers}), 20)
        for timer in timers:
            row = await self.db.fetch_one(
                "SELECT pesan FROM daftar_timer WHERE rowid = ?", (timer.id,)
            )
            self.assertIsNotNone(row)
            self.assertEqual(row[0], timer.pesan)

    async def test_claim_prevents_double_delivery(self) -> None:
        """Two concurrent polls must deliver a due timer exactly once."""
        bot = FakeBot()
        runtime = build_runtime(
            Settings(token="123:TEST", db_path=":memory:"), self.db, bot=bot
        )
        timer = await runtime.services.timers.schedule_at(
            waktu=NOW_TEXT, pesan="halo", **OWNER
        )
        first, second = await asyncio.gather(
            runtime.services.delivery.deliver(timer, NOW),
            runtime.services.delivery.deliver(timer, NOW),
        )
        self.assertIsNone(first)
        self.assertIsNone(second)
        self.assertEqual(len(bot.messages), 1)

    async def test_repeat_limit_is_atomic(self) -> None:
        """Concurrent /repeat calls can never exceed MAX_REPEATS_PER_USER."""
        results = await asyncio.gather(
            *(
                self.service.schedule_repeat(
                    interval_seconds=60, pesan=f"r{index}", now=NOW, **OWNER
                )
                for index in range(MAX_REPEATS_PER_USER + 5)
            ),
            return_exceptions=True,
        )
        created = [r for r in results if not isinstance(r, Exception)]
        rejected = [r for r in results if isinstance(r, RepeatLimitError)]
        self.assertEqual(len(created), MAX_REPEATS_PER_USER)
        self.assertEqual(len(rejected), 5)
        self.assertEqual(
            await self.repos.timers.count_active_repeats(-100, 42), MAX_REPEATS_PER_USER
        )

    async def test_concurrent_setting_upsert_keeps_one_row(self) -> None:
        """Concurrent /setting calls store one EAV row per (chat, fitur)."""
        await asyncio.gather(
            self.repos.settings.upsert_field(-55, "group", "asl", "ON"),
            self.repos.settings.upsert_field(-55, "group", "spam", "ON"),
        )
        rows = await self.db.fetch_all(
            "SELECT fitur, variabel FROM setting WHERE CAST(chat_id AS TEXT) = ? ORDER BY fitur",
            ("-55",),
        )
        self.assertEqual(rows, [("asl", "ON"), ("spam", "ON")])

    async def test_concurrent_set_age_manual_inserts_once(self) -> None:
        """Two concurrent /setUmur for a new user must produce a single row."""
        await asyncio.gather(
            self.repos.members.set_age_manual(-100, "group", 77, "budi", "20", NOW_TEXT),
            self.repos.members.set_age_manual(-100, "group", 77, "budi", "21", NOW_TEXT),
        )
        rows = await self.db.fetch_all(
            "SELECT age FROM new_members WHERE CAST(user_id AS TEXT) = ?", ("77",)
        )
        self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
