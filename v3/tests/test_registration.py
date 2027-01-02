"""Offline checks that the application builds and registers the full command set."""
from __future__ import annotations

import pathlib
import tempfile
import unittest

from timerbot.app import build_application
from timerbot.config import Settings

LEGACY_COMMANDS = {
    "log", "eval", "bash", "restart_pull", "restart", "start", "afk", "setbio", "bio", "setme", "me",
    "qotd", "dqotd", "xqotd", "rqotd", "sqotd", "setting", "berita", "baca", "tulis", "judul",
    "help", "help_qotd", "help_timer", "help_jadwal_sholat", "agenda", "media", "smedia",
    "xmedia", "rmedia", "set", "hitung", "rg", "rb", "sertifikat", "cor", "corstat", "lupaumur", "setumur",
    "spam", "status", "ping",
}
#: New timer-management commands added on top of the legacy parity set.
NEW_COMMANDS = {"repeat", "hapus"}
#: Demo commands for newer Bot API features (/ex_*).
EXAMPLE_COMMANDS = {
    "ex_rich_text", "ex_rich_html", "ex_html", "ex_button", "ex_markup",
    "ex_poll", "ex_dice", "ex_location",
}
ALL_COMMANDS = LEGACY_COMMANDS | NEW_COMMANDS | EXAMPLE_COMMANDS
#: group 0 also holds the /ex_* and /setting callback-query handlers; group -1
#: is the per-user message cooldown gate.
LEGACY_GROUPS = {-1: 1, 0: 55, 1: 1, 2: 1, 3: 1, 4: 1, 5: 1, 7: 1, 8: 1}


class ApplicationBuildTests(unittest.TestCase):
    def _settings(self, tmp: str, **kwargs) -> Settings:
        base = pathlib.Path(tmp)
        return Settings(
            token="123:TEST", base_dir=base, db_path=base / "database", log_dir=base / "logs",
            gambar_dir=base / "gambar", static_dir=base / "static", **kwargs,
        )

    def test_build_offline_and_command_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            application = build_application(self._settings(tmp))
            commands = {
                command
                for handler in application.handlers[0]
                if hasattr(handler, "commands")
                for command in handler.commands
            }
            self.assertEqual(commands, ALL_COMMANDS)
            self.assertTrue(LEGACY_COMMANDS <= commands)
            self.assertEqual(
                {group: len(handlers) for group, handlers in application.handlers.items()},
                LEGACY_GROUPS,
            )
            job_names = {job.name for job in application.job_queue.jobs()}
            # corona-poll is opt-in (ENABLE_CORONA_JOB): the upstream API is gone.
            self.assertEqual(job_names, {"timer-poll", "timer-purge", "daily-backup"})

    def test_runtime_is_wired_into_bot_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            application = build_application(self._settings(tmp))
            runtime = application.bot_data["runtime"]
            self.assertIsNotNone(runtime.services.timers)
            self.assertIsNotNone(runtime.services.delivery)
            self.assertIsNotNone(runtime.services.prayer)
            self.assertIsNotNone(runtime.integrations.pdf)
            self.assertIs(application.bot_data["database"], runtime.database)

    def test_legacy_commands_are_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = self._settings(
                tmp, enable_legacy_commands=True, mathpix_app_id="a", mathpix_app_key="b",
                wolfram_app_id="c",
            )
            application = build_application(settings)
            commands = {
                command
                for handler in application.handlers[0]
                if hasattr(handler, "commands")
                for command in handler.commands
            }
            self.assertTrue({"cm", "cyt", "usmedia", "umedia", "itungin"} <= commands)

    def test_jobs_can_be_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            application = build_application(
                self._settings(tmp, enable_corona_job=False, enable_backup_job=False)
            )
            self.assertEqual(
                {job.name for job in application.job_queue.jobs()}, {"timer-poll", "timer-purge"}
            )


if __name__ == "__main__":
    unittest.main()
