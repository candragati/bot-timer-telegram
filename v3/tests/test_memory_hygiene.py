"""Regression tests for long-running resource hygiene.

Covers the three findings of the memory/leak audit: the NSFW detector was never
released, ``daftar_timer`` accumulated ``done = 1`` rows without an index, and
the ASL auto-delete tasks were untracked.
"""
from __future__ import annotations

import asyncio
import datetime
import tempfile
import unittest

from timerbot.application.timers import TimerService
from timerbot.config import Settings, load_settings
from timerbot.infrastructure.database import Database
from timerbot.infrastructure.integrations.nsfw import NsfwService
from timerbot.infrastructure.repositories import Repositories
from timerbot.infrastructure.telegram.handlers import asl
from timerbot.infrastructure.telegram.jobs import timer_purge_job
from timerbot.infrastructure.telegram.runtime import build_runtime
from tests.support import BotHarness

NOW = datetime.datetime(2026, 12, 31, 10, 0, 0)
OWNER = dict(chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi")


class NsfwShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def test_aclose_drops_the_detector(self) -> None:
        svc = NsfwService()
        svc._detector = object()
        await svc.aclose()
        self.assertIsNone(svc._detector)

    async def test_aclose_without_a_detector_is_a_noop(self) -> None:
        svc = NsfwService()
        await svc.aclose()
        self.assertIsNone(svc._detector)

    async def test_runtime_aclose_reaches_the_nsfw_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = __import__("pathlib").Path(tmp)
            settings = Settings(
                token="1:T", base_dir=base, db_path=":memory:", log_dir=base / "logs",
                gambar_dir=base / "gambar", static_dir=base / "static",
            )
            runtime = build_runtime(settings, Database(":memory:"))
            runtime.integrations.nsfw._detector = object()
            await runtime.aclose()
            self.assertIsNone(runtime.integrations.nsfw._detector)


class TimerRetentionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = Database(":memory:")
        await self.db.connect()
        self.repos = Repositories.build(self.db)
        self.service = TimerService(self.repos.timers)

    async def asyncTearDown(self) -> None:
        await self.db.close()

    async def _insert(self, waktu: str, done: int) -> int:
        return await self.db.execute(
            "INSERT INTO daftar_timer (waktu, chat_id, chat_type, user_id, user_name, "
            "pesan, done, sholat, kota, repeat_seconds) VALUES (?,?,?,?,?,?,?,?,?,0)",
            (waktu, -100, "supergroup", 42, "budi", "x", done, "", ""),
        )

    async def test_index_covering_the_poll_and_agenda_queries_exists(self) -> None:
        rows = await self.db.fetch_all(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='daftar_timer'"
        )
        names = {row[0] for row in rows}
        self.assertIn("idx_daftar_timer_due", names)
        self.assertIn("idx_daftar_timer_user", names)

    async def test_purge_removes_only_old_done_rows(self) -> None:
        await self._insert("2026-12-20 10:00:00", 1)  # old + done -> delete
        await self._insert("2026-12-30 10:00:00", 1)  # recent done -> keep
        await self._insert("2026-12-20 10:00:00", 0)  # old + pending -> keep
        removed = await self.service.purge_done(NOW, retain_days=7)
        self.assertEqual(removed, 1)
        rows = await self.db.fetch_all("SELECT waktu, done FROM daftar_timer ORDER BY waktu")
        self.assertEqual(len(rows), 2)
        self.assertNotIn(("2026-12-20 10:00:00", 1), [tuple(r) for r in rows])

    async def test_purge_disabled_by_non_positive_retention(self) -> None:
        await self._insert("2026-12-20 10:00:00", 1)
        self.assertEqual(await self.service.purge_done(NOW, retain_days=0), 0)
        self.assertEqual(await self.service.purge_done(NOW, retain_days=-1), 0)
        count = await self.db.scalar("SELECT COUNT(*) FROM daftar_timer")
        self.assertEqual(count, 1)

    async def test_purge_job_runs_through_the_runtime(self) -> None:
        harness = await BotHarness().start()
        try:
            await harness.db.execute(
                "INSERT INTO daftar_timer (waktu, chat_id, chat_type, user_id, user_name, "
                "pesan, done, sholat, kota, repeat_seconds) VALUES (?,?,?,?,?,?,1,'','',0)",
                ("2020-01-01 00:00:00", -100, "supergroup", 42, "budi", "lama"),
            )
            context = harness.context()
            await timer_purge_job(context)
            self.assertEqual(
                await harness.db.scalar("SELECT COUNT(*) FROM daftar_timer"), 0
            )
        finally:
            await harness.stop()


class RetentionSettingTests(unittest.TestCase):
    def test_default_is_seven_days(self) -> None:
        settings = load_settings({"TOKEN": "1:T"}, env_file=__import__("pathlib").Path("/nonexistent"))
        self.assertEqual(settings.timer_done_retention_days, 7)

    def test_zero_disables_the_sweep(self) -> None:
        settings = load_settings(
            {"TOKEN": "1:T", "TIMER_DONE_RETENTION_DAYS": "0"},
            env_file=__import__("pathlib").Path("/nonexistent"),
        )
        self.assertEqual(settings.timer_done_retention_days, 0)

    def test_explicit_value_is_honoured(self) -> None:
        settings = load_settings(
            {"TOKEN": "1:T", "TIMER_DONE_RETENTION_DAYS": "30"},
            env_file=__import__("pathlib").Path("/nonexistent"),
        )
        self.assertEqual(settings.timer_done_retention_days, 30)

    def test_unparseable_value_falls_back_to_default(self) -> None:
        settings = load_settings(
            {"TOKEN": "1:T", "TIMER_DONE_RETENTION_DAYS": "abc"},
            env_file=__import__("pathlib").Path("/nonexistent"),
        )
        self.assertEqual(settings.timer_done_retention_days, 7)


class AutoDeleteTaskTrackingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        await self.h.runtime.services.settings.set_flag(
            self.h.chat.id, self.h.chat.type, "asl", "ON"
        )

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    def _join_update(self):
        from tests.support import FakeUser, make_update

        member = FakeUser(77, "budi")
        return make_update(
            "", chat=self.h.chat, user=member, new_chat_members=[member]
        )

    async def test_join_uses_application_create_task_when_available(self) -> None:
        update = self._join_update()
        context = self.h.context()
        created = []
        context.application.create_task = lambda coro: created.append(coro) or None
        await asl.asl(update, context)
        self.assertEqual(len(created), 1)
        created.pop().close()

    async def test_spawn_falls_back_to_asyncio_without_create_task(self) -> None:
        context = self.h.context()
        self.assertFalse(hasattr(context.application, "create_task"))
        task = asl._spawn_auto_delete(context, -100, [1])
        self.assertIsInstance(task, asyncio.Task)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
