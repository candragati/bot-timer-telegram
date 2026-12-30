"""Offline checks that the application builds and registers the legacy command set."""
from __future__ import annotations

import pathlib
import tempfile
import unittest

from bot.config import Settings
from bot.main import build_application

LEGACY_COMMANDS = {
    "log", "eval", "bash", "restart_pull", "start", "afk", "setbio", "bio", "setme", "me",
    "qotd", "dqotd", "xqotd", "rqotd", "sqotd", "setting", "berita", "baca", "tulis", "judul",
    "help", "help_qotd", "help_timer", "help_jadwal_sholat", "agenda", "media", "smedia",
    "xmedia", "rmedia", "set", "hitung", "rg", "rb", "cor", "corstat", "lupaumur", "setumur",
    "spam",
}
LEGACY_GROUPS = {0: 39, 1: 1, 2: 1, 3: 1, 4: 1, 5: 1, 7: 1, 8: 1}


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
            self.assertEqual(commands, LEGACY_COMMANDS)
            self.assertEqual(
                {group: len(handlers) for group, handlers in application.handlers.items()},
                LEGACY_GROUPS,
            )
            job_names = {job.name for job in application.job_queue.jobs()}
            self.assertEqual(job_names, {"timer-poll", "corona-poll", "daily-backup"})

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
            self.assertEqual({job.name for job in application.job_queue.jobs()}, {"timer-poll"})


if __name__ == "__main__":
    unittest.main()
