"""Async tests for the SQLite schema and repositories."""
from __future__ import annotations

import unittest

from bot.db import Database
from bot.repositories import Repositories


class DatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = Database(":memory:")
        await self.db.connect()
        self.repos = Repositories.build(self.db)

    async def asyncTearDown(self) -> None:
        await self.db.close()

    async def test_schema_creates_all_tables(self) -> None:
        rows = await self.db.fetch_all("SELECT name FROM sqlite_master WHERE type='table'")
        names = {row[0] for row in rows}
        for table in (
            "daftar_timer", "afk", "bio", "me", "reputasi", "setting", "blacklist",
            "new_members", "media", "qotd", "rekam", "rekam_log", "kawalCorona",
            "kawalCoronaSub",
        ):
            self.assertIn(table, names)

    async def test_timer_lifecycle(self) -> None:
        await self.repos.timers.schedule(
            waktu="2026-01-01 10:00:00", chat_id=-100, chat_type="supergroup",
            user_id=42, user_name="budi", pesan="halo",
        )
        due = await self.repos.timers.due_timers("2026-01-01 10:00:00")
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0].pesan, "halo")
        self.assertEqual(due[0].user_id, 42)
        # Not due yet.
        self.assertEqual(await self.repos.timers.due_timers("2026-01-01 09:59:59"), [])
        await self.repos.timers.mark_done("2026-01-01 10:00:00", -100)
        self.assertEqual(await self.repos.timers.due_timers("2026-01-02 00:00:00"), [])

    async def test_timer_matches_textually_stored_ids(self) -> None:
        # Legacy rows may store chat_id/user_id as TEXT.
        await self.db.execute(
            "INSERT INTO daftar_timer (waktu, chat_id, user_id, pesan, done) "
            "VALUES ('2026-01-01 10:00:00','-100','42','x',0)"
        )
        rows = await self.repos.timers.pending_for_user(-100, 42)
        self.assertEqual(len(rows), 1)

    async def test_setting_upsert(self) -> None:
        self.assertIsNone(await self.repos.settings.get(-5))
        await self.repos.settings.upsert_field(-5, "group", "asl", "ON")
        await self.repos.settings.upsert_field(-5, "group", "spam", "OFF")
        settings = await self.repos.settings.get(-5)
        self.assertEqual(settings["asl"], "ON")
        self.assertEqual(settings["spam"], "OFF")
        await self.repos.settings.clear_english_day(-5)
        self.assertIsNone((await self.repos.settings.get(-5))["english_day"])

    async def test_qotd_roundtrip(self) -> None:
        await self.repos.quotes.add(
            nomor=1, waktu="2026-01-01 10:00:00", chat_id=-7, chat_type="group",
            user_id=1, user_name="ani", quote="halo dunia",
        )
        self.assertEqual(await self.repos.quotes.find_by_quote(-7, "halo dunia"), 1)
        # Legacy rows escaped apostrophes by doubling them.
        await self.repos.quotes.add(
            nomor=2, waktu="2026-01-01 10:01:00", chat_id=-7, chat_type="group",
            user_id=1, user_name="ani", quote="it''s fine",
        )
        self.assertEqual(await self.repos.quotes.find_by_quote(-7, "it's fine"), 2)
        await self.repos.quotes.increment_hit(-7, 1)
        await self.repos.quotes.hide(-7, 2)
        self.assertEqual(await self.repos.quotes.random_nomor(-7), 1)
        row = await self.repos.quotes.get(-7, 2)
        self.assertEqual(row[4], 1)

    async def test_rekam_session(self) -> None:
        self.assertFalse(await self.repos.rekam.has_active(-9))
        await self.repos.rekam.start(
            nomor=1, waktu="2026-01-01", chat_id=-9, chat_type="group",
            chat_title="Grup", baca=100,
        )
        self.assertTrue(await self.repos.rekam.has_active(-9))
        active = await self.repos.rekam.active(-9)
        self.assertEqual(active[0], 1)
        await self.repos.rekam.add_log(
            nomor=1, waktu="2026-01-01 10:00:00", chat_id=-9, user_id=5,
            username="ani", nama="Ani", message_chat="halo", message_media="",
            message_id=101, reply_to=0, image_size="0x0",
        )
        self.assertTrue(await self.repos.rekam.log_exists(1, -9, 101))
        await self.repos.rekam.update_log_text(1, -9, 101, "halo edit")
        row = await self.repos.rekam.log_by_message(1, -9, 101)
        self.assertEqual(row[2], "halo edit")
        await self.repos.rekam.update_bookmark(1, -9, 101, 1)
        self.assertFalse(await self.repos.rekam.has_active(-9))


if __name__ == "__main__":
    unittest.main()
