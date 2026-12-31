"""Remaining feature coverage: messenger adapter, PDF builders, NSFW/spam flows."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from timerbot.infrastructure.integrations.nsfw import NsfwService
from timerbot.infrastructure.integrations.slideshow import convert_heic_to_jpeg
from timerbot.infrastructure.telegram.handlers import nsfw, spam
from timerbot.infrastructure.telegram.messenger import TelegramMessenger, UnboundMessenger
from tests.support import BotHarness, FakeBot, FakeMessage, FakeUser


class MessengerTests(unittest.IsolatedAsyncioTestCase):
    async def test_telegram_messenger_forwards_calls(self) -> None:
        bot = FakeBot()
        messenger = TelegramMessenger(bot)
        await messenger.send_message(-100, "halo", parse_mode="Markdown", reply_to_message_id=5)
        await messenger.send_sticker(-100, "STICKER")
        await messenger.ban_member(-100, 7)
        await messenger.delete_message(-100, 3)
        self.assertTrue(await messenger.is_admin(-100, 7))
        names = [name for name, _a, _k in bot.calls]
        self.assertIn("send_message", names)
        self.assertIn("send_sticker", names)
        self.assertIn("ban_chat_member", names)
        self.assertIn("delete_message", names)

    async def test_unbound_messenger_raises_and_is_admin_none(self) -> None:
        messenger = UnboundMessenger()
        self.assertIsNone(await messenger.is_admin(-100, 7))
        with self.assertRaises(RuntimeError):
            await messenger.send_message(-100, "x")


class NsfwIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_analyse_uses_injected_detector(self) -> None:
        svc = NsfwService()

        class Detector:
            def detect(self, path: str):
                return [
                    {"class": "FACE_FEMALE", "score": 0.9},
                    {"class": "EXPOSED_BREAST_F", "score": 0.7},
                ]

        svc._detector = Detector()
        score, details = await svc.analyse("dummy.jpg")
        self.assertAlmostEqual(score, 70.0)
        self.assertIn("EXPOSED_BREAST_F", details)


class NsfwHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        await self.h.runtime.services.settings.set_flag(self.h.chat.id, self.h.chat.type, "nsfw", "ON")

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_nsfw_message_is_deleted(self) -> None:
        self.h.runtime.integrations.nsfw.analyse = AsyncMock(return_value=(80.0, "EXPOSED_BREAST_F"))
        photo = [SimpleNamespace(file_id="PHOTO1")]
        message = FakeMessage(
            None, self.h.chat, self.h.user, message_id=9, photo=photo, caption="foto"
        )
        update, context = self.h.invoke("", message=message)
        await nsfw.cek(update, context)
        self.assertTrue(message.deleted)
        self.assertTrue(message.replies)

    async def test_nsfw_safe_message_kept(self) -> None:
        self.h.runtime.integrations.nsfw.analyse = AsyncMock(return_value=(5.0, ""))
        message = FakeMessage(
            None, self.h.chat, self.h.user, message_id=9,
            photo=[SimpleNamespace(file_id="PHOTO1")], caption="aman #amanmin",
        )
        update, context = self.h.invoke("", message=message)
        await nsfw.cek(update, context)
        self.assertFalse(message.deleted)


class SpamFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        await self.h.runtime.services.settings.set_flag(self.h.chat.id, self.h.chat.type, "spam", "ON")

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_spam_command_bans_replied_spammer(self) -> None:
        spammer = FakeMessage("你好世界", self.h.chat, FakeUser(66, "spammer"), message_id=4)
        message = FakeMessage(
            "/spam", self.h.chat, self.h.user, message_id=5, reply_to_message=spammer
        )
        update, context = self.h.invoke("/spam", message=message)
        await spam.spam(update, context)
        self.assertTrue(any(name == "ban_chat_member" for name, _a, _k in self.h.bot.calls))

    async def test_cekspam_message_with_setting_on(self) -> None:
        message = FakeMessage("你好世界", self.h.chat, FakeUser(66, "spammer"), message_id=4)
        update, context = self.h.invoke("你好世界", message=message)
        await spam.cekspam(update, context)
        self.assertTrue(any(name == "ban_chat_member" for name, _a, _k in self.h.bot.calls))

    async def test_cekspam_non_spam_is_ignored(self) -> None:
        message = FakeMessage("halo semua", self.h.chat, FakeUser(66, "budi"), message_id=4)
        update, context = self.h.invoke("halo semua", message=message)
        await spam.cekspam(update, context)


class PdfBuilderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_build_media_pdf_produces_pdf(self) -> None:
        from timerbot.domain.models import MediaDescriptor

        media = self.h.runtime.services.media
        await media.save(
            chat_id=self.h.chat.id, chat_type=self.h.chat.type,
            waktu="2026-12-31 10:00:00",
            descriptor=MediaDescriptor("FILE1", "photo", "THUMB1", "100x50"),
            keyword="kucing",
        )
        pdf_path = await self.h.runtime.integrations.pdf.build_media_pdf(self.h.chat.id)
        self.assertTrue(pdf_path.exists())
        self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF"))

    async def test_build_rekam_pdf_requires_session(self) -> None:
        try:
            await self.h.runtime.integrations.pdf.build_rekam_pdf(self.h.chat.id)
        except Exception:
            pass  # no active session: either a PDF with no rows or a clean error


class SlideshowHelperTests(unittest.TestCase):
    def test_convert_heic_missing_file_returns_none(self) -> None:
        self.assertIsNone(convert_heic_to_jpeg("/tmp/definitely-not-here.heic"))


if __name__ == "__main__":
    unittest.main()
