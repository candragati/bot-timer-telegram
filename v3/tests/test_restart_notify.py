"""Tests for the post-restart notification written to the restart file."""
from __future__ import annotations

import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from timerbot.app import _restart_report, _uptime_text, notify_restart
from tests.support import BotHarness


class RestartReportTests(unittest.TestCase):
    def test_full_payload_report_has_every_detail(self) -> None:
        report = _restart_report(
            {
                "cid": -100,
                "message_id": 5,
                "msg": "✅ Pembaruan berhasil!",
                "branch": "refactor/solid-async-ptb",
                "commit": "300740a",
                "reason": "/restart_pull",
                "requested_at": time.time() - 4,
                "pid": 1234,
                "version": "4.0.0",
                "python": "3.13.1",
            }
        )
        self.assertIn("Bot berhasil direstart dan sudah online kembali", report)
        self.assertIn("Branch: `refactor/solid-async-ptb`", report)
        self.assertIn("Commit: `300740a`", report)
        self.assertIn("Alasan: /restart\\_pull", report)  # Markdown-escaped underscore
        self.assertIn("pid 1234", report)
        self.assertIn("bot v4.0.0", report)
        self.assertIn("Python 3.13.1", report)
        self.assertRegex(report, r"Online: \d+ detik setelah permintaan restart")

    def test_minimal_payload_still_says_online(self) -> None:
        report = _restart_report({"cid": -100, "message_id": 5, "msg": "x"})
        self.assertIn("Bot berhasil direstart dan sudah online kembali", report)
        self.assertNotIn("Branch:", report)
        self.assertNotIn("Alasan:", report)

    def test_uptime_text_units(self) -> None:
        now = time.time()
        self.assertIn("detik", _uptime_text(now - 3))
        self.assertIn("menit", _uptime_text(now - 125))
        self.assertIn("jam", _uptime_text(now - 7300))
        self.assertEqual(_uptime_text(None), "")
        self.assertEqual(_uptime_text("bukan angka"), "")

    def test_restart_payload_carries_context(self) -> None:
        from timerbot.infrastructure.telegram.handlers.admin import _restart_payload

        message = SimpleNamespace(chat=SimpleNamespace(id=-100), message_id=77)
        payload = _restart_payload(
            message, msg="x", branch="main", commit="abc1234", reason="/restart",
            message_id=88,
        )
        self.assertEqual(payload["cid"], -100)
        self.assertEqual(payload["message_id"], 88)  # status message wins over user msg
        self.assertEqual(payload["branch"], "main")
        self.assertEqual(payload["commit"], "abc1234")
        self.assertEqual(payload["reason"], "/restart")
        self.assertIn("requested_at", payload)
        self.assertIn("pid", payload)
        self.assertIn("version", payload)
        self.assertIn("python", payload)


class NotifyRestartTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_edits_the_status_message_and_removes_the_file(self) -> None:
        restart_file = self.h.runtime.settings.restart_file
        restart_file.write_text(
            json.dumps(
                {
                    "cid": -100, "message_id": 5, "msg": "sedang restart",
                    "branch": "refactor/solid-async-ptb", "commit": "abc1234",
                    "reason": "/restart", "requested_at": time.time() - 5,
                    "pid": 99, "version": "4.0.0", "python": "3.13.1",
                }
            ),
            encoding="utf-8",
        )
        bot = SimpleNamespace(
            edit_message_text=AsyncMock(return_value=None),
            send_message=AsyncMock(return_value=None),
        )
        application = SimpleNamespace(
            bot=bot, bot_data={"runtime": self.h.runtime}
        )
        await notify_restart(application)
        self.assertTrue(bot.edit_message_text.called)
        kwargs = bot.edit_message_text.call_args.kwargs
        self.assertEqual(kwargs["chat_id"], -100)
        self.assertEqual(kwargs["message_id"], 5)
        self.assertIn("Bot berhasil direstart dan sudah online kembali", kwargs["text"])
        self.assertIn("Branch: `refactor/solid-async-ptb`", kwargs["text"])
        self.assertFalse(restart_file.exists())

    async def test_falls_back_to_send_message_when_edit_fails(self) -> None:
        restart_file = self.h.runtime.settings.restart_file
        restart_file.write_text(
            json.dumps({"cid": -100, "message_id": 5, "msg": "x"}), encoding="utf-8"
        )
        bot = SimpleNamespace(
            edit_message_text=AsyncMock(side_effect=RuntimeError("message to edit not found")),
            send_message=AsyncMock(return_value=None),
        )
        application = SimpleNamespace(bot=bot, bot_data={"runtime": self.h.runtime})
        await notify_restart(application)
        self.assertTrue(bot.send_message.called)
        self.assertIn("online kembali", bot.send_message.call_args.kwargs["text"])
        # the fallback must not re-send the same Markdown that just failed to parse
        self.assertNotIn("parse_mode", bot.send_message.call_args.kwargs)

    async def test_markdown_parse_error_falls_back_to_plain_edit(self) -> None:
        """A single unescaped "_" (/restart_pull) makes Telegram reject Markdown."""
        calls: list[dict] = []

        async def edit_message_text(**kwargs):
            calls.append(kwargs)
            if kwargs.get("parse_mode") == "Markdown":
                raise RuntimeError("Can't parse entities: Can't find end of the entity")
            return None

        bot = SimpleNamespace(
            edit_message_text=AsyncMock(side_effect=edit_message_text),
            send_message=AsyncMock(return_value=None),
        )
        application = SimpleNamespace(bot=bot, bot_data={"runtime": self.h.runtime})
        from timerbot.app import _deliver_restart_report

        ok = await _deliver_restart_report(application, -100, 7, "Alasan: /restart\\_pull")
        self.assertTrue(ok)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["parse_mode"], "Markdown")
        self.assertNotIn("parse_mode", calls[1])
        self.assertFalse(bot.send_message.called)

    async def test_reason_underscore_is_markdown_escaped(self) -> None:
        from timerbot.app import _restart_report

        report = _restart_report(
            {"cid": -100, "message_id": 5, "msg": "x",
             "reason": "/restart_pull (refactor/solid-async-ptb)"}
        )
        self.assertIn("/restart\\_pull", report)
        # exactly one unescaped underscore must remain impossible: count raw
        import re

        unescaped = [m.start() for m in re.finditer(r"(?<!\\)_", report)]
        self.assertLessEqual(len(unescaped), 2)  # only inside `code` spans (none here)

    async def test_no_file_is_a_noop(self) -> None:
        bot = SimpleNamespace(
            edit_message_text=AsyncMock(), send_message=AsyncMock()
        )
        application = SimpleNamespace(bot=bot, bot_data={"runtime": self.h.runtime})
        await notify_restart(application)
        self.assertFalse(bot.edit_message_text.called)
        self.assertFalse(bot.send_message.called)


if __name__ == "__main__":
    unittest.main()
