"""Tests for the reputation certificate (``/sertifikat``) and cross-group totals."""
from __future__ import annotations

import unittest
from unittest.mock import AsyncMock

from timerbot.application.reputation import ReputationService
from timerbot.infrastructure.certificate import render_certificate
from timerbot.infrastructure.telegram.handlers import reputasi
from tests.support import BotHarness, FakeChat, FakeMessage, FakeUser


class CertificateRenderTests(unittest.TestCase):
    def test_render_certificate_png(self) -> None:
        png = render_certificate("Budi Santoso", 12, 2, "Ahli", 3, "02 January 2027")
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertGreater(len(png), 3000)

    def test_tiers(self) -> None:
        self.assertEqual(ReputationService.tier(0, 0), "Anggota Biasa")
        self.assertEqual(ReputationService.tier(1, 0), "Anggota Baik")
        self.assertEqual(ReputationService.tier(12, 2), "Ahli")
        self.assertEqual(ReputationService.tier(60, 0), "Legenda")
        self.assertEqual(ReputationService.tier(0, 5), "Perusak")


class SertifikatHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_sertifikat_cross_group_totals(self) -> None:
        for chat_id, good, bad in ((-100, 1, 0), (-200, 1, 0), (-200, 0, 1)):
            await self.h.db.execute(
                "INSERT INTO reputasi (tanggal, chat_id, chat_type, user_id, user_name, "
                "reputasi_good, reputasi_bad, alasan, user_id_from, user_name_from) "
                "VALUES ('2027-01-02', ?, 'supergroup', 777, 'budi', ?, ?, 'alasan', 1, 'a')",
                (chat_id, good, bad),
            )
        target = FakeUser(777, "budi")
        reply = FakeMessage("pesan", FakeChat(-100), target)
        message = FakeMessage("", FakeChat(-100), FakeUser(42, "pemberi"), reply_to_message=reply)
        message.reply_photo = AsyncMock()
        self.h.chat = message.chat
        self.h.user = message.from_user
        update, context = self.h.invoke("/sertifikat", message=message)
        await reputasi.sertifikat(update, context)
        message.reply_photo.assert_awaited_once()
        kwargs = message.reply_photo.await_args.kwargs
        self.assertIn("Anggota Baik", kwargs["caption"])
        self.assertIn("⭐ 2", kwargs["caption"])
        self.assertIn("💩 1", kwargs["caption"])
        self.assertIn("lintas 2 grup", kwargs["caption"])
        self.assertTrue(kwargs["photo"].getvalue().startswith(b"\x89PNG"))

    async def test_sertifikat_self_without_reply(self) -> None:
        me = FakeUser(42, "budi")
        message = FakeMessage("", FakeChat(-100), me)
        message.reply_photo = AsyncMock()
        self.h.chat = message.chat
        self.h.user = me
        update, context = self.h.invoke("/sertifikat", message=message)
        await reputasi.sertifikat(update, context)
        message.reply_photo.assert_awaited_once()
        caption = message.reply_photo.await_args.kwargs["caption"]
        self.assertIn("Anggota Biasa", caption)
        self.assertIn("lintas 0 grup", caption)


class SertifikatUsernameTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_sertifikat_username_arg_via_get_chat_member(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        chat = FakeChat(-100)
        self.h.chat = chat
        self.h.user = FakeUser(42, "pemberi")
        self.h.bot.get_chat_member = AsyncMock(
            return_value=SimpleNamespace(user=FakeUser(777, "riko"))
        )
        message = FakeMessage("", chat, self.h.user)
        message.reply_photo = AsyncMock()
        update, context = self.h.invoke("/sertifikat @rikoarianto", ["@rikoarianto"], message=message)
        await reputasi.sertifikat(update, context)
        message.reply_photo.assert_awaited_once()
        self.h.bot.get_chat_member.assert_awaited_once_with(-100, "rikoarianto")
        self.assertIn("riko", message.reply_photo.await_args.kwargs["caption"])

    async def test_sertifikat_username_falls_back_to_db(self) -> None:
        from unittest.mock import AsyncMock

        await self.h.db.execute(
            "INSERT INTO reputasi (tanggal, chat_id, chat_type, user_id, user_name, "
            "reputasi_good, reputasi_bad, alasan, user_id_from, user_name_from) "
            "VALUES ('2027-01-02', -100, 'supergroup', 777, 'rikoarianto', 3, 0, 'ok', 1, 'a')"
        )
        chat = FakeChat(-100)
        self.h.chat = chat
        self.h.user = FakeUser(42, "pemberi")

        async def failing(chat_id, username):
            raise Exception("user not found")

        self.h.bot.get_chat_member = failing
        message = FakeMessage("", chat, self.h.user)
        message.reply_photo = AsyncMock()
        update, context = self.h.invoke("/sertifikat @rikoarianto", ["@rikoarianto"], message=message)
        await reputasi.sertifikat(update, context)
        message.reply_photo.assert_awaited_once()
        caption = message.reply_photo.await_args.kwargs["caption"]
        self.assertIn("Terpelajar", caption)
        self.assertIn("⭐ 3", caption)

class SertifikatNicknameTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_sertifikat_username_shows_nickname(self) -> None:
        from unittest.mock import AsyncMock

        await self.h.db.execute(
            "INSERT INTO reputasi (tanggal, chat_id, chat_type, user_id, user_name, "
            "reputasi_good, reputasi_bad, alasan, user_id_from, user_name_from, username) "
            "VALUES ('2027-01-02', -100, 'supergroup', 777, 'Riko Arianto', 3, 0, 'ok', 1, 'a', 'rikoarianto')"
        )
        chat = FakeChat(-100)
        self.h.chat = chat
        self.h.user = FakeUser(42, "pemberi")

        async def failing(chat_id, username):
            raise Exception("not admin")

        self.h.bot.get_chat_member = failing
        message = FakeMessage("", chat, self.h.user)
        message.reply_photo = AsyncMock()
        update, context = self.h.invoke("/sertifikat @rikoarianto", ["@rikoarianto"], message=message)
        await reputasi.sertifikat(update, context)
        caption = message.reply_photo.await_args.kwargs["caption"]
        self.assertIn("Riko Arianto", caption)
        self.assertNotIn("@rikoarianto", caption.split("—")[1].split("\n")[0])

    def test_with_media_refs_prefixes_tg_links(self) -> None:
        from timerbot.infrastructure.telegram.rich import _with_media_refs

        media = [
            {"id": "m0", "media": {"type": "video", "media": "attach://m0"}},
            {"id": "m1", "media": {"type": "photo", "media": "https://x/y.jpg"}},
        ]
        text = _with_media_refs("**cap**\n\n> body", media)
        self.assertTrue(text.startswith("<tg-slideshow>"))
        self.assertIn("![media](tg://video?id=m0)", text)
        self.assertIn("![media](tg://photo?id=m1)", text)
        self.assertIn("</tg-slideshow>", text)
        self.assertIn("**cap**", text)
        single = _with_media_refs("cap", media[:1])
        self.assertTrue(single.startswith("![media](tg://video?id=m0)\n"))

if __name__ == "__main__":
    unittest.main()
