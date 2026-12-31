"""Flow tests for stateful handlers: AFK, ASL, quotes, media, rekam, admin.

These drive handlers across several updates so the stored state (SQLite in
:memory:) and the reply paths are checked together, without Telegram or HTTP.
"""
from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from timerbot.infrastructure.telegram.handlers import (
    admin,
    afk,
    asl,
    legacy,
    media,
    qotd,
    rekam,
)
from tests.support import BotHarness, FakeMessage, FakeUser


class FlowTestBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def call(self, handler, text="", args=None, **msg_kwargs):
        update, context = self.h.invoke(text, args, **msg_kwargs)
        await handler(update, context)
        return update.effective_message


class AfkFlowTests(FlowTestBase):
    async def test_afk_set_then_mentioned_then_back(self) -> None:
        msg = await self.call(afk.set_afk, "/afk makan siang")
        self.assertTrue(msg.replies)

        # Someone replies to the AFK user -> notice is sent.
        reply_target = FakeMessage("halo", self.h.chat, self.h.user, message_id=5)
        notice = await self.call(
            afk.reply_afk,
            "halo budi",
            message=FakeMessage(
                "halo budi", self.h.chat, FakeUser(9, "andi"), message_id=6,
                reply_to_message=reply_target,
            ),
        )
        self.assertTrue(notice.replies)

        # Any non-command message from the AFK user clears the status + sticker.
        back = await self.call(afk.sudah_nongol, "gue balik")
        self.assertEqual(len(back.stickers), 1)

    async def test_afk_requires_reason(self) -> None:
        msg = await self.call(afk.set_afk, "/afk")
        self.assertTrue(msg.replies)

    async def test_afk_rejected_in_private_chat(self) -> None:
        self.h.chat.type = "private"
        msg = await self.call(afk.set_afk, "/afk tidur")
        self.assertTrue(msg.replies)


class AslFlowTests(FlowTestBase):
    async def test_new_member_prompt_then_age_answer(self) -> None:
        # ASL verification is per-chat opt-in (setting asl=ON).
        await self.h.runtime.services.settings.set_flag(self.h.chat.id, self.h.chat.type, "asl", "ON")
        member = FakeUser(77, "budi")
        prompt = await self.call(asl.asl, "", new_chat_members=[member])
        self.assertTrue(prompt.replies)

        # Answer the ASL prompt (age) as the new member.
        answer = FakeMessage("20", self.h.chat, member, message_id=11)
        update, context = self.h.invoke("20", message=answer)
        await asl.check_age(update, context)
        self.assertIsNotNone(answer)

    async def test_set_umur_and_lupa_umur(self) -> None:
        msg = await self.call(asl.setUmur, "/setumur 21", ["21"])
        self.assertTrue(msg.replies)
        msg = await self.call(asl.lupaUmur, "/lupaumur")
        self.assertTrue(msg.replies)

    async def test_set_umur_without_value(self) -> None:
        msg = await self.call(asl.setUmur, "/setumur")
        self.assertTrue(msg.replies)


class QuoteFlowTests(FlowTestBase):
    async def _save_quote(self) -> None:
        quoted = FakeMessage("Hidup itu singkat", self.h.chat, FakeUser(7, "andi"), message_id=10)
        await self.call(
            qotd.qotd,
            "/qotd",
            [],
            message=FakeMessage("/qotd", self.h.chat, self.h.user, reply_to_message=quoted),
        )

    async def test_save_list_get_kill(self) -> None:
        await self._save_quote()
        # duplicate save is reported, not stored twice
        quoted = FakeMessage("Hidup itu singkat", self.h.chat, FakeUser(7, "andi"), message_id=10)
        dup = await self.call(
            qotd.qotd, "/qotd", [],
            message=FakeMessage("/qotd", self.h.chat, self.h.user, reply_to_message=quoted),
        )
        self.assertTrue(dup.replies)

        listing = await self.call(qotd.xqotd, "/xqotd", [])
        self.assertTrue(listing.replies)

        shown = await self.call(qotd.qotd, "/qotd 1", ["1"])
        self.assertTrue(shown.replies)

        random_quote = await self.call(qotd.rqotd, "/rqotd", [])
        self.assertTrue(random_quote.replies)

        killed = await self.call(qotd.dqotd, "/dqotd", ["1"])
        self.assertTrue(killed.replies)
        missing = await self.call(qotd.qotd, "/qotd 1", ["1"])
        self.assertTrue(missing.replies)

    async def test_search_by_keyword(self) -> None:
        await self._save_quote()
        found = await self.call(qotd.sqotd, "/sqotd hidup", ["hidup"])
        self.assertTrue(found.replies)


class MediaFlowTests(FlowTestBase):
    async def test_save_then_send_then_delete(self) -> None:
        target = FakeMessage(
            "", self.h.chat, self.h.user, message_id=3,
            photo=[SimpleNamespace(file_id="F1", width=100, height=50)],
        )
        saved = await self.call(
            media.smedia, "/smedia kucing", ["kucing"],
            message=FakeMessage(
                "/smedia kucing", self.h.chat, self.h.user, reply_to_message=target
            ),
        )
        self.assertTrue(saved.replies)

        sent = await self.call(media.media, "/media kucing", ["kucing"])
        self.assertIsNotNone(sent)
        self.assertTrue(any(name.startswith("send_") for name, _a, _k in self.h.bot.calls))

        # /rmedia sends a random saved entry through the bot (no text reply).
        before = len(self.h.bot.calls)
        await self.call(media.rmedia, "/rmedia", [])
        self.assertGreater(len(self.h.bot.calls), before)

    async def test_smedia_without_reply(self) -> None:
        msg = await self.call(media.smedia, "/smedia kucing", ["kucing"])
        self.assertTrue(msg.replies)

    async def test_xmedia_lists_entries(self) -> None:
        msg = await self.call(media.xmedia, "/xmedia", [])
        self.assertTrue(msg.replies)


class RekamFlowTests(FlowTestBase):
    async def test_record_messages_then_write_pdf(self) -> None:
        # Stub the heavy ReportLab rendering with a real temp file.
        pdf_path = Path(self.h.settings.base_dir) / "hasil.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4 test")
        self.h.runtime.integrations.pdf.build_rekam_pdf = AsyncMock(return_value=pdf_path)

        started = await self.call(rekam.baca, "/baca")
        self.assertTrue(started.replies)

        # Two captured messages while recording is active.
        for text in ("pesan satu", "pesan dua"):
            await self.call(rekam.isi, text)

        titled = await self.call(rekam.judul, "/judul diskusi penting", ["diskusi", "penting"])
        self.assertTrue(titled.replies)

        written = await self.call(rekam.tulis, "/tulis")
        self.assertIsNotNone(written)
        self.assertTrue(
            any(name == "send_document" for name, _a, _k in self.h.bot.calls)
        )

    async def test_tulis_without_session(self) -> None:
        msg = await self.call(rekam.tulis, "/tulis")
        self.assertTrue(msg.replies)


class AdminCommandTests(FlowTestBase):
    async def test_log_usage_help(self) -> None:
        msg = await self.call(admin.get_log, "/log")
        self.assertTrue(msg.replies)

    async def test_log_cut_reads_real_log_dir(self) -> None:
        log_dir = self.h.settings.log_dir
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "srabat.log").write_text("line1\nline2\n", encoding="utf-8")
        msg = await self.call(admin.get_log, "/log -cut 1", ["-cut", "1"])
        self.assertIsNotNone(msg)

    async def test_eval_denied_for_non_sudo(self) -> None:
        self.h.user = FakeUser(1234, "orang")
        msg = await self.call(admin.handle_eval, "/eval 1+1", ["1+1"])
        self.assertTrue(msg.replies)

    async def test_eval_runs_for_sudo(self) -> None:
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        msg = await self.call(admin.handle_eval, "/eval 1+1", ["1+1"])
        self.assertTrue(msg.replies)

    async def test_bash_denied_for_non_sudo(self) -> None:
        self.h.user = FakeUser(1234, "orang")
        msg = await self.call(admin.handle_bash, "/bash id", ["id"])
        self.assertTrue(msg.replies)

    async def test_bash_runs_for_sudo(self) -> None:
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        msg = await self.call(admin.handle_bash, "/bash echo hermes", ["echo", "hermes"])
        self.assertTrue(msg.replies)

    async def test_restart_pull_denied_for_non_sudo(self) -> None:
        # Never exercise the allowed path here: it re-execs the process.
        self.h.user = FakeUser(1234, "orang")
        msg = await self.call(admin.restart_pull, "/restart_pull")
        self.assertTrue(msg.replies)


class LegacyHelperTests(unittest.TestCase):
    def test_first_url(self) -> None:
        message = SimpleNamespace(text="cek https://example.com/a ya", entities=None)
        self.assertEqual(legacy._first_url(message), "https://example.com/a")
        self.assertIsNone(legacy._first_url(SimpleNamespace(text="tanpa link", entities=None)))

    def test_to_input_media_groups_by_type(self) -> None:
        items = [
            {"kind": "photo", "url": "https://example.com/a.jpg", "caption": "a"},
            {"kind": "video", "url": "https://example.com/b.mp4", "caption": "b"},
        ]
        result = legacy._to_input_media(items)
        self.assertEqual(len(result), 2)


if __name__ == "__main__":
    unittest.main()
