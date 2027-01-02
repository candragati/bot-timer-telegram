"""Tests that Telegram transport hiccups during status edits cannot abort a command.

Real incident: an ``httpx.ReadTimeout`` raised by ``message.edit_text`` inside
``/restart_pull`` bubbled into the catch-all handler, which reported a scary
traceback and skipped the git pull that had not even started yet.
"""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from telegram.error import BadRequest, RetryAfter, TimedOut

from timerbot.infrastructure.telegram.handlers import admin


class _Msg:
    def __init__(self, *, fail_with: Exception | None = None, fail_times: int = 1) -> None:
        self.fail_with = fail_with
        self.fail_times = fail_times
        self.edits: list[str] = []
        self.replies: list[str] = []

    async def edit_text(self, text: str, **kwargs):
        if self.fail_with is not None and self.fail_times > 0:
            self.fail_times -= 1
            raise self.fail_with
        self.edits.append(text)

    async def reply_text(self, text: str, **kwargs):
        self.replies.append(text)
        return self

    async def reply_document(self, **kwargs):
        return self


class EditToleranceTests(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_is_swallowed_and_logged(self) -> None:
        message = _Msg(fail_with=TimedOut("Timed out"), fail_times=99)
        with self.assertLogs(admin.logger, level="WARNING") as logs:
            await admin._edit(message, "status teks", parse_mode="Markdown")
        self.assertTrue(any("status edit skipped" in line for line in logs.output))
        self.assertEqual(message.edits, [])

    async def test_network_error_is_swallowed(self) -> None:
        from telegram.error import NetworkError

        message = _Msg(fail_with=NetworkError("connection reset"), fail_times=2)
        await admin._edit(message, "status")
        self.assertEqual(message.edits, [])

    async def test_retry_after_sleeps_then_retries_same_text(self) -> None:
        message = _Msg(fail_with=RetryAfter(1), fail_times=1)
        with patch.object(asyncio, "sleep", AsyncMock()) as sleep:
            await admin._edit(message, "status", parse_mode="Markdown")
        self.assertTrue(sleep.called)
        self.assertEqual(sleep.call_args.args[0], 1.5)
        self.assertEqual(message.edits, ["status"])

    async def test_bad_request_falls_back_to_plain_text(self) -> None:
        message = _Msg(fail_with=BadRequest("can't parse entities"), fail_times=1)
        await admin._edit(message, "status_pakai_underscore", parse_mode="Markdown")
        self.assertEqual(message.edits, ["status_pakai_underscore"])
        self.assertNotIn("\\_", message.edits[0])

    async def test_safe_send_timeout_does_not_raise(self) -> None:
        class Quiet(_Msg):
            async def reply_text(self, text: str, **kwargs):
                raise TimedOut("Timed out")

        await admin._safe_send(Quiet(), "error report")


class RestartPullSurvivesEditTimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_pull_still_runs_when_a_status_edit_times_out(self) -> None:
        from unittest.mock import MagicMock

        from tests.support import BotHarness, FakeUser

        harness = await BotHarness().start()
        self.addAsyncCleanup(harness.stop)
        harness.user = FakeUser(harness.sudo_id, "owner")
        git_calls: list[tuple] = []

        async def fake_git(*args, cwd):
            git_calls.append(args)
            if args[:3] == ("rev-parse", "--abbrev-ref", "HEAD"):
                return 0, "refactor/solid-async-ptb\n"
            if args[:2] == ("rev-parse", "--verify"):
                return 0, ""
            if args[:2] == ("rev-parse", "--short"):
                return 0, "abc1234\n"
            if args[0] == "fetch":
                return 0, ""
            if args[0] == "diff":
                return 0, ""
            if args[0] == "status":
                return 0, ""
            return 0, ""

        update, context = harness.invoke("/restart_pull")
        message = update.effective_message
        original_edit = message.edit_text
        calls = {"n": 0}

        async def flaky_edit(text: str, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise TimedOut("Timed out")
            return await original_edit(text, **kwargs)

        message.edit_text = flaky_edit
        with patch.object(admin, "_git", side_effect=fake_git), patch.object(
            admin.os, "execl", MagicMock()
        ):
            await admin.restart_pull(update, context)
        status = message.replies_to[0]
        self.assertIn("Tidak ada pembaruan", "\n".join(status.edits))
        self.assertNotIn("Terjadi kesalahan", "\n".join(status.edits))
        self.assertTrue(any(args[0] == "fetch" for args in git_calls))
        self.assertTrue(any(args[0] == "diff" for args in git_calls))


if __name__ == "__main__":
    unittest.main()
