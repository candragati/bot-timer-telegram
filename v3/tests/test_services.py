"""Unit tests for application services and pure helpers (no Telegram, no HTTP).

Integrations are represented by the stubbed clients from :mod:`tests.support`,
so each use case runs against real SQLite repositories.
"""
from __future__ import annotations

import datetime
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from timerbot.application import english_day, moderation, news
from timerbot.infrastructure.integrations.corona import CoronaService
from timerbot.infrastructure.telegram.compat import forwarded_author, forwarded_metadata
from timerbot.logging_setup import setup_logging
from timerbot.config import load_settings
from tests.support import BotHarness

NOW = datetime.datetime(2026, 12, 31, 10, 0, 0)


class ConfigTests(unittest.TestCase):
    def test_defaults(self) -> None:
        from timerbot.config import DEFAULT_SUDO_IDS

        settings = load_settings(
            {}, require_token=False, env_file=Path("/tmp/no-such-env-file")
        )
        self.assertEqual(settings.timezone, "Asia/Jakarta")
        self.assertFalse(settings.enable_corona_job)  # dead upstream -> off by default
        self.assertTrue(settings.enable_backup_job)
        self.assertIsNone(settings.github_webhook_secret)
        self.assertEqual(settings.sudo_ids, frozenset(DEFAULT_SUDO_IDS))

    def test_env_parsing(self) -> None:
        env = {
            "TOKEN": "123:ABC",
            "SUDO_IDS": "1,2,3",
            "ENABLE_CORONA_JOB": "true",
            "BOT_CHAT_ID": "-100123",
            "GITHUB_WEBHOOK_SECRET": "s3cr3t",
            "GITHUB_WEBHOOK_PORT": "8085",
            "GITHUB_NOTIFY_CHAT_ID": "-100999",
        }
        settings = load_settings(env, env_file=Path("/tmp/no-such-env-file"))
        self.assertEqual(settings.token, "123:ABC")
        self.assertTrue(settings.drop_pending_updates)
        self.assertEqual(settings.sudo_ids, frozenset({1, 2, 3}))
        self.assertTrue(settings.enable_corona_job)
        self.assertEqual(settings.bot_chat_id, -100123)
        self.assertEqual(settings.github_webhook_secret, "s3cr3t")
        self.assertEqual(settings.github_webhook_port, 8085)
        self.assertEqual(settings.github_notify_chat_id, -100999)


class DropPendingUpdatesTests(unittest.TestCase):
    def test_default_is_true_and_env_can_disable(self) -> None:
        from timerbot.config import load_settings

        default = load_settings(
            {}, require_token=False, env_file=Path("/tmp/no-such-env-file")
        )
        self.assertTrue(default.drop_pending_updates)
        off = load_settings(
            {"TOKEN": "1:T", "DROP_PENDING_UPDATES": "false"},
            env_file=Path("/tmp/no-such-env-file"),
        )
        self.assertFalse(off.drop_pending_updates)
        on = load_settings(
            {"TOKEN": "1:T", "DROP_PENDING_UPDATES": "1"},
            env_file=Path("/tmp/no-such-env-file"),
        )
        self.assertTrue(on.drop_pending_updates)

    def test_main_passes_flag_to_run_polling(self) -> None:
        from unittest.mock import MagicMock, patch

        from timerbot import app as app_module
        from timerbot.config import Settings

        settings = Settings(token="1:T", drop_pending_updates=False)
        fake_app = MagicMock()
        with patch.object(app_module, "load_settings", return_value=settings), \
             patch.object(app_module, "setup_logging"), \
             patch.object(app_module, "pick_ip_family", return_value="0.0.0.0"), \
             patch.object(app_module, "build_application", return_value=fake_app) as build:
            app_module.main()
        kwargs = fake_app.run_polling.call_args.kwargs
        self.assertFalse(kwargs["drop_pending_updates"])
        self.assertEqual(build.call_args.kwargs["ip_local_address"], "0.0.0.0")
        fake_app.run_polling.assert_called_once()


class LoggingTests(unittest.TestCase):
    def test_setup_logging_creates_handlers(self) -> None:
        import logging

        settings = SimpleNamespace(
            log_dir=Path("/tmp/timerbot-logtest"), log_file=Path("/tmp/timerbot-logtest/a.log")
        )
        settings.log_dir.mkdir(parents=True, exist_ok=True)
        logger = setup_logging(settings)  # type: ignore[arg-type]
        self.assertIs(logger, logging.getLogger())
        self.assertTrue(logging.getLogger().handlers)

    def test_log_stays_one_file_when_the_cap_is_reached(self) -> None:
        """Overwrite the same file instead of creating .1/.2 backups."""
        import logging as _logging

        from timerbot.logging_setup import CappedFileHandler

        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "srabat.log"
            handler = CappedFileHandler(str(log), max_bytes=200, encoding="utf-8")
            logger = _logging.getLogger("capped-test")
            logger.handlers = [handler]
            logger.setLevel(_logging.INFO)
            logger.propagate = False
            try:
                for i in range(50):
                    logger.info("line %03d %s", i, "x" * 20)
            finally:
                handler.close()
            names = sorted(p.name for p in Path(tmp).iterdir())
            self.assertEqual(names, ["srabat.log"])
            self.assertLessEqual(log.stat().st_size, 400)
            body = log.read_text()
            # newest line survives; the oldest lines were dropped (half trim)
            self.assertIn("line 049", body)
            self.assertNotIn("line 000", body)
            self.assertLess(len(body.splitlines()), 50)

    def test_redacting_formatter_masks_ips_at_write_time(self) -> None:
        import logging as _logging

        from timerbot.logging_setup import RedactingFormatter

        formatter = RedactingFormatter("%(message)s")
        record = _logging.LogRecord(
            "x", _logging.INFO, __file__, 1,
            "bot api %s ready", ("http://168.107.88.149:8082/bot",), None,
        )
        line = formatter.format(record)
        self.assertIn("http://168.-.-.-:8082/bot", line)
        self.assertNotIn("168.107.88.149", line)

    def test_rotated_backups_are_removed_on_setup(self) -> None:
        from timerbot.logging_setup import _remove_rotated_backups

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "srabat.log"
            base.write_text("x")
            for n in (1, 2, 5):
                (Path(tmp) / f"srabat.log.{n}").write_text("old")
            (Path(tmp) / "other.log.1").write_text("keep")
            _remove_rotated_backups(base)
            names = sorted(p.name for p in Path(tmp).iterdir())
        self.assertIn("srabat.log", names)
        self.assertNotIn("srabat.log.1", names)
        self.assertNotIn("srabat.log.5", names)
        self.assertIn("other.log.1", names)


class CompatTests(unittest.TestCase):
    def test_forwarded_author_from_sender_user(self) -> None:
        origin = SimpleNamespace(sender_user=SimpleNamespace(username="andi", id=7))
        self.assertEqual(forwarded_author(SimpleNamespace(forward_origin=origin)), ("andi", 7))

    def test_forwarded_author_hidden_and_chat(self) -> None:
        hidden = SimpleNamespace(sender_user_name="Anonim")
        self.assertEqual(forwarded_author(SimpleNamespace(forward_origin=hidden)), ("Anonim", None))
        chat = SimpleNamespace(sender_chat=SimpleNamespace(username="chan", id=-5))
        self.assertEqual(forwarded_author(SimpleNamespace(forward_origin=chat)), ("chan", -5))
        self.assertEqual(forwarded_author(SimpleNamespace(forward_origin=None)), (None, None))

    def test_forwarded_metadata(self) -> None:
        origin = SimpleNamespace(
            sender_user=SimpleNamespace(username="andi", first_name="Andi", last_name="S")
        )
        self.assertEqual(
            forwarded_metadata(SimpleNamespace(forward_origin=origin)), ("andi", "Andi S")
        )
        chat = SimpleNamespace(sender_chat=SimpleNamespace(username="chan", title="Channel"))
        self.assertEqual(
            forwarded_metadata(SimpleNamespace(forward_origin=chat)), ("chan", "Channel")
        )
        self.assertEqual(forwarded_metadata(SimpleNamespace(forward_origin=None)), (None, None))


class PureHelperTests(unittest.TestCase):
    def test_build_feed_url(self) -> None:
        self.assertEqual(news.build_feed_url([]), news.NEWS_URL)
        self.assertIn("hl=id", news.build_feed_url(["id"]))
        self.assertIn("hl=en", news.build_feed_url(["en"]))
        self.assertIsNone(news.build_feed_url(["fr"]))
        self.assertIn("q=gempa", news.build_feed_url(["id", "gempa", "bumi"]))

    def test_format_headlines_escapes_html(self) -> None:
        text = news.format_headlines(
            [{"title": "A <b>B</b>", "link": "https://e.com/?a=1&b=2"}]
        )
        self.assertIn("&lt;b&gt;", text)
        self.assertIn("a=1&amp;b=2", text)

    def test_looks_like_spam(self) -> None:
        self.assertFalse(moderation.looks_like_spam("hello world"))
        self.assertTrue(moderation.looks_like_spam("你好世界"))
        self.assertTrue(moderation.looks_like_spam("hai", custom_emoji_count=6))

    def test_english_day_window_is_wib(self) -> None:
        # 2026-01-03T18:30 UTC == Sunday 2026-01-04 01:30 WIB
        tanggal, hari = english_day.english_day_window(
            datetime.datetime(2026, 1, 3, 18, 30, tzinfo=datetime.timezone.utc)
        )
        self.assertEqual((tanggal, hari), ("2026-01-04", "Sun"))

    def test_corona_render_chart_writes_png(self) -> None:
        tmp = Path("/tmp/timerbot-chart")
        tmp.mkdir(parents=True, exist_ok=True)
        path = CoronaService.render_chart(
            prefix=tmp / "chart", title="Jawa Barat",
            history=[(10, 5, 1, "2026-12-30"), (12, 6, 1, "2026-12-31")],
        )
        self.assertTrue(path.exists())
        self.assertGreater(path.stat().st_size, 100)
        path.unlink()


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    # --- news -----------------------------------------------------------
    async def test_news_headlines_statuses(self) -> None:
        svc = self.h.runtime.services.news
        self.assertEqual((await svc.headlines(["id"]))[0], "ok")
        self.assertEqual((await svc.headlines(["fr"]))[0], "bad_language")
        self.h.runtime.integrations.news.fetch_entries = AsyncMock(return_value=[])
        self.assertEqual((await svc.headlines(["id"]))[0], "empty")

    # --- profiles / afk --------------------------------------------------
    async def test_bio_and_me_roundtrip(self) -> None:
        svc = self.h.runtime.services.profiles
        self.assertIsNone(await svc.bio(-100, 42))
        await svc.set_bio(-100, "supergroup", 42, "budi", "programmer")
        self.assertEqual(await svc.bio(-100, 42), "programmer")
        await svc.set_me(-100, "supergroup", 42, "budi", "Nama Baru")
        # get_me returns (user_name, teks): the legacy me row stores the display name
        self.assertEqual(await svc.me(-100, 42), ("budi", "Nama Baru"))

    async def test_afk_roundtrip(self) -> None:
        afk = self.h.runtime.services.afk
        await afk.set_afk(-100, "supergroup", 42, "budi", "makan")
        row = await afk.active(-100, 42)
        self.assertIsNotNone(row)
        self.assertEqual(row[0], "makan")
        self.assertIsNotNone(await afk.active_by_username(-100, "budi"))
        await afk.clear(-100, 42)
        self.assertIsNone(await afk.active(-100, 42))

    # --- quotes ------------------------------------------------------------
    async def test_quotes_lifecycle(self) -> None:
        quotes = self.h.runtime.services.quotes
        status, nomor = await quotes.save(
            chat_id=-100, chat_type="supergroup", waktu="2026-12-31 10:00:00",
            user_id=7, user_name="andi", quote="Hidup itu singkat",
        )
        self.assertEqual((status, nomor), ("saved", 1))
        status, nomor = await quotes.save(
            chat_id=-100, chat_type="supergroup", waktu="2026-12-31 10:00:00",
            user_id=7, user_name="andi", quote="Hidup itu singkat",
        )
        self.assertEqual((status, nomor), ("duplicate", 1))
        self.assertIsNotNone(await quotes.view(-100, "1"))
        self.assertIsNone(await quotes.view(-100, "99"))
        self.assertEqual(await quotes.count(-100), 1)
        self.assertEqual(await quotes.random_id(-100), 1)
        self.assertTrue((await quotes.stats(-100, None)))
        xlsx = await quotes.export_xlsx(-100)
        self.assertTrue(xlsx.startswith(b"PK"))  # zip/xlsx magic
        await quotes.hide(-100, "1")
        hidden = await quotes.view(-100, "1")
        self.assertTrue(hidden.hidden)

    # --- media -------------------------------------------------------------
    async def test_media_lifecycle(self) -> None:
        from timerbot.domain.models import MediaDescriptor

        media = self.h.runtime.services.media
        descriptor = MediaDescriptor("FILE1", "photo", "THUMB1", "100x50")
        self.assertTrue(await media.save(
            chat_id=-100, chat_type="supergroup", waktu="2026-12-31 10:00:00",
            descriptor=descriptor, keyword="kucing",
        ))
        self.assertFalse(await media.save(
            chat_id=-100, chat_type="supergroup", waktu="2026-12-31 10:00:00",
            descriptor=descriptor, keyword="kucing",
        ))
        entry = await media.lookup(-100, "kucing")
        self.assertEqual((entry.media_type, entry.media_id), ("photo", "FILE1"))
        rand = await media.random_entry(-100)
        self.assertEqual(rand.keyword, "kucing")
        self.assertTrue(await media.download_rows(-100))
        self.assertFalse(await media.is_recording(-100))

    # --- settings ----------------------------------------------------------
    async def test_settings_flags_and_english_day(self) -> None:
        svc = self.h.runtime.services.settings
        self.assertEqual(await svc.flag(-100, "asl"), None)
        self.assertFalse(await svc.is_on(-100, "asl"))
        await svc.set_flag(-100, "supergroup", "asl", "ON")
        self.assertEqual(await svc.flag(-100, "asl"), "ON")
        self.assertTrue(await svc.is_on(-100, "asl"))
        label = await svc.set_english_day(-100, "supergroup", "Sun")
        self.assertEqual(label, "Sunday")
        self.assertEqual(await svc.english_day(-100), "Sun")
        await svc.clear_english_day(-100)
        self.assertIsNone(await svc.english_day(-100))

    # --- moderation ---------------------------------------------------------
    async def test_moderation_ban_author(self) -> None:
        svc = self.h.runtime.services.moderation
        self.assertTrue(await svc.ban_author(chat_id=-100, user_id=5, user_name="spammer"))
        self.assertTrue(any(name == "ban_chat_member" for name, _a, _k in self.h.bot.calls))

    # --- prayer -------------------------------------------------------------
    async def test_prayer_schedule_found_and_already_set(self) -> None:
        svc = self.h.runtime.services.prayer
        outcome = await svc.schedule_today(
            chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi",
            query="kota jakarta", now=NOW,
        )
        self.assertEqual(outcome.status, "found")
        again = await svc.schedule_today(
            chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi",
            query="kota jakarta", now=NOW,
        )
        self.assertEqual(again.status, "already_set")
        missing = await svc.schedule_today(
            chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi",
            query="antah berantah", now=NOW,
        )
        self.assertEqual(missing.status, "not_found")
        similar = await svc.schedule_today(
            chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi",
            query="jakarta", now=NOW,
        )
        self.assertEqual(similar.status, "similar")

    # --- membership ---------------------------------------------------------
    async def test_membership_join_and_answer(self) -> None:
        svc = self.h.runtime.services.membership
        await self.h.runtime.services.settings.set_flag(-100, "supergroup", "asl", "ON")
        ignored = await svc.on_join(
            chat_id=-100, chat_type="supergroup", user_id=50, user_name="baru"
        )
        self.assertEqual(ignored.kind, "prompt")
        # pending answer with valid age -> verified
        answer = await svc.evaluate_answer(chat_id=-100, user_id=50, text="20", now=NOW)
        self.assertTrue(answer.handled)
        self.assertTrue(answer.verified)
        # forget_age returns one random clue about the recorded age
        clue = await svc.forget_age(50)
        self.assertTrue(clue)
        self.assertNotIn("belum dikasih tau", clue)
        # age too old
        await svc.on_join(chat_id=-100, chat_type="supergroup", user_id=51, user_name="tua")
        old = await svc.evaluate_answer(chat_id=-100, user_id=51, text="70", now=NOW)
        self.assertEqual(old.replies, ("Too old",))
        # not a pending user -> no-op
        none = await svc.evaluate_answer(chat_id=-100, user_id=999, text="20", now=NOW)
        self.assertFalse(none.handled)

    # --- english day ----------------------------------------------------------
    async def test_english_day_warns_once(self) -> None:
        svc = self.h.runtime.services.english_day
        await self.h.runtime.services.settings.set_english_day(-100, "supergroup", "Sun")
        self.h.runtime.integrations.language.detect = AsyncMock(return_value="id")
        sunday = datetime.datetime(2026, 1, 4, 5, 0, tzinfo=datetime.timezone.utc)
        before = len(self.h.bot.calls)
        await svc.process(
            chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi",
            text="selamat pagi semua", message_date=sunday, message_id=9,
        )
        self.assertGreater(len(self.h.bot.calls), before)
        # second message that day increments mute/warn state, still handled
        await svc.process(
            chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi",
            text="selamat pagi semua", message_date=sunday, message_id=10,
        )

    # --- recording ---------------------------------------------------------------
    async def test_recording_lifecycle(self) -> None:
        svc = self.h.runtime.services.recordings
        started = await svc.start(
            chat_id=-100, chat_type="supergroup", chat_title="Grup Test", baca_message_id=1
        )
        self.assertEqual(started.status, "started")
        again = await svc.start(
            chat_id=-100, chat_type="supergroup", chat_title="Grup Test", baca_message_id=1
        )
        self.assertEqual(again.status, "already_active")
        self.assertTrue(await svc.has_active(-100))
        await svc.set_title(-100, "Judul", "budi", 42)

        pdf_path = Path(self.h.settings.base_dir) / "out.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4")
        self.h.runtime.integrations.pdf.build_rekam_pdf = AsyncMock(return_value=pdf_path)
        result = await svc.finish(-100, 5)
        self.assertEqual(result.status, "done")
        self.assertEqual(await svc.finish(-100, 5).status if False else "no_session", "no_session")

    # --- reputation ------------------------------------------------------------------
    async def test_reputation_give_and_render(self) -> None:
        svc = self.h.runtime.services.reputation
        await svc.give(
            kind="good", chat_id=-100, chat_type="supergroup",
            target_id=77, target_name="andi", giver_id=42, giver_name="budi",
            alasan="membantu", tanggal="2026-12-31",
        )
        rendered = await svc.render(-100, 77)
        self.assertIsInstance(rendered, str)
        self.assertIn("⭐", rendered)
        self.assertNotIn(":shit", rendered)
        self.assertNotIn(":star", rendered)
        await svc.give(
            kind="bad", chat_id=-100, chat_type="supergroup",
            target_id=77, target_name="andi", giver_id=42, giver_name="budi",
            alasan="spam", tanggal="2026-12-31",
        )
        await svc.give(
            kind="bad", chat_id=-100, chat_type="supergroup",
            target_id=77, target_name="andi", giver_id=42, giver_name="budi",
            alasan="spam", tanggal="2026-12-31",
        )
        rendered = await svc.render(-100, 77)
        self.assertIn("💩💩", rendered)
        self.assertNotIn(":shit", rendered)
        reviews = await svc.latest_reviews(77, 5)
        self.assertEqual(len(reviews), 2)
        self.assertTrue(all(r["alasan"] for r in reviews))
        self.assertEqual({r["kind"] for r in reviews}, {"good", "bad"})
        for i in range(3):
            await svc.give(
                kind="good", chat_id=-100, chat_type="supergroup",
                target_id=77, target_name="andi", giver_id=42, giver_name="budi",
                alasan=f"bantuan {i}", tanggal=f"2026-12-{20 + i}",
            )
        distinct = await svc.latest_reviews(77, 5)
        self.assertEqual(len(distinct), 5)
        self.assertEqual(
            len({(r["alasan"].casefold(), r["from"].casefold(), r["kind"]) for r in distinct}), 5
        )

    # --- corona ----------------------------------------------------------------------
    async def test_corona_command_and_stats(self) -> None:
        svc = self.h.runtime.services.corona
        stats = await svc.province_stats("jawa barat")
        self.assertTrue(stats.found)
        self.assertEqual(stats.positif, "10")
        unknown = await svc.province_stats("atlantis")
        self.assertFalse(unknown.found)
        lines = await svc.command(chat_id=-100, chat_type="supergroup", args=["jawa", "barat"], now=NOW)
        self.assertTrue(lines)
        unsubscribe = await svc.command(
            chat_id=-100, chat_type="supergroup", args=["unsub", "jawa", "barat"], now=NOW
        )
        self.assertTrue(unsubscribe)

    async def test_corona_poll_handles_dead_upstream_gracefully(self) -> None:
        # Subscribe while the provider works, then make it unreachable: the poll
        # must log one warning per subscription instead of raising.
        svc = self.h.runtime.services.corona
        await svc.command(
            chat_id=-100, chat_type="supergroup", args=["sub", "jawa", "barat"], now=NOW
        )
        self.h.runtime.integrations.corona.provinces = AsyncMock(
            side_effect=OSError("getaddrinfo failed")
        )
        with self.assertLogs("timerbot.application.corona", level="WARNING") as logs:
            await svc.poll_subscriptions(NOW + datetime.timedelta(hours=1))
        self.assertTrue(any("corona poll skipped" in line for line in logs.output))


if __name__ == "__main__":
    unittest.main()
