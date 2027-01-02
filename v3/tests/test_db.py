"""Async tests for the SQLite schema, migrations and repositories."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from timerbot.domain.models import Timer
from timerbot.infrastructure.database import Database
from timerbot.infrastructure.repositories import Repositories

LEGACY_TIMER_DDL = (
    "CREATE TABLE daftar_timer ("
    "waktu TEXT, chat_id INTEGER, chat_type TEXT, user_id INTEGER, user_name TEXT, "
    "pesan TEXT, done INTEGER DEFAULT 0, sholat TEXT, kota TEXT)"
)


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

    async def test_daftar_timer_has_repeat_seconds_column(self) -> None:
        rows = await self.db.fetch_all("PRAGMA table_info(daftar_timer)")
        columns = {row[1] for row in rows}
        self.assertIn("repeat_seconds", columns)

    async def test_timer_lifecycle(self) -> None:
        timer_id = await self.repos.timers.schedule(
            waktu="2026-01-01 10:00:00", chat_id=-100, chat_type="supergroup",
            user_id=42, user_name="budi", pesan="halo",
        )
        self.assertGreater(timer_id, 0)
        due = await self.repos.timers.due_timers("2026-01-01 10:00:00")
        self.assertEqual(len(due), 1)
        self.assertIsInstance(due[0], Timer)
        self.assertEqual(due[0].id, timer_id)
        self.assertEqual(due[0].pesan, "halo")
        self.assertEqual(due[0].user_id, 42)
        self.assertEqual(due[0].repeat_seconds, 0)
        # Not due yet.
        self.assertEqual(await self.repos.timers.due_timers("2026-01-01 09:59:59"), [])
        await self.repos.timers.mark_done(timer_id)
        self.assertEqual(await self.repos.timers.due_timers("2026-01-02 00:00:00"), [])

    async def test_timer_matches_textually_stored_ids(self) -> None:
        # Legacy rows may store chat_id/user_id as TEXT.
        await self.db.execute(
            "INSERT INTO daftar_timer (waktu, chat_id, user_id, pesan, done) "
            "VALUES ('2026-01-01 10:00:00','-100','42','x',0)"
        )
        rows = await self.repos.timers.pending_for_user(-100, 42)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].id, 1)

    async def test_repeat_seconds_roundtrip(self) -> None:
        timer_id = await self.repos.timers.schedule(
            waktu="2026-01-01 10:00:00", chat_id=-100, chat_type="supergroup",
            user_id=42, user_name="budi", pesan="minum obat", repeat_seconds=300,
        )
        rows = await self.repos.timers.pending_for_user(-100, 42)
        self.assertEqual(rows[0].id, timer_id)
        self.assertEqual(rows[0].repeat_seconds, 300)
        self.assertTrue(rows[0].is_repeating)
        self.assertEqual(await self.repos.timers.count_active_repeats(-100, 42), 1)
        await self.repos.timers.reschedule(timer_id, "2026-01-01 10:05:00")
        rows = await self.repos.timers.pending_for_user(-100, 42)
        self.assertEqual(rows[0].waktu, "2026-01-01 10:05:00")
        self.assertEqual(rows[0].repeat_seconds, 300)

    async def test_repeat_guard_counts_only_pending_repeats(self) -> None:
        base = dict(chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi")
        repeating = await self.repos.timers.schedule(
            waktu="2026-01-01 10:00:00", pesan="a", repeat_seconds=60, **base
        )
        await self.repos.timers.schedule(waktu="2026-01-01 10:00:00", pesan="b", **base)
        self.assertEqual(await self.repos.timers.count_active_repeats(-100, 42), 1)
        await self.repos.timers.mark_done(repeating)
        self.assertEqual(await self.repos.timers.count_active_repeats(-100, 42), 0)

    async def test_delete_enforces_ownership(self) -> None:
        timer_id = await self.repos.timers.schedule(
            waktu="2026-01-01 10:00:00", chat_id=-100, chat_type="supergroup",
            user_id=42, user_name="budi", pesan="halo",
        )
        self.assertFalse(await self.repos.timers.delete(timer_id, -100, 99))
        self.assertFalse(await self.repos.timers.delete(timer_id, -200, 42))
        self.assertEqual(len(await self.repos.timers.pending_for_user(-100, 42)), 1)
        self.assertTrue(await self.repos.timers.delete(timer_id, -100, 42))
        self.assertEqual(await self.repos.timers.pending_for_user(-100, 42), [])
        self.assertFalse(await self.repos.timers.delete(timer_id, -100, 42))

    async def test_delete_accepts_done_and_repeating_rows(self) -> None:
        done_id = await self.repos.timers.schedule(
            waktu="2026-01-01 10:00:00", chat_id=-100, chat_type="supergroup",
            user_id=42, user_name="budi", pesan="done",
        )
        await self.repos.timers.mark_done(done_id)
        repeat_id = await self.repos.timers.schedule(
            waktu="2026-01-01 10:00:00", chat_id=-100, chat_type="supergroup",
            user_id=42, user_name="budi", pesan="rep", repeat_seconds=60,
        )
        self.assertTrue(await self.repos.timers.delete(done_id, -100, 42))
        self.assertTrue(await self.repos.timers.delete(repeat_id, -100, 42))

    async def test_delete_all_for_user_only_touches_owner(self) -> None:
        await self.repos.timers.schedule(
            waktu="2026-01-01 10:00:00", chat_id=-100, chat_type="supergroup",
            user_id=42, user_name="budi", pesan="a",
        )
        await self.repos.timers.schedule(
            waktu="2026-01-01 10:00:00", chat_id=-100, chat_type="supergroup",
            user_id=42, user_name="budi", pesan="b", repeat_seconds=60,
        )
        await self.repos.timers.schedule(
            waktu="2026-01-01 10:00:00", chat_id=-100, chat_type="supergroup",
            user_id=7, user_name="ani", pesan="c",
        )
        self.assertEqual(await self.repos.timers.count_pending_for_user(-100, 42), 2)
        self.assertEqual(await self.repos.timers.delete_all_for_user(-100, 42), 2)
        self.assertEqual(await self.repos.timers.count_pending_for_user(-100, 42), 0)
        self.assertEqual(await self.repos.timers.count_pending_for_user(-100, 7), 1)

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


class MigrationTests(unittest.IsolatedAsyncioTestCase):
    """Opening a legacy database must add ``repeat_seconds`` without data loss."""

    async def test_old_database_is_migrated_in_place(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            connection = sqlite3.connect(path)
            connection.execute(LEGACY_TIMER_DDL)
            connection.execute(
                "INSERT INTO daftar_timer (waktu, chat_id, chat_type, user_id, user_name, "
                "pesan, done, sholat, kota) VALUES "
                "('2026-01-01 10:00:00', -100, 'supergroup', 42, 'budi', 'lama', 0, '', '')"
            )
            connection.commit()
            connection.close()

            db = Database(path)
            await db.connect()
            try:
                columns = {row[1] for row in await db.fetch_all("PRAGMA table_info(daftar_timer)")}
                self.assertIn("repeat_seconds", columns)
                repos = Repositories.build(db)
                rows = await repos.timers.pending_for_user(-100, 42)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0].pesan, "lama")
                self.assertEqual(rows[0].repeat_seconds, 0)
                # New repeating timers work on the migrated schema.
                await repos.timers.schedule(
                    waktu="2026-01-01 10:01:00", chat_id=-100, chat_type="supergroup",
                    user_id=42, user_name="budi", pesan="baru", repeat_seconds=30,
                )
                rows = await repos.timers.pending_for_user(-100, 42)
                self.assertEqual({row.pesan for row in rows}, {"lama", "baru"})
                self.assertEqual(await repos.timers.count_active_repeats(-100, 42), 1)
            finally:
                await db.close()

    async def test_migration_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "twice.db"
            for _ in range(2):
                db = Database(path)
                await db.connect()
                await db.apply_migrations()
                await db.close()
            db = Database(path)
            await db.connect()
            try:
                columns = [row[1] for row in await db.fetch_all("PRAGMA table_info(daftar_timer)")]
                self.assertEqual(columns.count("repeat_seconds"), 1)
            finally:
                await db.close()


class SettingTableMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_wide_setting_table_is_migrated_to_eav(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "db.sqlite"
            con = sqlite3.connect(path)
            con.execute(
                "CREATE TABLE setting (chat_id INTEGER PRIMARY KEY, chat_type TEXT, "
                "english_day TEXT, asl TEXT, spam TEXT, nsfw TEXT)"
            )
            con.execute(
                "INSERT INTO setting (chat_id, chat_type, english_day, asl, spam, nsfw) "
                "VALUES (-100, 'supergroup', 'Sun', 'ON', NULL, 'OFF')"
            )
            con.commit()
            con.close()
            db = Database(path)
            await db.connect()
            rows = await db.fetch_all(
                "SELECT chat_id, chat_type, fitur, variabel FROM setting ORDER BY fitur"
            )
            self.assertEqual(
                rows,
                [
                    (-100, "supergroup", "asl", "ON"),
                    (-100, "supergroup", "english_day", "Sun"),
                    (-100, "supergroup", "nsfw", "OFF"),
                ],
            )
            # idempotent: a second connect does not rebuild anything
            await db.close()
            db2 = Database(path)
            await db2.connect()
            count = await db2.fetch_one("SELECT COUNT(*) FROM setting")
            self.assertEqual(count[0], 3)
            await db2.close()

if __name__ == "__main__":
    unittest.main()
