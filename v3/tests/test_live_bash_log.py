"""Tests for the live rich status message and the streaming /bash command.

``/bash`` used to reply with whatever the command printed once it finished;
the status message is now edited in place while the command runs, rendered as a
Bot API 10.1 rich message (32 768 char ceiling) and throttled so Telegram flood
limits cannot be triggered by chatty commands.
"""
from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from timerbot.infrastructure.telegram import live
from timerbot.infrastructure.telegram.handlers import admin
from tests.support import BotHarness, FakeUser


class _FakeContext:
    def __init__(self, bot):
        self.bot = bot


class _FakeBot:
    """Minimal bot: records send_message/edit_message_text/delete_message."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.edits: list[dict] = []
        self.deleted: list[dict] = []
        self._id = 500
        self.fail_edit = False

    async def send_message(self, **kwargs):
        self._id += 1
        self.sent.append(kwargs)
        return type("Msg", (), {"message_id": self._id})()

    async def edit_message_text(self, **kwargs):
        if self.fail_edit:
            raise RuntimeError("flood")
        self.edits.append(kwargs)
        return True

    async def delete_message(self, **kwargs):
        self.deleted.append(kwargs)
        return True


class LiveRichMessageTests(unittest.IsolatedAsyncioTestCase):
    async def test_starts_as_rich_message_then_edits_in_place(self) -> None:
        bot = _FakeBot()
        context = _FakeContext(bot)
        rich_calls: list[dict] = []
        rich_edits: list[dict] = []

        async def fake_send(context, chat_id, *, markdown=None, html=None):
            rich_calls.append({"chat_id": chat_id, "markdown": markdown})
            return True, "", 777

        async def fake_edit(context, chat_id, message_id, *, markdown=None, html=None):
            rich_edits.append({"chat_id": chat_id, "message_id": message_id, "markdown": markdown})
            return True, ""

        with patch.object(live, "send_rich_message", side_effect=fake_send), patch.object(
            live, "edit_rich", side_effect=fake_edit
        ):
            view = live.LiveRichMessage(context, -100)
            await view.start("**$ cmd**\n\nmulai")
            await view.finish("**$ cmd**\n\nselesai")
        self.assertEqual(len(rich_calls), 1)
        self.assertEqual(rich_calls[0]["chat_id"], -100)
        self.assertEqual(len(rich_edits), 1)
        self.assertEqual(rich_edits[0]["message_id"], 777)
        self.assertIn("selesai", rich_edits[0]["markdown"])
        self.assertEqual(bot.edits, [])  # no plain fallback used

    async def test_falls_back_to_plain_message_when_rich_rejected(self) -> None:
        bot = _FakeBot()
        context = _FakeContext(bot)

        async def reject(context, chat_id, *, markdown=None, html=None):
            return False, "Bad Request: rich_message invalid", None

        with patch.object(live, "send_rich_message", side_effect=reject), patch.object(
            live, "edit_rich", return_value=(False, "nope")
        ):
            view = live.LiveRichMessage(context, -100)
            await view.start("mulai")
            await view.finish("selesai")
        self.assertEqual(len(bot.sent), 1)
        self.assertIn("mulai", bot.sent[0]["text"])
        self.assertEqual(len(bot.edits), 1)
        self.assertEqual(bot.edits[0]["text"], "selesai")

    async def test_anchor_reply_text_is_used_for_plain_path(self) -> None:
        bot = _FakeBot()
        context = _FakeContext(bot)
        anchor = type("Anchor", (), {"reply_text": AsyncMock(return_value=type("M", (), {"message_id": 42})())})()

        async def reject(context, chat_id, *, markdown=None, html=None):
            return False, "Unauthorized", None

        with patch.object(live, "send_rich_message", side_effect=reject), patch.object(
            live, "edit_rich", return_value=(True, "")
        ):
            view = live.LiveRichMessage(context, -100, anchor=anchor)
            await view.start("mulai")
            await view.finish("selesai")
        self.assertTrue(anchor.reply_text.called)
        self.assertEqual(view.message_id, 42)

    async def test_updates_are_throttled_but_final_is_forced(self) -> None:
        bot = _FakeBot()
        context = _FakeContext(bot)

        async def fake_send(context, chat_id, *, markdown=None, html=None):
            return True, "", 900

        async def fake_edit(context, chat_id, message_id, *, markdown=None, html=None):
            bot.edits.append({"text": markdown})
            return True, ""

        with patch.object(live, "send_rich_message", side_effect=fake_send), patch.object(
            live, "edit_rich", side_effect=fake_edit
        ), patch.object(live.time, "monotonic", return_value=100.0) as clock:
            view = live.LiveRichMessage(context, -100, interval=3.0)
            await view.start("awal")
            # Three rapid updates inside the throttle window: only one gets through.
            clock.return_value = 100.5
            self.assertFalse(await view.update("satu"))
            clock.return_value = 101.0
            self.assertFalse(await view.update("dua"))
            clock.return_value = 103.5
            self.assertTrue(await view.update("tiga"))
            self.assertEqual(view.dropped, 2)
            self.assertTrue(await view.finish("akhir"))
        self.assertEqual(len(bot.edits), 2)
        self.assertIn("akhir", bot.edits[-1]["text"])

    async def test_identical_render_is_not_re_sent(self) -> None:
        bot = _FakeBot()
        context = _FakeContext(bot)

        async def fake_send(context, chat_id, *, markdown=None, html=None):
            return True, "", 901

        async def fake_edit(context, chat_id, message_id, *, markdown=None, html=None):
            bot.edits.append({"text": markdown})
            return True, ""

        with patch.object(live, "send_rich_message", side_effect=fake_send), patch.object(
            live, "edit_rich", side_effect=fake_edit
        ):
            view = live.LiveRichMessage(context, -100, interval=0)
            await view.start("sama")
            self.assertFalse(await view.update("sama"))
        self.assertEqual(bot.edits, [])

    async def test_edit_failure_falls_back_to_plain_edit(self) -> None:
        bot = _FakeBot()
        context = _FakeContext(bot)

        async def fake_send(context, chat_id, *, markdown=None, html=None):
            return True, "", 902

        async def failing_edit(context, chat_id, message_id, *, markdown=None, html=None):
            return False, "rich edit rejected"

        with patch.object(live, "send_rich_message", side_effect=fake_send), patch.object(
            live, "edit_rich", side_effect=failing_edit
        ):
            view = live.LiveRichMessage(context, -100, interval=0)
            await view.start("awal")
            self.assertTrue(await view.update("baru"))
        self.assertEqual(len(bot.edits), 1)
        self.assertEqual(bot.edits[0]["text"], "baru")

    async def test_delete_removes_the_message(self) -> None:
        bot = _FakeBot()
        context = _FakeContext(bot)

        async def fake_send(context, chat_id, *, markdown=None, html=None):
            return True, "", 903

        with patch.object(live, "send_rich_message", side_effect=fake_send):
            view = live.LiveRichMessage(context, -100)
            await view.start("x")
            await view.delete()
        self.assertEqual(bot.deleted[0]["message_id"], 903)
        self.assertEqual(bot.deleted[0]["chat_id"], -100)

    def test_clamp_rich_respects_bot_api_limit(self) -> None:
        self.assertEqual(live.clamp_rich("pendek"), "pendek")
        big = "x" * 40000
        clamped = live.clamp_rich(big)
        self.assertLessEqual(len(clamped), live.RICH_TEXT_LIMIT)
        self.assertIn("dipotong", clamped)

    def test_code_block_uses_safer_fence_when_output_has_backticks(self) -> None:
        block = live.code_block("echo ```")
        self.assertTrue(block.startswith("````"))
        self.assertTrue(block.endswith("````"))

    def test_tail_text_keeps_the_newest_characters(self) -> None:
        text = "lama\n" + "x" * 50 + "baru"
        tail = live.tail_text(text, limit=20)
        self.assertIn("baru", tail)
        self.assertIn("dipotong", tail)


class StreamingBashTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        self.h.user = FakeUser(self.h.sudo_id, "owner")

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_bash_streams_output_and_keeps_the_final_render(self) -> None:
        rich_calls: list[dict] = []
        rich_edits: list[dict] = []

        async def fake_send(context, chat_id, *, markdown=None, html=None):
            rich_calls.append({"chat_id": chat_id, "markdown": markdown})
            return True, "", 600

        async def fake_edit(context, chat_id, message_id, *, markdown=None, html=None):
            rich_edits.append({"message_id": message_id, "markdown": markdown})
            return True, ""

        update, context = self.h.invoke("/bash echo hermes", ["echo", "hermes"])
        with patch(
            "timerbot.infrastructure.telegram.live.send_rich_message", side_effect=fake_send
        ), patch("timerbot.infrastructure.telegram.live.edit_rich", side_effect=fake_edit):
            await admin.handle_bash(update, context)
        self.assertEqual(len(rich_calls), 1)
        self.assertIn("echo hermes", rich_calls[0]["markdown"])
        self.assertIn("hermes", rich_edits[-1]["markdown"])
        self.assertEqual(rich_edits[-1]["message_id"], 600)

    async def test_bash_nonzero_exit_is_not_marked_success(self) -> None:
        rich_edits: list[dict] = []

        async def fake_send(context, chat_id, *, markdown=None, html=None):
            return True, "", 601

        async def fake_edit(context, chat_id, message_id, *, markdown=None, html=None):
            rich_edits.append({"markdown": markdown})
            return True, ""

        update, context = self.h.invoke("/bash sh -c 'echo boom; exit 3'", ["sh", "-c", "'echo boom; exit 3'"])
        with patch(
            "timerbot.infrastructure.telegram.live.send_rich_message", side_effect=fake_send
        ), patch("timerbot.infrastructure.telegram.live.edit_rich", side_effect=fake_edit):
            await admin.handle_bash(update, context)
        self.assertIn("Exit non-zero", rich_edits[-1]["markdown"])
        self.assertIn("boom", rich_edits[-1]["markdown"])

    async def test_bash_oversized_output_keeps_a_short_view_and_attaches_document(self) -> None:
        rich_edits: list[dict] = []

        async def fake_send(context, chat_id, *, markdown=None, html=None):
            return True, "", 602

        async def fake_edit(context, chat_id, message_id, *, markdown=None, html=None):
            rich_edits.append({"markdown": markdown})
            return True, ""

        script = "python3 -c \"print('A'*60000)\""
        update, context = self.h.invoke(f"/bash {script}", [script])
        documents = []
        update.effective_message.reply_document = AsyncMock(
            side_effect=lambda **kw: documents.append(kw) or "doc"
        )
        with patch(
            "timerbot.infrastructure.telegram.live.send_rich_message", side_effect=fake_send
        ), patch("timerbot.infrastructure.telegram.live.edit_rich", side_effect=fake_edit):
            await admin.handle_bash(update, context)
        self.assertEqual(len(documents), 1)
        self.assertIn("lengkap di dokumen", rich_edits[-1]["markdown"])

    async def test_bash_pip_install_reports_reloaded_modules(self) -> None:
        rich_edits: list[dict] = []

        async def fake_send(context, chat_id, *, markdown=None, html=None):
            return True, "", 603

        async def fake_edit(context, chat_id, message_id, *, markdown=None, html=None):
            rich_edits.append({"markdown": markdown})
            return True, ""

        async def fake_streaming(cmd, on_output, **kwargs):
            output = "Successfully installed yt-dlp-2026.12.12"
            await on_output(output)
            return True, output

        update, context = self.h.invoke("/bash pip install yt-dlp", ["pip", "install", "yt-dlp"])
        with patch(
            "timerbot.infrastructure.telegram.live.send_rich_message", side_effect=fake_send
        ), patch("timerbot.infrastructure.telegram.live.edit_rich", side_effect=fake_edit), patch.object(
            admin, "run_shell_streaming", side_effect=fake_streaming
        ), patch.object(
            admin, "extract_and_reload_modules", return_value=(["yt_dlp"], ["yt_dlp"])
        ):
            await admin.handle_bash(update, context)
        final = rich_edits[-1]["markdown"]
        self.assertIn("Installed", final)
        self.assertIn("Reloaded: yt_dlp", final)


class StreamingRunnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_run_shell_streaming_yields_output_and_returncode(self) -> None:
        from timerbot.application.admin import run_shell_streaming

        seen: list[str] = []

        async def on_output(text: str) -> None:
            seen.append(text)

        ok, output = await run_shell_streaming(
            "sh -c 'echo satu; echo dua; exit 0'", on_output
        )
        self.assertTrue(ok)
        self.assertIn("satu", output)
        self.assertIn("dua", output)
        self.assertTrue(seen)
        self.assertIn("dua", seen[-1])

    async def test_run_shell_streaming_non_zero_is_failure(self) -> None:
        from timerbot.application.admin import run_shell_streaming

        async def on_output(text: str) -> None:
            pass

        ok, output = await run_shell_streaming("sh -c 'echo gagal >&2; exit 2'", on_output)
        self.assertFalse(ok)
        self.assertIn("gagal", output)

    async def test_run_shell_streaming_times_out_and_kills_the_process(self) -> None:
        from timerbot.application.admin import run_shell_streaming

        async def on_output(text: str) -> None:
            pass

        ok, output = await run_shell_streaming("sh -c 'echo mulai; sleep 30'", on_output, timeout=1.0)
        self.assertFalse(ok)
        self.assertIn("timed out", output)


def _replies_after(message) -> list[tuple[object, str]]:
    """Every text reply reachable from ``message`` (wait msg -> log reply)."""
    seen: list[tuple[object, str]] = []
    stack = list(getattr(message, "replies_to", []))
    while stack:
        item = stack.pop(0)
        for text in getattr(item, "replies", []):
            seen.append((item, text))
        # /log now edits the "wait..." placeholder into the result.
        for text in getattr(item, "edits", []):
            seen.append((item, text))
        stack.extend(getattr(item, "replies_to", []))
    return seen


def _all_log_text(message) -> str:
    """Text the /log command produced: replies + in-place edits of wait..."""
    return "\n".join(text for _msg, text in _replies_after(message))


class LogSingleFileTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        base = self.h.settings.base_dir
        log_dir = base / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir = log_dir

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    def _fill_logs(self) -> None:
        (self.log_dir / "srabat.log").write_text(
            "\n".join(f"main line {i}" for i in range(1, 40)), encoding="utf-8"
        )
        for index in range(1, 6):
            (self.log_dir / f"srabat.log.{index}").write_text(
                f"rotated {index}\n", encoding="utf-8"
            )
        (self.log_dir / "extra.log").write_text("extra log\n", encoding="utf-8")

    async def test_log_sends_exactly_one_file_not_every_file_in_logs(self) -> None:
        self._fill_logs()
        documents: list[dict] = []
        update, context = self.h.invoke("/log -cut 5", ["-cut", "5"])
        message = update.effective_message

        async def fake_reply_document(document=None, **kwargs):
            documents.append(kwargs)
            return "doc"

        message.reply_document = fake_reply_document
        await admin.get_log(update, context)
        # The wait message is the only thing the anchor message itself replies;
        # the log text is the reply to that wait message.
        replies = [text for _msg, text in _replies_after(message)] or message.replies
        joined = "\n".join(replies)
        self.assertIn("main line 39", joined)
        # Only the main log is read; rotated backups and extra.log stay untouched.
        self.assertNotIn("rotated 1", joined)
        self.assertNotIn("extra log", joined)
        self.assertEqual(len(documents), 0)  # 5 lines fit in a text message

    async def test_log_without_cut_sends_one_document(self) -> None:
        self._fill_logs()
        documents: list[dict] = []
        update, context = self.h.invoke("/log", [])
        message = update.effective_message

        async def fake_reply_document(document=None, **kwargs):
            documents.append(kwargs)
            return "doc"

        message.reply_document = fake_reply_document
        update2, context2 = self.h.invoke("/log srabat", ["srabat"])
        update2.effective_message.reply_document = fake_reply_document
        await admin.get_log(update2, context2)
        self.assertEqual(len(documents), 1)
        self.assertEqual(documents[0]["filename"], "srabat.log")

    async def test_log_named_extra_file(self) -> None:
        self._fill_logs()
        documents: list[dict] = []
        update, context = self.h.invoke("/log extra", ["extra"])
        message = update.effective_message

        async def fake_reply_document(document=None, **kwargs):
            documents.append(kwargs)
            return "doc"

        message.reply_document = fake_reply_document
        await admin.get_log(update, context)
        self.assertEqual(len(documents), 1)
        self.assertEqual(documents[0]["filename"], "extra.log")

    async def test_log_show_lists_files_with_readable_sizes(self) -> None:
        self._fill_logs()
        captured: list[dict] = []

        class FakeResponse:
            def json(self):
                return {"ok": True, "result": {"message_id": 1}}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None):
                captured.append(json)
                return FakeResponse()

        update, context = self.h.invoke("/log -show", ["-show"])
        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=FakeClient(),
        ):
            await admin.get_log(update, context)
        self.assertEqual(len(captured), 1)
        markdown = captured[0]["rich_message"]["markdown"]
        self.assertIn("**📁 Log files**", markdown)
        self.assertIn("| File | Ukuran | Diubah |", markdown)
        self.assertIn("srabat.log", markdown)
        self.assertIn("srabat.log.1", markdown)
        self.assertIn("extra.log", markdown)
        self.assertRegex(markdown, r"`\d+ B`")  # readable size
        self.assertIn("Total", markdown)

    async def test_log_show_falls_back_to_plain_when_rich_rejected(self) -> None:
        self._fill_logs()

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

        update, context = self.h.invoke("/log -show", ["-show"])
        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=FakeClient(),
        ):
            await admin.get_log(update, context)
        self.assertIn("Log files", update.effective_message.replies[0])

    async def test_log_purge_deletes_backups_and_truncates_active_log(self) -> None:
        self._fill_logs()
        captured: list[dict] = []

        class FakeResponse:
            def json(self):
                return {"ok": True, "result": {"message_id": 1}}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None):
                captured.append(json)
                return FakeResponse()

        update, context = self.h.invoke("/log -purge", ["-purge"])
        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=FakeClient(),
        ):
            await admin.get_log(update, context)
        remaining = sorted(p.name for p in self.log_dir.iterdir())
        self.assertEqual(remaining, ["srabat.log"])  # backups gone, active kept
        self.assertEqual((self.log_dir / "srabat.log").stat().st_size, 0)
        markdown = captured[0]["rich_message"]["markdown"]
        self.assertIn("**🧹 Logs purged**", markdown)
        self.assertIn("srabat.log.1", markdown)
        self.assertIn("Terhapus", markdown)

    async def test_log_purge_keeps_logging_after_truncate(self) -> None:
        """The active file must be truncated, not unlinked (open fd otherwise)."""
        self._fill_logs()
        log_file = self.log_dir / "srabat.log"
        handle = log_file.open("a", encoding="utf-8")
        try:
            update, context = self.h.invoke("/log -purge", ["-purge"])

            class FakeResponse:
                def json(self):
                    return {"ok": True, "result": {"message_id": 1}}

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
                await admin.get_log(update, context)
            handle.write("after purge\n")
            handle.flush()
            self.assertTrue(log_file.exists())
            self.assertIn("after purge", log_file.read_text(encoding="utf-8"))
        finally:
            handle.close()

    async def test_log_purge_on_missing_directory_reports_error(self) -> None:
        import shutil

        shutil.rmtree(self.log_dir)
        update, context = self.h.invoke("/log -purge", ["-purge"])
        await admin.get_log(update, context)
        self.assertIn("Failed to purge logs", update.effective_message.replies[0])

    async def test_log_named_show_and_purge_args_are_not_treated_as_names(self) -> None:
        self.assertEqual(admin._named_log_arg(["-show"]), "")
        self.assertEqual(admin._named_log_arg(["-purge"]), "")
        self.assertEqual(admin._named_log_arg(["-cut", "5", "srabat"]), "srabat")
        self.assertEqual(admin._named_log_arg(["srabat"]), "srabat")

    async def test_log_result_edits_the_wait_message_in_place(self) -> None:
        (self.log_dir / "srabat.log").write_text("alpha\nbeta\n", encoding="utf-8")
        update, context = self.h.invoke("/log -cut 5", ["-cut", "5"])
        message = update.effective_message
        await admin.get_log(update, context)
        self.assertEqual(message.replies, ["wait..."])  # no second bubble
        wait = message.replies_to[0]
        self.assertTrue(wait.edits)
        self.assertIn("beta", wait.edits[-1])
        self.assertFalse(wait.deleted)

    async def test_log_no_match_edits_the_wait_message(self) -> None:
        (self.log_dir / "srabat.log").write_text("alpha\n", encoding="utf-8")
        update, context = self.h.invoke(
            "/log -cut 5 | grep zzz", ["-cut", "5", "|", "grep", "zzz"]
        )
        message = update.effective_message
        await admin.get_log(update, context)
        self.assertEqual(message.replies, ["wait..."])
        wait = message.replies_to[0]
        self.assertIn("Tidak ada baris cocok", wait.edits[-1])

    async def test_log_result_is_a_rich_message_with_fenced_body(self) -> None:
        (self.log_dir / "srabat.log").write_text("alpha\nbeta\n", encoding="utf-8")
        captured: list[tuple[str, dict]] = []

        class FakeResponse:
            def json(self):
                return {"ok": True, "result": {"message_id": 1}}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None):
                captured.append((url, json))
                return FakeResponse()

        update, context = self.h.invoke("/log -cut 5 | grep beta", ["-cut", "5", "|", "grep", "beta"])
        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=FakeClient(),
        ):
            await admin.get_log(update, context)
        self.assertEqual(len(captured), 1)
        url, payload = captured[0]
        self.assertTrue(url.endswith("/editMessageText"))
        markdown = payload["rich_message"]["markdown"]
        # fence wraps only the log body, never the whole message
        self.assertFalse(markdown.startswith("```"))
        self.assertIn("`srabat.log`", markdown)
        self.assertIn("beta", markdown)
        self.assertIn("```\nbeta\n```", markdown)
        self.assertIn("filter `grep beta`", markdown)

    async def test_log_rich_edit_rejected_falls_back_to_plain_edit(self) -> None:
        (self.log_dir / "srabat.log").write_text("alpha\nbeta\n", encoding="utf-8")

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

        update, context = self.h.invoke("/log -cut 5", ["-cut", "5"])
        message = update.effective_message
        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=FakeClient(),
        ):
            await admin.get_log(update, context)
        wait = message.replies_to[0]
        self.assertEqual(message.replies, ["wait..."])
        self.assertIn("beta", wait.edits[-1])

    async def test_log_output_redacts_ip_addresses(self) -> None:
        (self.log_dir / "srabat.log").write_text(
            "bot api http://168.107.88.149:8082/bot ready from 10.20.30.40\n",
            encoding="utf-8",
        )
        update, context = self.h.invoke("/log -cut 5", ["-cut", "5"])
        await admin.get_log(update, context)
        joined = _all_log_text(update.effective_message)
        self.assertIn("http://168.-.-.-:8082/bot", joined)
        self.assertIn("10.-.-.-", joined)
        self.assertNotIn("168.107.88.149", joined)
        self.assertNotIn("10.20.30.40", joined)

    async def test_log_document_output_is_also_redacted(self) -> None:
        (self.log_dir / "srabat.log").write_text("host 203.0.113.9\n", encoding="utf-8")
        payloads: list[bytes] = []
        update, context = self.h.invoke("/log srabat.log", ["srabat.log"])
        message = update.effective_message

        async def fake_reply_document(document=None, **kwargs):
            payloads.append(document.read() if hasattr(document, "read") else b"")
            return "doc"

        message.reply_document = fake_reply_document
        await admin.get_log(update, context)
        self.assertEqual(len(payloads), 1)
        self.assertNotIn(b"203.0.113.9", payloads[0])
        self.assertIn(b"203.-.-.-", payloads[0])

    async def test_log_cut_with_grep_pipeline_filters_lines(self) -> None:
        (self.log_dir / "srabat.log").write_text(
            "\n".join(
                f"line {i} upload limit=1900000000" if i % 10 == 0 else f"line {i} noise"
                for i in range(100)
            ),
            encoding="utf-8",
        )
        update, context = self.h.invoke(
            '/log -cut 20 | grep "upload limit"',
            ["-cut", "20", "|", "grep", '"upload', 'limit"'],
        )
        await admin.get_log(update, context)
        joined = _all_log_text(update.effective_message)
        self.assertIn("upload limit=1900000000", joined)
        self.assertNotIn("noise", joined)

    async def test_log_pipeline_with_no_match_says_so(self) -> None:
        (self.log_dir / "srabat.log").write_text("alpha\nbeta\n", encoding="utf-8")
        update, context = self.h.invoke(
            "/log -cut 5 | grep zzz", ["-cut", "5", "|", "grep", "zzz"]
        )
        await admin.get_log(update, context)
        joined = _all_log_text(update.effective_message)
        self.assertIn("Tidak ada baris cocok", joined)

    async def test_log_pipeline_does_not_look_for_a_file_called_grep(self) -> None:
        (self.log_dir / "srabat.log").write_text("alpha\nbeta\n", encoding="utf-8")
        update, context = self.h.invoke(
            "/log -cut 5 | grep beta", ["-cut", "5", "|", "grep", "beta"]
        )
        await admin.get_log(update, context)
        joined = _all_log_text(update.effective_message)
        self.assertNotIn("Log file not found", joined)
        self.assertIn("beta", joined)

    async def test_log_cut_document_for_long_output(self) -> None:
        (self.log_dir / "srabat.log").write_text(
            "\n".join(f"line {i} " + "x" * 200 for i in range(1, 60)), encoding="utf-8"
        )
        documents: list[dict] = []
        update, context = self.h.invoke("/log -cut 55", ["-cut", "55"])
        message = update.effective_message

        async def fake_reply_document(document=None, **kwargs):
            documents.append(kwargs)
            return "doc"

        message.reply_document = fake_reply_document
        await admin.get_log(update, context)
        self.assertEqual(len(documents), 1)
        self.assertIn("last_55_lines", documents[0]["filename"])


if __name__ == "__main__":
    unittest.main()
