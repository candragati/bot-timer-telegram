"""Tests for the optional custom Telegram Bot API endpoint (BOT_API_URL)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from timerbot.app import build_application
from timerbot.botapi import OFFICIAL_BOT_API, bot_api_base, pick_bot_api, probe_bot_api
from timerbot.config import Settings, load_settings


class BotApiBaseTests(unittest.TestCase):
    def test_none_and_empty_mean_official(self) -> None:
        for value in (None, "", "  ", "none", "NONE", "official", "default"):
            self.assertEqual(bot_api_base(value), OFFICIAL_BOT_API, value)

    def test_custom_url_gets_slash_bot_and_no_trailing_slash(self) -> None:
        self.assertEqual(bot_api_base("http://127.0.0.1:8082"), "http://127.0.0.1:8082/bot")
        self.assertEqual(bot_api_base("http://127.0.0.1:8082/"), "http://127.0.0.1:8082/bot")
        self.assertEqual(bot_api_base("http://127.0.0.1:8082/bot"), "http://127.0.0.1:8082/bot")
        self.assertEqual(bot_api_base("http://127.0.0.1:8082/bot/"), "http://127.0.0.1:8082/bot")

    def test_env_loading(self) -> None:
        settings = load_settings(
            {"TOKEN": "1:T", "BOT_API_URL": "http://127.0.0.1:8082/"},
            env_file=Path("/tmp/no-such-env-file"),
        )
        self.assertEqual(settings.bot_api_url, "http://127.0.0.1:8082/")
        empty = load_settings(
            {"TOKEN": "1:T", "BOT_API_URL": ""}, env_file=Path("/tmp/no-such-env-file")
        )
        self.assertIsNone(empty.bot_api_url)


class BotApiPickTests(unittest.TestCase):
    def _settings(self, url: str | None) -> Settings:
        return Settings(token="1:T", bot_api_url=url)

    def test_unset_uses_official_without_probing(self) -> None:
        with patch("timerbot.botapi.probe_bot_api") as probe:
            self.assertEqual(pick_bot_api(self._settings(None)), OFFICIAL_BOT_API)
        probe.assert_not_called()

    def test_reachable_custom_is_used(self) -> None:
        with patch("timerbot.botapi.probe_bot_api", return_value=True):
            self.assertEqual(
                pick_bot_api(self._settings("http://127.0.0.1:8082/")),
                "http://127.0.0.1:8082/bot",
            )

    def test_down_custom_falls_back_to_official(self) -> None:
        with patch("timerbot.botapi.probe_bot_api", return_value=False):
            self.assertEqual(
                pick_bot_api(self._settings("http://127.0.0.1:8082/")), OFFICIAL_BOT_API
            )

    def test_probe_checks_getme_ok(self) -> None:
        class Resp:
            status_code = 200

            def json(self):
                return {"ok": True}

        with patch("timerbot.botapi.httpx.get", return_value=Resp()) as get:
            self.assertTrue(probe_bot_api("http://127.0.0.1:8082/bot", "1:T"))
        self.assertEqual(get.call_args.args[0], "http://127.0.0.1:8082/bot1:T/getMe")

        class Bad:
            status_code = 500

            def json(self):
                return {}

        with patch("timerbot.botapi.httpx.get", return_value=Bad()):
            self.assertFalse(probe_bot_api("http://127.0.0.1:8082/bot", "1:T"))
        with patch("timerbot.botapi.httpx.get", side_effect=OSError("down")):
            self.assertFalse(probe_bot_api("http://127.0.0.1:8082/bot", "1:T"))


class ApplicationBaseUrlTests(unittest.TestCase):
    def test_build_application_uses_local_base_url_when_configured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            settings = Settings(
                token="1:T", base_dir=base, db_path=base / "d", log_dir=base / "l",
                gambar_dir=base / "g", static_dir=base / "s",
                bot_api_url="http://127.0.0.1:8082/",
            )
            application = build_application(settings)
            self.assertEqual(application.bot.base_url, "http://127.0.0.1:8082/bot1:T")
            self.assertEqual(application.bot.base_file_url, "http://127.0.0.1:8082/bot1:T")

    def test_build_application_defaults_to_official(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            settings = Settings(
                token="1:T", base_dir=base, db_path=base / "d", log_dir=base / "l",
                gambar_dir=base / "g", static_dir=base / "s",
            )
            application = build_application(settings)
            self.assertEqual(application.bot.base_url, "https://api.telegram.org/bot1:T")


class SendRichUsesConfiguredEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_rich_message_uses_custom_base_url(self) -> None:
        from timerbot.infrastructure.telegram.handlers import example
        from tests.support import BotHarness

        h = await BotHarness().start()
        try:
            h.runtime.settings = Settings(
                token="1:T", bot_api_url="http://127.0.0.1:8082/",
                base_dir=h.runtime.settings.base_dir,
            )
            posted: list[str] = []

            class FakeResponse:
                def json(self):
                    return {"ok": True, "result": {"message_id": 1}}

            class FakeClient:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    return False

                async def post(self, url, json=None):
                    posted.append(url)
                    return FakeResponse()

            with patch(
                "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
                return_value=FakeClient(),
            ):
                update, context = h.invoke("/ex_rich_text")
                await example.rich_text(update, context)
            self.assertEqual(posted, ["http://127.0.0.1:8082/bot1:T/sendRichMessage"])
        finally:
            await h.stop()


class TimezoneCompatTests(unittest.TestCase):
    def test_build_tzinfo_returns_zoneinfo_with_apscheduler_311(self) -> None:
        from zoneinfo import ZoneInfo

        from timerbot.app import build_tzinfo

        tz = build_tzinfo("Asia/Jakarta")
        self.assertIsInstance(tz, ZoneInfo)
        self.assertEqual(str(tz), "Asia/Jakarta")

    def test_build_tzinfo_old_apscheduler_without_pytz_still_returns_zoneinfo(self) -> None:
        from zoneinfo import ZoneInfo

        from timerbot.app import build_tzinfo

        with patch("timerbot.app.importlib.metadata.version", return_value="3.10.4"):
            tz = build_tzinfo("Asia/Jakarta")
        self.assertIsInstance(tz, ZoneInfo)

    def test_build_tzinfo_old_apscheduler_uses_pytz_when_available(self) -> None:
        from timerbot.app import build_tzinfo

        class FakePytz:
            @staticmethod
            def timezone(name):
                return ("pytz", name)

        import sys
        import types

        fake = types.ModuleType("pytz")
        fake.timezone = FakePytz.timezone
        with patch("timerbot.app.importlib.metadata.version", return_value="3.10.4"), patch.dict(
            sys.modules, {"pytz": fake}
        ):
            tz = build_tzinfo("Asia/Jakarta")
        self.assertEqual(tz, ("pytz", "Asia/Jakarta"))


class LargeFileFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_file_too_large_is_replayed_on_local_bot(self) -> None:
        from unittest.mock import patch

        from telegram import Bot
        from telegram.error import BadRequest

        from timerbot import botapi

        bot = Bot("1:T")
        botapi.install_large_file_fallback(bot, "http://127.0.0.1:8082/")
        replayed: list[tuple[str, str]] = []

        async def fake_post(self, endpoint, data=None, **kwargs):
            if self is bot:
                raise BadRequest("File is too big")
            replayed.append((endpoint, self.base_url))
            return {"ok": True}

        with patch.object(botapi, "_ORIGINAL_POST", fake_post):
            result = await bot._post("sendVideo", {"chat_id": 1})
        self.assertEqual(result, {"ok": True})
        self.assertEqual(replayed[0][0], "sendVideo")
        self.assertIn("http://127.0.0.1:8082/bot", replayed[0][1])

    async def test_other_bad_request_is_not_replayed(self) -> None:
        from unittest.mock import patch

        from telegram import Bot
        from telegram.error import BadRequest

        from timerbot import botapi
        from timerbot.botapi import is_file_too_large

        bot = Bot("1:T")
        botapi.install_large_file_fallback(bot, "http://127.0.0.1:8082/")

        async def fake_post(self, endpoint, data=None, **kwargs):
            raise BadRequest("Chat not found")

        self.assertFalse(is_file_too_large(BadRequest("Chat not found")))
        self.assertTrue(is_file_too_large(BadRequest("Request Entity Too Large")))
        with patch.object(botapi, "_ORIGINAL_POST", fake_post):
            with self.assertRaises(BadRequest):
                await bot._post("sendMessage", {"chat_id": 1})

class OfficialFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_connection_error_replays_on_official(self) -> None:
        from unittest.mock import patch

        from telegram import Bot
        from telegram.error import NetworkError

        from timerbot import botapi

        bot = Bot("1:T", base_url="http://127.0.0.1:8082/bot")
        botapi.install_official_fallback(bot)
        replayed: list[tuple[str, str]] = []

        async def fake_post(self, endpoint, data=None, **kwargs):
            if self is bot:
                raise NetworkError("httpx.ConnectError: [Errno 111] Connection refused")
            replayed.append((endpoint, self.base_url))
            return {"ok": True}

        with patch.object(botapi, "_ORIGINAL_POST", fake_post):
            result = await bot._post("sendMessage", {"chat_id": 1})
        self.assertEqual(result, {"ok": True})
        self.assertEqual(replayed[0][0], "sendMessage")
        self.assertEqual(replayed[0][1], "https://api.telegram.org/bot1:T")

    async def test_timeout_is_not_replayed(self) -> None:
        from unittest.mock import patch

        from telegram import Bot
        from telegram.error import TimedOut

        from timerbot import botapi

        bot = Bot("1:T", base_url="http://127.0.0.1:8082/bot")
        botapi.install_official_fallback(bot)
        calls: list[str] = []

        async def fake_post(self, endpoint, data=None, **kwargs):
            calls.append(endpoint)
            raise TimedOut("slow")

        with patch.object(botapi, "_ORIGINAL_POST", fake_post):
            with self.assertRaises(TimedOut):
                await bot._post("sendMessage", {"chat_id": 1})
        self.assertEqual(calls, ["sendMessage"])

if __name__ == "__main__":
    unittest.main()