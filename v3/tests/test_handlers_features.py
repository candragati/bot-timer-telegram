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
    example,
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

    async def test_help_commands_use_rich_message(self) -> None:
        from unittest.mock import patch

        posted: list[dict] = []

        class FakeResponse:
            def json(self):
                return {"ok": True, "result": {"message_id": 1}}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None):
                posted.append(json)
                return FakeResponse()

        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=FakeClient(),
        ):
            for handler in (
                bantuan.help,
                bantuan.help_timer,
                bantuan.help_qotd,
                bantuan.help_jadwal_sholat,
            ):
                await self.call(handler)
        self.assertEqual(len(posted), 4)
        for payload in posted:
            self.assertIn("markdown", payload["rich_message"])
            self.assertNotIn("html", payload["rich_message"])

    async def test_help_falls_back_to_plain_reply_when_rich_rejected(self) -> None:
        from unittest.mock import patch

        class FakeResponse:
            def json(self):
                return {"ok": False, "description": "Bad Request: rich_message invalid"}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None):
                return FakeResponse()

        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=FakeClient(),
        ):
            msg = await self.call(bantuan.help)
        self.assertEqual(len(msg.replies), 1)
        self.assertIn("/set <durasi> <pesan>", msg.replies[0])
        self.assertIn("/ex_rich_text", msg.replies[0])

    def test_help_lists_every_registered_command(self) -> None:
        import pathlib
        import tempfile

        from timerbot.app import build_application
        from timerbot.config import Settings

        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            app = build_application(
                Settings(
                    token="1:T", base_dir=base, db_path=base / "d", log_dir=base / "l",
                    gambar_dir=base / "g", static_dir=base / "s",
                )
            )
            commands = {
                command
                for handlers in app.handlers.values()
                for handler in handlers
                if hasattr(handler, "commands")
                for command in handler.commands
            }
        missing = sorted(command for command in commands if f"/{command}" not in bantuan.HELP_MARKDOWN)
        self.assertEqual(missing, [])

    def test_help_tables_are_well_formed(self) -> None:
        for name, text in (
            ("HELP_MARKDOWN", bantuan.HELP_MARKDOWN),
            ("HELP_TIMER_MARKDOWN", bantuan.HELP_TIMER_MARKDOWN),
            ("HELP_QOTD_MARKDOWN", bantuan.HELP_QOTD_MARKDOWN),
            ("HELP_SHOLAT_MARKDOWN", bantuan.HELP_SHOLAT_MARKDOWN),
        ):
            lines = text.splitlines()
            blocks: list[tuple[int, list[str]]] = []
            start = None
            current: list[str] = []
            for index, line in enumerate(lines):
                if line.startswith("|"):
                    if start is None:
                        start = index
                    current.append(line)
                elif current:
                    blocks.append((start, current))
                    start, current = None, []
            if current:
                blocks.append((start or 0, current))
            self.assertTrue(blocks, name)
            for start_index, block in blocks:
                # rich Markdown needs a blank line before a table, rows adjacent
                self.assertEqual(lines[start_index - 1].strip(), "", (name, block[0]))
                self.assertRegex(block[1], r"^\|(:-+:?\|)+$", (name, block[1]))
                columns = block[0].count("|")
                for row in block[1:]:
                    self.assertEqual(row.count("|"), columns, (name, row))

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

    async def test_corstat_without_args_returns_usage(self) -> None:
        msg = await self.call(kawal_corona.corstat, "/corstat", [])
        self.assertTrue(msg.replies)
        self.assertIn("/corstat <provinsi>", msg.replies[0])

    async def test_berita_command(self) -> None:
        msg = await self.call(berita.berita, "/berita")
        self.assertTrue(msg.replies)

    async def test_lupa_umur(self) -> None:
        msg = await self.call(asl.lupaUmur, "/lupaumur")
        self.assertTrue(msg.replies)

    async def test_set_umur(self) -> None:
        msg = await self.call(asl.setUmur, "/setumur 20", ["20"])
        self.assertTrue(msg.replies)


class ExampleCommandTests(HandlerTestBase):
    async def test_rich_text_posts_send_rich_message(self) -> None:
        from unittest.mock import patch

        posted: list[dict] = []

        class FakeResponse:
            def json(self):
                return {"ok": True, "result": {"message_id": 1}}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None):
                posted.append({"url": url, "json": json})
                return FakeResponse()

        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=FakeClient(),
        ):
            await self.call(example.rich_text)
        self.assertEqual(len(posted), 1)
        self.assertIn("/sendRichMessage", posted[0]["url"])
        self.assertIn("rich_message", posted[0]["json"])
        self.assertIn("markdown", posted[0]["json"]["rich_message"])
        self.assertNotIn("html", posted[0]["json"]["rich_message"])  # exactly one content field

    async def test_rich_html_posts_html_field(self) -> None:
        from unittest.mock import patch

        posted: list[dict] = []

        class FakeResponse:
            def json(self):
                return {"ok": True, "result": {"message_id": 1}}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None):
                posted.append(json)
                return FakeResponse()

        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=FakeClient(),
        ):
            await self.call(example.rich_html)
        self.assertIn("html", posted[0]["rich_message"])

    async def test_rich_message_rejection_is_reported(self) -> None:
        from unittest.mock import patch

        class FakeResponse:
            def json(self):
                return {"ok": False, "description": "Bad Request: rich_message invalid"}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None):
                return FakeResponse()

        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=FakeClient(),
        ):
            msg = await self.call(example.rich_text)
        self.assertTrue(msg.replies)
        self.assertIn("rich_message invalid", msg.replies[0])

    async def test_legacy_html_uses_parse_mode(self) -> None:
        msg = await self.call(example.rich_html_legacy)
        self.assertTrue(msg.replies)
        self.assertEqual(msg.reply_kwargs[0].get("parse_mode"), "HTML")

    async def test_button_sends_inline_keyboard(self) -> None:
        msg = await self.call(example.button)
        keyboard = msg.reply_kwargs[0].get("reply_markup")
        self.assertIsNotNone(keyboard)
        callbacks = [b.callback_data for row in keyboard.inline_keyboard for b in row if b.callback_data]
        self.assertIn("ex:ok", callbacks)
        self.assertIn("ex:arg:42", callbacks)

    async def test_markup_uses_markdown(self) -> None:
        msg = await self.call(example.markup)
        self.assertEqual(msg.reply_kwargs[0].get("parse_mode"), "Markdown")

    async def test_poll_dice_location_go_through_bot(self) -> None:
        for handler, expected in (
            (example.poll, "send_poll"),
            (example.dice, "send_dice"),
            (example.location, "send_location"),
        ):
            before = len(self.h.bot.calls)
            await self.call(handler)
            names = [name for name, _a, _k in self.h.bot.calls[before:]]
            self.assertEqual(names, [expected])

    async def test_button_callback_answers_query(self) -> None:
        answered: list = []

        async def answer(text=None, **kwargs):
            answered.append(text)

        query = SimpleNamespace(data="ex:arg:42", answer=answer)
        update = SimpleNamespace(callback_query=query, effective_message=None)
        await example.button_callback(update, self.h.context())
        self.assertEqual(answered, ["Callback arg: 42"])

    async def test_button_callback_ignores_unrelated_data(self) -> None:
        answered: list = []

        async def answer(text=None, **kwargs):
            answered.append(text)

        update = SimpleNamespace(
            callback_query=SimpleNamespace(data="other", answer=answer), effective_message=None
        )
        await example.button_callback(update, self.h.context())
        self.assertEqual(answered, [None])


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


class HelpTrayTests(unittest.TestCase):
    def test_help_is_folded_into_details_tray_with_tables(self) -> None:
        from timerbot.infrastructure.telegram.handlers import bantuan

        wrapped = bantuan.wrap_in_tray(bantuan.HELP_MARKDOWN)
        head, _, rest = wrapped.partition("\n\n")
        self.assertEqual(head, bantuan.HELP_MARKDOWN.split("\n", 1)[0])
        self.assertTrue(rest.startswith("<details><summary>"))
        self.assertTrue(rest.rstrip().endswith("</details>"))
        # tables stay inside the tray untouched
        self.assertIn("| Perintah | Fungsi |", rest)
        self.assertIn("|:---|:---|", rest)
        self.assertIn("/setting", rest)
        # every registered command is still listed
        self.assertIn("/ping", wrapped)

    def test_wrap_in_tray_passthrough_without_body(self) -> None:
        from timerbot.infrastructure.telegram.handlers import bantuan

        self.assertEqual(bantuan.wrap_in_tray("**only header**"), "**only header**")

if __name__ == "__main__":
    unittest.main()
