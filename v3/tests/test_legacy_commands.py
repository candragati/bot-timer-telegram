"""Tests for the opt-in legacy commands (/cm, /cyt, /usmedia, /umedia, /itungin)."""
from __future__ import annotations

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from timerbot.infrastructure.telegram.handlers import legacy, media
from tests.support import BotHarness, FakeMessage, FakeUser


class FakeResponse:
    def __init__(self, payload=None, text="", status_code=200):
        self._payload = payload or {}
        self.text = text
        self.status_code = status_code

    def json(self):
        return self._payload


class FakeLegacyClient:
    def __init__(self, get=None, post=None):
        self.get_response = get or FakeResponse()
        self.post_response = post or FakeResponse()
        self.calls: list[tuple] = []

    async def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self.get_response

    async def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self.post_response


class LegacyCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    def invoke(self, text="", args=None, **kw):
        return self.h.invoke(text, args, **kw)

    def with_client(self, client: FakeLegacyClient, **settings_overrides) -> None:
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        if settings_overrides:
            self.h.runtime.settings = replace(self.h.runtime.settings, **settings_overrides)

    # --- /cm ----------------------------------------------------------------
    async def test_cm_requires_api_socmed(self) -> None:
        update, context = self.invoke(
            "/cm https://www.instagram.com/p/abc/", ["https://www.instagram.com/p/abc/"]
        )
        await legacy.cm(update, context)
        self.assertIn("API_SOCMED", update.effective_message.replies[0])

    async def test_cm_requests_social_api_and_sends_media(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({
                "success": True,
                "caption": "caption ig",
                "media": [
                    {"url": "https://cdn.test/1.jpg"},
                    {"url": "https://cdn.test/2.jpg"},
                ],
            })
        )
        self.with_client(client, api_socmed_base="http://api.test")
        update, context = self.invoke(
            "/cm https://www.instagram.com/p/abc/", ["https://www.instagram.com/p/abc/"]
        )
        await legacy.cm(update, context)
        self.assertEqual(client.calls[0][1], "http://api.test/api/ig?url=https://www.instagram.com/p/abc/")
        self.assertTrue(any(name == "send_media_group" for name, _a, _k in self.h.bot.calls))

    async def test_cm_reports_api_failure(self) -> None:
        client = FakeLegacyClient(get=FakeResponse({"success": False, "msg": "gagal total"}))
        self.with_client(client, api_socmed_base="http://api.test")
        update, context = self.invoke("/cm https://vt.tiktok.com/x/", ["https://vt.tiktok.com/x/"])
        await legacy.cm(update, context)
        self.assertEqual(update.effective_message.replies, ["gagal total"])

    # --- /cyt ---------------------------------------------------------------
    async def test_cyt_success_sends_video(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({
                "status": True,
                "result": {"video": "https://cdn.test/v.mp4", "title": "YT title"},
            })
        )
        self.with_client(client, youtube_api_key="KEY")
        update, context = self.invoke(
            "/cyt https://www.youtube.com/watch?v=abc", ["https://www.youtube.com/watch?v=abc"]
        )
        await legacy.cyt(update, context)
        self.assertIn("qiospay.site/download/ytdl", client.calls[0][1])
        self.assertTrue(any(name == "send_video" for name, _a, _k in self.h.bot.calls))

    async def test_cyt_falls_back_to_ytdlp_when_api_has_no_result(self) -> None:
        """qiospay.site is NXDOMAIN; an empty API result must reach yt-dlp."""
        client = FakeLegacyClient(get=FakeResponse({"status": False, "result": None}))
        self.with_client(client, youtube_api_key="KEY")
        calls: list[tuple] = []

        async def fake_ytdlp(update, context, url):
            calls.append(url)

        update, context = self.invoke(
            "/cyt https://youtube.com/watch?v=abc", ["https://youtube.com/watch?v=abc"]
        )
        with patch.object(legacy, "_ytdlp_download", side_effect=fake_ytdlp):
            await legacy.cyt(update, context)
        self.assertEqual(calls, ["https://youtube.com/watch?v=abc"])

    async def test_cyt_api_error_falls_back_to_ytdlp(self) -> None:
        self.h.runtime.integrations.legacy = SimpleNamespace(
            client=SimpleNamespace(get=AsyncMock(side_effect=OSError("NXDOMAIN")))
        )
        self.h.runtime.settings = replace(self.h.runtime.settings, youtube_api_key="KEY")
        calls: list[str] = []

        async def fake_ytdlp(update, context, url):
            calls.append(url)

        update, context = self.invoke(
            "/cyt https://youtu.be/abc", ["https://youtu.be/abc"]
        )
        with patch.object(legacy, "_ytdlp_download", side_effect=fake_ytdlp):
            await legacy.cyt(update, context)
        self.assertEqual(calls, ["https://youtu.be/abc"])

    async def test_cyt_without_api_key_goes_straight_to_ytdlp(self) -> None:
        calls: list[str] = []

        async def fake_ytdlp(update, context, url):
            calls.append(url)

        update, context = self.invoke(
            "/cyt https://www.youtube.com/watch?v=abc", ["https://www.youtube.com/watch?v=abc"]
        )
        with patch.object(legacy, "_ytdlp_download", side_effect=fake_ytdlp):
            await legacy.cyt(update, context)
        self.assertEqual(calls, ["https://www.youtube.com/watch?v=abc"])

    async def test_cyt_ignores_non_youtube_links(self) -> None:
        calls: list[str] = []

        async def fake_ytdlp(update, context, url):
            calls.append(url)

        update, context = self.invoke(
            "/cyt https://example.com/watch?v=abc", ["https://example.com/watch?v=abc"]
        )
        with patch.object(legacy, "_ytdlp_download", side_effect=fake_ytdlp):
            await legacy.cyt(update, context)
        self.assertEqual(calls, [])

    # --- /usmedia -----------------------------------------------------------
    async def test_usmedia_updates_saved_media(self) -> None:
        old = FakeMessage("", self.h.chat, self.h.user, message_id=3,
                          photo=[SimpleNamespace(file_id="OLD", width=10, height=10)])
        u, c = self.invoke("/smedia kucing", ["kucing"], message=FakeMessage(
            "/smedia kucing", self.h.chat, self.h.user, reply_to_message=old))
        await media.smedia(u, c)

        new = FakeMessage("", self.h.chat, self.h.user, message_id=4,
                          photo=[SimpleNamespace(file_id="NEW", width=20, height=20)])
        u, c = self.invoke("/usmedia kucing", ["kucing"], message=FakeMessage(
            "/usmedia kucing", self.h.chat, self.h.user, reply_to_message=new))
        await legacy.usmedia(u, c)
        entry = await self.h.runtime.services.media.lookup(self.h.chat.id, "kucing")
        self.assertEqual(entry.media_id, "NEW")
        self.assertIn("kucing", u.effective_message.replies[0])

    async def test_usmedia_requires_reply(self) -> None:
        update, context = self.invoke("/usmedia kucing", ["kucing"])
        await legacy.usmedia(update, context)
        self.assertTrue(update.effective_message.replies)

    # --- /umedia ------------------------------------------------------------
    async def test_umedia_resends_rows_without_image_size(self) -> None:
        await self.h.db.execute(
            "INSERT INTO media (nomor, waktu, chat_id, chat_type, media_tipe, media_keyword, "
            "media_id, thumb_id, image_size) VALUES (1, '2026-12-31 10:00:00', ?, 'supergroup', "
            "'photo', 'lama', 'FILEID', NULL, NULL)",
            (self.h.runtime.settings.media_target_chat_id,),
        )
        update, context = self.invoke("/umedia", [])
        await legacy.umedia(update, context)
        names = [name for name, _a, _k in self.h.bot.calls]
        self.assertIn("send_photo", names)
        self.assertIn("send_message", names)

    # --- /itungin -----------------------------------------------------------
    async def test_itungin_without_keys_reports(self) -> None:
        target = FakeMessage("", self.h.chat, FakeUser(8, "a"), message_id=2,
                             photo=[SimpleNamespace(file_id="F1")])
        update, context = self.invoke("/itungin", message=FakeMessage(
            "/itungin", self.h.chat, self.h.user, reply_to_message=target))
        await legacy.itungin(update, context)
        self.assertIn("MathPix/Wolfram", update.effective_message.replies[0])

    async def test_itungin_ocrs_then_solves(self) -> None:
        client = FakeLegacyClient(
            post=FakeResponse({"latex_styled": "x^2+1"}),
            get=FakeResponse(text="2 x", status_code=200),
        )
        self.with_client(
            client, mathpix_app_id="id", mathpix_app_key="key", wolfram_app_id="w"
        )

        async def _bytes():
            return bytearray(b"img")

        fake_file = SimpleNamespace(download_as_bytearray=_bytes)

        async def _get_file(*_args, **_kwargs):
            return fake_file

        self.h.bot.get_file = _get_file  # type: ignore[method-assign]
        target = FakeMessage("", self.h.chat, FakeUser(8, "a"), message_id=2,
                             photo=[SimpleNamespace(file_id="F1")])
        update, context = self.invoke("/itungin", message=FakeMessage(
            "/itungin", self.h.chat, self.h.user, reply_to_message=target))
        await legacy.itungin(update, context)
        self.assertEqual(update.effective_message.replies, ["x^2+1", "2 x"])
        self.assertEqual(client.calls[0][1], "https://api.mathpix.com/v3/text")
        self.assertEqual(client.calls[1][1], "https://api.wolframalpha.com/v1/result")

    async def test_itungin_rejects_non_photo(self) -> None:
        target = FakeMessage("hai", self.h.chat, FakeUser(8, "a"), message_id=2)
        update, context = self.invoke("/itungin", message=FakeMessage(
            "/itungin", self.h.chat, self.h.user, reply_to_message=target))
        await legacy.itungin(update, context)
        self.assertEqual(update.effective_message.replies, ["cuma bisa baca gambar"])


class LegacyRegistrationTests(unittest.TestCase):
    def test_legacy_commands_are_registered_with_only_the_opt_in_flag(self) -> None:
        import pathlib
        import tempfile

        from timerbot.app import build_application
        from timerbot.config import Settings

        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            application = build_application(
                Settings(
                    token="1:T", base_dir=base, db_path=base / "d", log_dir=base / "l",
                    gambar_dir=base / "g", static_dir=base / "s",
                    enable_legacy_commands=True,
                )
            )
            commands = {
                command
                for handlers in application.handlers.values()
                for handler in handlers
                if hasattr(handler, "commands")
                for command in handler.commands
            }
            self.assertTrue({"cm", "cyt", "usmedia", "umedia", "itungin"} <= commands)


if __name__ == "__main__":
    unittest.main()
