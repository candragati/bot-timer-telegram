"""Integration-style tests for timer delivery with a fake Bot (no network)."""
from __future__ import annotations

import datetime
import unittest

from timerbot.config import Settings
from timerbot.domain.models import Timer
from timerbot.infrastructure.database import Database
from timerbot.infrastructure.telegram.runtime import build_runtime


class FakeBot:
    """Minimal async stand-in for ``telegram.Bot``."""

    def __init__(self) -> None:
        self.messages: list[tuple[int, str, dict]] = []
        self.stickers: list[tuple[int, str]] = []
        self.banned: list[tuple[int, int]] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.messages.append((chat_id, text, kwargs))

    async def send_sticker(self, chat_id, sticker, **kwargs):
        self.stickers.append((chat_id, sticker))

    async def ban_chat_member(self, chat_id, user_id, **kwargs):
        self.banned.append((chat_id, user_id))


class TimerDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = Database(":memory:")
        await self.db.connect()
        settings = Settings(token="123:TEST", db_path=":memory:")
        self.bot = FakeBot()
        self.runtime = build_runtime(settings, self.db, bot=self.bot)
        self.now = datetime.datetime(2026, 12, 31, 10, 0, 0)

    async def asyncTearDown(self) -> None:
        await self.db.close()

    def _row(self, **overrides) -> Timer:
        data = dict(
            id=1, waktu="2026-12-31 10:00:00", pesan="halo semua", chat_id=-100,
            user_name="budi", sholat="", kota="", user_id=42,
        )
        data.update(overrides)
        return Timer(**data)

    async def _schedule(self, **overrides) -> Timer:
        payload = dict(
            waktu=self._now_text(), chat_id=-100, chat_type="supergroup",
            user_id=42, user_name="budi", pesan="halo semua",
        )
        payload.update(overrides)
        return await self.runtime.services.timers.schedule_at(**payload)

    async def _add_pending_member(self, runtime=None) -> None:
        db = (runtime or self.runtime).database
        await db.execute(
            "INSERT INTO new_members (chat_id, chat_type, user_id, user_name, age, done, waktu) "
            "VALUES (?,?,?,?,?,0,?)",
            (-100, "supergroup", 42, "budi", 0, "2026-12-31"),
        )

    async def _member_history(self, runtime=None) -> list[tuple]:
        db = (runtime or self.runtime).database
        return await db.fetch_all(
            "SELECT age, waktu FROM new_members WHERE CAST(user_id AS TEXT) = ? AND done = 1",
            ("42",),
        )

    async def test_plain_message_is_sent_and_marked_done(self) -> None:
        await self._schedule()
        row = (await self.runtime.services.timers.due(self.now))[0]
        result = await self.runtime.services.delivery.deliver(row, self.now)
        self.assertIsNone(result)
        self.assertEqual(self.bot.messages[0][1], "halo semua - [budi](tg://user?id=42)")
        self.assertEqual(await self.runtime.services.timers.due(self.now), [])

    async def test_repeating_timer_fires_and_reschedules(self) -> None:
        await self._schedule(pesan="minum obat", repeat_seconds=60)
        row = (await self.runtime.services.timers.due(self.now))[0]
        self.assertTrue(row.is_repeating)
        updated = await self.runtime.services.delivery.deliver(row, self.now)
        self.assertIsNotNone(updated)
        self.assertEqual(updated.waktu, "2026-12-31 10:01:00")
        self.assertEqual(updated.repeat_seconds, 60)
        self.assertEqual(updated.id, row.id)
        # Still pending (not done) and idle until the next due time.
        self.assertEqual(await self.runtime.services.timers.due(self.now), [])
        self.assertEqual(len(await self.runtime.services.timers.due(
            self.now + datetime.timedelta(minutes=1)
        )), 1)
        # Fires again at the next occurrence and keeps repeating.
        later = self.now + datetime.timedelta(minutes=1)
        updated_again = await self.runtime.services.delivery.deliver(updated, later)
        self.assertIsNotNone(updated_again)
        self.assertEqual(updated_again.waktu, "2026-12-31 10:02:00")
        self.assertEqual(len(self.bot.messages), 2)
        # /hapus stops the repeat.
        self.assertTrue(
            await self.runtime.services.timers.cancel(-100, 42, row.id)
        )
        self.assertEqual(await self.runtime.services.timers.due(
            self.now + datetime.timedelta(hours=1)
        ), [])

    async def test_sholat_message_uses_template(self) -> None:
        row = await self._schedule(sholat="maghrib", kota="Jakarta", pesan="sholat")
        await self.runtime.services.delivery.deliver(row, self.now)
        text = self.bot.messages[0][1]
        self.assertIn("maghrib", text)
        self.assertIn("Jakarta", text)

    async def test_ban_timer_bans_user(self) -> None:
        await self._add_pending_member()
        row = await self._schedule(pesan="banned 42")
        await self.runtime.services.delivery.deliver(row, self.now)
        self.assertEqual(self.bot.banned, [(-100, 42)])
        self.assertEqual(self.bot.stickers[0][1], "CAADBQADSQ4AAs_rwQcgxkK2JzKWwhYE")
        self.assertIn("banned [budi]", self.bot.messages[0][1])

    async def test_failed_ban_resets_verification(self) -> None:
        class FailingBot(FakeBot):
            async def ban_chat_member(self, chat_id, user_id, **kwargs):
                raise RuntimeError("not enough rights")

        failing = FailingBot()
        runtime = build_runtime(Settings(token="123:TEST", db_path=":memory:"), self.db, bot=failing)
        await self._add_pending_member(runtime)
        row = await self._schedule(pesan="banned 42")
        await runtime.services.delivery.deliver(row, self.now)
        record = await self._member_history(runtime)
        self.assertTrue(record)
        self.assertEqual(int(record[0][0]), 0)

    def _now_text(self) -> str:
        return self.now.strftime("%Y-%m-%d %H:%M:%S")


if __name__ == "__main__":
    unittest.main()
