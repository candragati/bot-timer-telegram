"""Integration-style tests for timer delivery with a fake Bot (no network)."""
from __future__ import annotations

import datetime
import unittest

from bot.config import Settings
from bot.db import Database
from bot.handlers.timer import deliver_timer
from bot.repositories.timers import TimerRow
from bot.runtime import build_runtime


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
        self.runtime = build_runtime(settings, self.db)
        self.bot = FakeBot()
        self.now = datetime.datetime(2026, 12, 31, 10, 0, 0)

    async def asyncTearDown(self) -> None:
        await self.db.close()

    async def _row(self, **overrides) -> TimerRow:
        data = dict(
            waktu="2026-12-31 10:00:00", pesan="halo semua", chat_id=-100,
            user_name="budi", sholat="", kota="", user_id=42,
        )
        data.update(overrides)
        return TimerRow(**data)

    async def test_plain_message_is_sent_and_marked_done(self) -> None:
        await self.runtime.repos.timers.schedule(
            waktu=self._now_text(), chat_id=-100, chat_type="supergroup",
            user_id=42, user_name="budi", pesan="halo semua",
        )
        row = (await self.runtime.repos.timers.due_timers(self._now_text()))[0]
        await deliver_timer(self.bot, self.runtime, row, self.now)
        self.assertEqual(self.bot.messages[0][1], "halo semua - [budi](tg://user?id=42)")
        self.assertEqual(await self.runtime.repos.timers.due_timers(self._now_text()), [])

    async def test_sholat_message_uses_template(self) -> None:
        row = await self._row(sholat="maghrib", kota="Jakarta", pesan="sholat")
        await deliver_timer(self.bot, self.runtime, row, self.now)
        text = self.bot.messages[0][1]
        self.assertIn("maghrib", text)
        self.assertIn("Jakarta", text)

    async def test_ban_timer_bans_user(self) -> None:
        await self.runtime.repos.members.add_pending(-100, "supergroup", 42, "budi", "2026-12-31")
        row = await self._row(pesan="banned 42")
        await deliver_timer(self.bot, self.runtime, row, self.now)
        self.assertEqual(self.bot.banned, [(-100, 42)])
        self.assertEqual(self.bot.stickers[0][1], "CAADBQADSQ4AAs_rwQcgxkK2JzKWwhYE")
        self.assertIn("banned [budi]", self.bot.messages[0][1])

    async def test_failed_ban_resets_verification(self) -> None:
        class FailingBot(FakeBot):
            async def ban_chat_member(self, chat_id, user_id, **kwargs):
                raise RuntimeError("not enough rights")

        await self.runtime.repos.members.add_pending(-100, "supergroup", 42, "budi", "2026-12-31")
        row = await self._row(pesan="banned 42")
        await deliver_timer(FailingBot(), self.runtime, row, self.now)
        record = await self.runtime.repos.members.history(42)
        self.assertTrue(record)
        self.assertEqual(int(record[0][0]), 0)

    def _now_text(self) -> str:
        return self.now.strftime("%Y-%m-%d %H:%M:%S")


if __name__ == "__main__":
    unittest.main()
