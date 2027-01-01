"""Tests for the PM2-backed `/restart` command and `/restart_pull` handoff."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from timerbot.config import load_settings
from timerbot.infrastructure.telegram.handlers import admin
from tests.support import BotHarness, FakeUser


class FakeProcess:
    def __init__(self, returncode: int = 0, stdout: bytes = b"") -> None:
        self.returncode = returncode
        self._stdout = stdout

    async def communicate(self):
        return self._stdout, b""


class Pm2RestartHelperTests(unittest.IsolatedAsyncioTestCase):
    async def test_unset_process_name_is_reported(self) -> None:
        settings = load_settings({}, require_token=False, env_file=Path("/nonexistent"))
        ok, output = await admin.pm2_restart(settings)
        self.assertFalse(ok)
        self.assertIn("PM2_PROCESS_NAME", output)

    async def test_missing_binary_is_reported(self) -> None:
        settings = load_settings(
            {"TOKEN": "1:T", "PM2_PROCESS_NAME": "timerbot31", "PM2_BIN": "/nonexistent/pm2"},
            env_file=Path("/nonexistent"),
        )
        ok, output = await admin.pm2_restart(settings)
        self.assertFalse(ok)
        self.assertIn("tidak ditemukan", output)

    async def test_restart_invokes_pm2_with_process_name(self) -> None:
        settings = load_settings(
            {"TOKEN": "1:T", "PM2_PROCESS_NAME": "timerbot31"},
            env_file=Path("/nonexistent"),
        )
        calls: list[tuple] = []

        async def fake_exec(*args, **kwargs):
            calls.append(args)
            return FakeProcess(0, b"restarted")

        with patch.object(admin.asyncio, "create_subprocess_exec", side_effect=fake_exec):
            ok, output = await admin.pm2_restart(settings)
        self.assertTrue(ok)
        self.assertEqual(calls[0], ("pm2", "restart", "timerbot31"))
        self.assertEqual(output, "restarted")

    async def test_accepted_restart_output_overrides_non_zero_exit(self) -> None:
        """PM2 exits non-zero when the caller is the app it restarts."""
        settings = load_settings(
            {"TOKEN": "1:T", "PM2_PROCESS_NAME": "timerbot31"},
            env_file=Path("/nonexistent"),
        )
        output = (
            "Use --update-env to update environment variables\n"
            "[PM2][WARN] ...\n"
            "[PM2] Applying action restartProcessId on app [timerbot31](ids: [ 0 ])"
        )

        async def fake_exec(*args, **kwargs):
            return FakeProcess(1, output.encode())

        with patch.object(admin.asyncio, "create_subprocess_exec", side_effect=fake_exec):
            ok, text = await admin.pm2_restart(settings)
        self.assertTrue(ok)
        self.assertIn("restartProcessId", text)

    async def test_non_zero_exit_is_failure(self) -> None:
        settings = load_settings(
            {"TOKEN": "1:T", "PM2_PROCESS_NAME": "timerbot31"},
            env_file=Path("/nonexistent"),
        )

        async def fake_exec(*args, **kwargs):
            return FakeProcess(1, b"[PM2][ERROR] process not found")

        with patch.object(admin.asyncio, "create_subprocess_exec", side_effect=fake_exec):
            ok, output = await admin.pm2_restart(settings)
        self.assertFalse(ok)
        self.assertIn("process not found", output)


class RestartCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        self.h.user = FakeUser(self.h.sudo_id, "owner")

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_restart_uses_pm2_when_configured(self) -> None:
        self.h.runtime.settings = __import__("dataclasses").replace(
            self.h.runtime.settings, pm2_process_name="timerbot31"
        )
        calls = []

        async def fake_pm2(settings):
            calls.append(settings.pm2_process_name)
            return True, "restarted"

        update, context = self.h.invoke("/restart")
        with patch.object(admin, "pm2_restart", side_effect=fake_pm2), patch.object(
            admin.os, "execl"
        ) as execl:
            await admin.restart(update, context)
        self.assertEqual(calls, ["timerbot31"])
        self.assertFalse(execl.called)
        status = update.effective_message.replies_to[0]
        text = "\n".join(status.edits)
        self.assertIn("pm2 restart `timerbot31`", text)
        self.assertIn("Branch aktif:", text)

    async def test_restart_falls_back_to_execl_without_pm2(self) -> None:
        update, context = self.h.invoke("/restart")
        with patch.object(admin.os, "execl") as execl:
            await admin.restart(update, context)
        self.assertTrue(execl.called)
        status = update.effective_message.replies_to[0]
        self.assertIn("PM2_PROCESS_NAME belum diset", "\n".join(status.edits))

    async def test_restart_denied_for_non_sudo(self) -> None:
        self.h.user = FakeUser(1234, "orang")
        update, context = self.h.invoke("/restart")
        with patch.object(admin, "pm2_restart") as pm2:
            await admin.restart(update, context)
        self.assertFalse(pm2.called)
        self.assertTrue(update.effective_message.replies)

    async def test_restart_pull_hands_off_to_pm2_when_configured(self) -> None:
        import dataclasses

        self.h.runtime.settings = dataclasses.replace(
            self.h.runtime.settings, pm2_process_name="timerbot31"
        )

        async def fake_git(*args, cwd):
            if args[:3] == ("rev-parse", "--abbrev-ref", "HEAD"):
                return 0, "refactor/solid-async-ptb\n"
            if args[0] == "fetch":
                return 0, ""
            if args[0] == "diff":
                return 0, "v3/app.py\n"
            if args[0] == "show":
                return 0, "print('ok')\n"
            if args[0] == "status":
                return 0, ""
            if args[0] == "pull":
                return 0, "Fast-forward\n"
            return 0, ""

        calls = []

        async def fake_pm2(settings):
            calls.append(settings.pm2_process_name)
            return True, "restarted"

        update, context = self.h.invoke("/restart_pull")
        with patch.object(admin, "_git", side_effect=fake_git), patch.object(
            admin, "pm2_restart", side_effect=fake_pm2
        ), patch.object(admin.os, "execl") as execl:
            await admin.restart_pull(update, context)
        self.assertEqual(calls, ["timerbot31"])
        self.assertFalse(execl.called)
        status = update.effective_message.replies_to[0]
        self.assertIn("pm2 restart `timerbot31`", "\n".join(status.edits))


class Pm2ConfigTests(unittest.TestCase):
    def test_defaults(self) -> None:
        settings = load_settings({}, require_token=False, env_file=Path("/nonexistent"))
        self.assertIsNone(settings.pm2_process_name)
        self.assertEqual(settings.pm2_bin, "pm2")

    def test_env_values(self) -> None:
        settings = load_settings(
            {"TOKEN": "1:T", "PM2_PROCESS_NAME": "timerbot31", "PM2_BIN": "/usr/bin/pm2"},
            env_file=Path("/nonexistent"),
        )
        self.assertEqual(settings.pm2_process_name, "timerbot31")
        self.assertEqual(settings.pm2_bin, "/usr/bin/pm2")


if __name__ == "__main__":
    unittest.main()
