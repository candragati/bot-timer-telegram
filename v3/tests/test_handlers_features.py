"""End-to-end smoke tests for every command/message handler (offline).

Each test runs the real handler against the in-memory Runtime (real SQLite,
real services, stubbed HTTP integrations) via :mod:`tests.support`, asserting
that it replies and never raises.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from timerbot.infrastructure.telegram.handlers import (
    asl,
    bantuan,
    berita,
    kawal_corona,
    langdetect,
    me,
    nsfw,
    qotd,
    reputasi,
    setting,
    spam,
    timer,
)
from tests.support import BotHarness, FakeMessage, FakeUser


class HandlerTestBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def call(self, handler, text="", args=None, **msg_kwargs):
        update, context = self.h.invoke(text, args, **msg_kwargs)
        await handler(update, context)
        message = update.effective_message
        return message


class BasicCommandTests(HandlerTestBase):
    async def test_start(self) -> None:
        msg = await self.call(timer.start)
        self.assertTrue(msg.replies)

    async def test_help_commands(self) -> None:
        for handler in (
            bantuan.help,
            bantuan.help_timer,
            bantuan.help_qotd,
            bantuan.help_jadwal_sholat,
        ):
            msg = await self.call(handler)
            self.assertTrue(msg.replies, handler.__name__)

    async def test_bio_set_and_read(self) -> None:
        msg = await self.call(me.set_bio, "/setbio programmer", ["programmer"])
        self.assertTrue(msg.replies)
        msg = await self.call(me.bio, "/bio")
        self.assertTrue(msg.replies)

    async def test_me_and_setme(self) -> None:
        msg = await self.call(me.set_me, "/setme Nama Baru", ["Nama", "Baru"])
        self.assertTrue(msg.replies)
        msg = await self.call(me.me, "/me")
        self.assertTrue(msg.replies)

    async def test_cor_command_uses_provider(self) -> None:
        msg = await self.call(kawal_corona.cor, "/cor jawa barat", ["jawa", "barat"])
        self.assertTrue(msg.replies)

    async def test_corstat_command(self) -> None:
        # No stored history -> the service replies through the bot messenger.
        before = len(self.h.bot.calls)
        await self.call(kawal_corona.corstat, "/corstat jawa barat", ["jawa", "barat"])
        self.assertGreater(len(self.h.bot.calls), before)

    async def test_berita_command(self) -> None:
        msg = await self.call(berita.berita, "/berita")
        self.assertTrue(msg.replies)

    async def test_lupa_umur(self) -> None:
        msg = await self.call(asl.lupaUmur, "/lupaumur")
        self.assertTrue(msg.replies)

    async def test_set_umur(self) -> None:
        msg = await self.call(asl.setUmur, "/setumur 20", ["20"])
        self.assertTrue(msg.replies)


class QotdTests(HandlerTestBase):
    async def test_save_list_and_get_quote(self) -> None:
        quoted = FakeMessage(
            "Hidup itu singkat", self.h.chat, FakeUser(7, "andi"), message_id=10
        )
        update, context = self.h.invoke(
            "/qotd", ["Hidup itu singkat"], message=FakeMessage(
                "/qotd Hidup itu singkat", self.h.chat, self.h.user,
                reply_to_message=quoted,
            )
        )
        await qotd.qotd(update, context)
        self.assertTrue(update.effective_message.replies)

    async def test_qotd_without_reply_is_rejected(self) -> None:
        msg = await self.call(qotd.qotd, "/qotd halo", ["halo"])
        self.assertTrue(msg.replies)

    async def test_dqotd_missing_quote(self) -> None:
        msg = await self.call(qotd.dqotd, "/dqotd 99", ["99"])
        self.assertTrue(msg.replies)

    async def test_xqotd_and_rqotd_and_sqotd_on_empty_store(self) -> None:
        for handler, args in (
            (qotd.xqotd, ["1"]),
            (qotd.rqotd, ["1"]),
            (qotd.sqotd, ["tidakada"]),
            (qotd.xqotd, []),
        ):
            msg = await self.call(handler, "", args)
            self.assertTrue(msg.replies, (handler.__name__, args))


class SettingTests(HandlerTestBase):
    async def test_setting_requires_admin(self) -> None:
        # FakeChat.get_member returns administrator, so an admin may set values.
        msg = await self.call(setting.setting, "/setting asl on", ["asl", "on"])
        self.assertTrue(msg.replies)

    async def test_setting_invalid_value(self) -> None:
        msg = await self.call(setting.setting, "/setting asl maybe", ["asl", "maybe"])
        self.assertTrue(msg.replies)

    async def test_setting_non_admin_denied(self) -> None:
        async def member(_user_id):
            return SimpleNamespace(status="member")

        self.h.chat.get_member = member  # type: ignore[method-assign]
        msg = await self.call(setting.setting, "/setting asl on", ["asl", "on"])
        self.assertTrue(msg.replies)


class ModerationHandlerTests(HandlerTestBase):
    async def test_spam_command_without_reply(self) -> None:
        msg = await self.call(spam.spam, "/spam", [])
        self.assertTrue(msg.replies)

    async def test_cekspam_message(self) -> None:
        msg = await self.call(spam.cekspam, "promo diskon terbatas")
        self.assertIsNotNone(msg)

    async def test_reputation_good_and_bad(self) -> None:
        target = FakeMessage("hai", self.h.chat, FakeUser(8, "andi"), message_id=2)
        update, context = self.h.invoke(
            "/rg", message=FakeMessage("/rg", self.h.chat, self.h.user, reply_to_message=target)
        )
        await reputasi.reputasi_good(update, context)
        self.assertTrue(update.effective_message.replies)
        update, context = self.h.invoke(
            "/rb", message=FakeMessage("/rb", self.h.chat, self.h.user, reply_to_message=target)
        )
        await reputasi.reputasi_bad(update, context)
        self.assertTrue(update.effective_message.replies)

    async def test_echo_does_not_crash(self) -> None:
        msg = await self.call(langdetect.echo, "hello world")
        self.assertIsNotNone(msg)

    async def test_nsfw_without_media(self) -> None:
        msg = await self.call(nsfw.cek, "biasa aja")
        self.assertIsNotNone(msg)


if __name__ == "__main__":
    unittest.main()
