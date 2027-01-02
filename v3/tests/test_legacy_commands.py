"""Tests for the opt-in legacy commands (/cm, /cyt, /usmedia, /umedia, /itungin)."""
from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from timerbot.infrastructure.integrations import youtube

from timerbot.infrastructure.telegram.handlers import legacy, media
from tests.support import BotHarness, FakeChat, FakeMessage, FakeUser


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
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(-1001162202776)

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
        self.assertEqual(client.calls[0][1], "http://api.test/api/ig?url=https%3A%2F%2Fwww.instagram.com%2Fp%2Fabc%2F")
        self.assertTrue(any(name == "send_media_group" for name, _a, _k in self.h.bot.calls))
        # processing placeholder is sent first and deleted after the media went out
        self.assertEqual(update.effective_message.replies[0], "⏳ processing...")
        self.assertTrue(update.effective_message.replies_to[0].deleted)

    async def test_cm_sends_api_token_header(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({
                "success": True,
                "caption": "cap",
                "media": [{"url": "https://cdn.test/1.jpg"}],
            })
        )
        self.with_client(client, api_socmed_base="http://api.test", api_socmed_token="tok-123")
        update, context = self.invoke(
            "/cm https://www.instagram.com/p/abc/", ["https://www.instagram.com/p/abc/"]
        )
        await legacy.cm(update, context)
        headers = client.calls[0][2].get("headers") or {}
        self.assertEqual(headers.get("x-api-token"), "tok-123")

    async def test_cm_caption_has_link_and_user(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({
                "success": True,
                "username": "someone",
                "fullname": "Some One",
                "caption": "",
                "media": [{"url": "https://cdn.test/1.jpg"}],
            })
        )
        self.with_client(client, api_socmed_base="http://api.test")
        update, context = self.invoke(
            "/cm https://www.instagram.com/p/abc/", ["https://www.instagram.com/p/abc/"]
        )
        await legacy.cm(update, context)
        kwargs = [k for name, _a, k in self.h.bot.calls if name == "send_media_group"][0]
        cap = kwargs["media"][0].caption
        self.assertIn("https://www.instagram.com/p/abc/", cap)
        self.assertIn("@someone (Some One)", cap)

    async def test_cm_reply_without_args_uses_replied_link(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({
                "success": True,
                "username": "someone",
                "caption": "cap",
                "media": [{"url": "https://cdn.test/1.jpg"}],
            })
        )
        self.with_client(client, api_socmed_base="http://api.test")
        update, context = self.invoke("/cm", [])
        update.effective_message.reply_to_message = FakeMessage(
            "cek ini https://www.instagram.com/p/abc/",
            update.effective_chat,
            update.effective_user,
            message_id=77,
        )
        await legacy.cm(update, context)
        self.assertEqual(
            client.calls[0][1],
            "http://api.test/api/ig?url=https%3A%2F%2Fwww.instagram.com%2Fp%2Fabc%2F",
        )
        media_calls = [k for name, _a, k in self.h.bot.calls if name == "send_media_group"]
        self.assertTrue(media_calls)
        self.assertEqual(media_calls[0].get("reply_to_message_id"), 77)
        self.assertEqual(update.effective_message.reply_kwargs[0].get("reply_to_message_id"), 77)

    async def test_cm_reports_api_failure(self) -> None:
        client = FakeLegacyClient(get=FakeResponse({"success": False, "msg": "gagal total"}))
        self.with_client(client, api_socmed_base="http://api.test")
        update, context = self.invoke("/cm https://vt.tiktok.com/x/", ["https://vt.tiktok.com/x/"])
        await legacy.cm(update, context)
        self.assertEqual(update.effective_message.replies, ["⏳ processing..."])
        self.assertEqual(update.effective_message.replies_to[0].edits, ["gagal total"])

    async def test_cm_edits_placeholder_when_no_media(self) -> None:
        client = FakeLegacyClient(get=FakeResponse({"success": True, "caption": "cap", "media": []}))
        self.with_client(client, api_socmed_base="http://api.test")
        update, context = self.invoke("/cm https://vt.tiktok.com/x/", ["https://vt.tiktok.com/x/"])
        await legacy.cm(update, context)
        self.assertEqual(update.effective_message.replies_to[0].edits, ["cap"])

    async def test_send_media_chunks_does_not_retry_on_timeout(self) -> None:
        from telegram.error import TimedOut

        calls: list[dict] = []

        class _Bot:
            async def send_media_group(self, *args, **kwargs):
                calls.append(kwargs)
                raise TimedOut()

        await legacy._send_media_chunks(_Bot(), 1, ["m"], None)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].get("read_timeout"), 120)

    def test_cyt_audio_flag_parsing(self) -> None:
        self.assertIsNone(legacy._cyt_audio_format([]))
        self.assertIsNone(legacy._cyt_audio_format(["https://youtu.be/x"]))
        self.assertEqual(legacy._cyt_audio_format(["--audio", "https://youtu.be/x"]), "opus")
        self.assertEqual(legacy._cyt_audio_format(["--audio", "mp3", "https://youtu.be/x"]), "mp3")
        self.assertEqual(legacy._cyt_audio_format(["--audio=flac", "https://youtu.be/x"]), "flac")
        self.assertEqual(legacy._cyt_audio_format(["--audio=bogus", "https://youtu.be/x"]), "opus")

    async def test_cyt_audio_flag_passes_format_to_download(self) -> None:
        calls: list[dict] = []

        async def fake_ytdlp(update, context, url, **kwargs):
            calls.append({"url": url, **kwargs})

        update, context = self.invoke("/cyt --audio https://youtu.be/abc", ["--audio", "https://youtu.be/abc"])
        with patch.object(legacy, "_ytdlp_download", side_effect=fake_ytdlp):
            await legacy.cyt(update, context)
        self.assertEqual(calls[0]["url"], "https://youtu.be/abc")
        self.assertEqual(calls[0]["audio_format"], "opus")

    def test_cyt_video_flag_parsing(self) -> None:
        self.assertIsNone(legacy._cyt_video_height([]))
        self.assertIsNone(legacy._cyt_video_height(["https://youtu.be/x"]))
        self.assertEqual(legacy._cyt_video_height(["--video", "1080"]), 1080)
        self.assertEqual(legacy._cyt_video_height(["--video=480"]), 480)
        self.assertIsNone(legacy._cyt_video_height(["--video", "abc"]))
        self.assertIsNone(legacy._cyt_video_height(["--video", "99999"]))

    async def test_cyt_flags_after_url_are_parsed(self) -> None:
        calls: list[dict] = []

        async def fake_ytdlp(update, context, url, **kwargs):
            calls.append({"url": url, **kwargs})

        update, context = self.invoke(
            "/cyt https://youtu.be/abc --video 1080", ["https://youtu.be/abc", "--video", "1080"]
        )
        with patch.object(legacy, "_ytdlp_download", side_effect=fake_ytdlp):
            await legacy.cyt(update, context)
        self.assertEqual(calls[0]["url"], "https://youtu.be/abc")
        self.assertEqual(calls[0]["max_height"], 1080)
        self.assertIsNone(calls[0]["audio_format"])

        calls.clear()
        update, context = self.invoke(
            "/cyt https://youtu.be/abc --audio mp3", ["https://youtu.be/abc", "--audio", "mp3"]
        )
        with patch.object(legacy, "_ytdlp_download", side_effect=fake_ytdlp):
            await legacy.cyt(update, context)
        self.assertEqual(calls[0]["audio_format"], "mp3")
        self.assertIsNone(calls[0]["max_height"])

    async def test_await_with_idle_timeout_keeps_running_while_progress(self) -> None:
        import asyncio
        import time as _time

        last = [_time.monotonic()]

        async def ticker():
            for _ in range(6):
                await asyncio.sleep(0.05)
                last[0] = _time.monotonic()
            return "done"

        result = await legacy._await_with_idle_timeout(ticker(), last, timeout=0.15, poll=0.02)
        self.assertEqual(result, "done")

    async def test_await_with_idle_timeout_raises_when_stuck(self) -> None:
        import asyncio
        import time as _time

        last = [_time.monotonic()]

        async def sleeper():
            await asyncio.sleep(5)

        with self.assertRaises(asyncio.TimeoutError):
            await legacy._await_with_idle_timeout(sleeper(), last, timeout=0.1, poll=0.02)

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

        async def fake_ytdlp(update, context, url, **kwargs):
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

        async def fake_ytdlp(update, context, url, **kwargs):
            calls.append(url)

        update, context = self.invoke(
            "/cyt https://youtu.be/abc", ["https://youtu.be/abc"]
        )
        with patch.object(legacy, "_ytdlp_download", side_effect=fake_ytdlp):
            await legacy.cyt(update, context)
        self.assertEqual(calls, ["https://youtu.be/abc"])

    async def test_cyt_without_api_key_goes_straight_to_ytdlp(self) -> None:
        calls: list[str] = []

        async def fake_ytdlp(update, context, url, **kwargs):
            calls.append(url)

        update, context = self.invoke(
            "/cyt https://www.youtube.com/watch?v=abc", ["https://www.youtube.com/watch?v=abc"]
        )
        with patch.object(legacy, "_ytdlp_download", side_effect=fake_ytdlp):
            await legacy.cyt(update, context)
        self.assertEqual(calls, ["https://www.youtube.com/watch?v=abc"])

    async def test_cyt_ignores_non_youtube_links(self) -> None:
        calls: list[str] = []

        async def fake_ytdlp(update, context, url, **kwargs):
            calls.append(url)

        update, context = self.invoke(
            "/cyt https://example.com/watch?v=abc", ["https://example.com/watch?v=abc"]
        )
        with patch.object(legacy, "_ytdlp_download", side_effect=fake_ytdlp):
            await legacy.cyt(update, context)
        self.assertEqual(calls, [])
        # the user gets told why nothing happened instead of silence
        self.assertIn("bukan YouTube", update.effective_message.replies[0])

    async def test_cyt_without_args_returns_usage(self) -> None:
        update, context = self.invoke("/cyt", [])
        await legacy.cyt(update, context)
        self.assertTrue(update.effective_message.replies)
        text = update.effective_message.replies[0]
        self.assertIn("/cyt <url youtube>", text)
        self.assertIn("--cookies", text)

    async def test_cm_without_link_returns_usage(self) -> None:
        update, context = self.invoke("/cm", [])
        await legacy.cm(update, context)
        self.assertIn("/cm <link sosmed>", update.effective_message.replies[0])

    async def test_cm_with_unknown_link_is_reported(self) -> None:
        update, context = self.invoke(
            "/cm https://example.com/x", ["https://example.com/x"]
        )
        await legacy.cm(update, context)
        self.assertIn("tidak dikenali", update.effective_message.replies[0])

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
            # the /cyt card buttons are handled by a CallbackQueryHandler
            callbacks = [
                handler
                for handlers in application.handlers.values()
                for handler in handlers
                if getattr(handler, "pattern", None) is not None
                and getattr(handler.pattern, "pattern", "") == r"^yt\|"
            ]
            self.assertEqual(len(callbacks), 1)


class YoutubeCardTests(unittest.TestCase):
    """Caption/keyboard helpers mirroring the reference card layout."""

    def test_caption_has_every_reference_line(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        caption = youtube.build_caption(
            title="Girls with cats vs Boys with cats 😸 #cats #cutecat",
            channel="FunnyCatTv 10",
            upload_date="2025-01-24",
            duration=23,
            view_count=37_700_000,
            filesize=365_568,
            height=480,
        )
        self.assertIn("Girls with cats vs Boys", caption)
        self.assertIn("📺 Channel: FunnyCatTv 10", caption)
        self.assertIn("📅 Uploaded: Jan 24, 2025", caption)
        self.assertIn("⏱ Duration: 0:23", caption)
        self.assertIn("👁 Views: 37.7M", caption)
        self.assertIn("📺 Format: Video 480p", caption)
        self.assertIn("📦 Size: 357 KB", caption)

    def test_audio_caption_states_format(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        caption = youtube.build_caption(
            title="Song", audio_only=True, audio_format="mp3", filesize=365_568
        )
        self.assertIn("🎵 Format: Audio only (MP3)", caption)
        self.assertNotIn("Resolution", caption)

    def test_title_with_underscore_is_markdown_escaped(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        caption = youtube.build_caption(title="my_video_title", channel="c")
        self.assertIn(r"my\_video\_title", caption)

    def test_keyboard_has_audio_resolutions_and_link(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        markup = youtube.build_keyboard("dQw4w9WgXcQ", "https://youtu.be/dQw4w9WgXcQ", 582005141)
        rows = markup["inline_keyboard"]
        flat = [b for row in rows for b in row]
        labels = [b["text"] for b in flat]
        for label in ("🎵 MP3", "🎵 AAC", "🎵 FLAC", "🎵 WAV", "🎵 OPUS", "🎵 OGG"):
            self.assertIn(label, labels)
        for label in ("📺 144p", "📺 360p", "📺 480p", "📺 720p", "📺 1080p"):
            self.assertIn(label, labels)
        link = flat[-1]
        self.assertEqual(link, {"text": "▶️ Watch on YouTube", "url": "https://youtu.be/dQw4w9WgXcQ"})
        audio_button = next(b for b in flat if b["text"] == "🎵 MP3")
        self.assertEqual(audio_button["callback_data"], "yt|audio|dQw4w9WgXcQ|mp3|582005141")
        video_button = next(b for b in flat if b["text"] == "📺 720p")
        self.assertEqual(video_button["callback_data"], "yt|video|dQw4w9WgXcQ|720|582005141")
        # 64-byte callback_data limit
        self.assertTrue(all(len(b.get("callback_data", "").encode()) <= 64 for b in flat))

    def test_keyboard_without_user_id_still_valid(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        markup = youtube.build_keyboard("abc", "https://youtu.be/abc")
        flat = [b for row in markup["inline_keyboard"] for b in row]
        button = next(b for b in flat if b["text"] == "🎵 MP3")
        self.assertEqual(button["callback_data"], "yt|audio|abc|mp3")

    def test_parse_callback(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        self.assertEqual(
            youtube.parse_callback("yt|audio|dQw4w9WgXcQ|mp3|42"),
            ("audio", "dQw4w9WgXcQ", "mp3", "42"),
        )
        self.assertEqual(
            youtube.parse_callback("yt|video|dQw4w9WgXcQ|480"),
            ("video", "dQw4w9WgXcQ", "480", ""),
        )
        self.assertIsNone(youtube.parse_callback("ex:arg:42"))
        self.assertIsNone(youtube.parse_callback("yt|other|abc|mp3"))
        self.assertIsNone(youtube.parse_callback("yt|audio||mp3"))

    def test_caption_never_leaves_an_open_entity_when_truncated(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        caption = youtube.build_caption(
            title="A" * 1200, channel="C" * 300, upload_date="2025-01-01",
            duration=10, view_count=1, filesize=100, height=480,
        )
        self.assertLessEqual(len(caption), 1024)
        self.assertEqual(caption.count("**"), 2)  # bold title closed
        self.assertTrue(caption.startswith("🎬 **"))
        self.assertIn("**", caption.splitlines()[0][-3:])

    def test_formatters(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        self.assertEqual(youtube.format_duration(23), "0:23")
        self.assertEqual(youtube.format_duration(3723), "1:02:03")
        self.assertEqual(youtube.format_duration(None), "N/A")
        self.assertEqual(youtube.format_views(37_700_000), "37.7M")
        self.assertEqual(youtube.format_views(1_500), "1.5K")
        self.assertEqual(youtube.format_views(None), "N/A")
        self.assertEqual(youtube.format_upload_date("2025-01-24"), "Jan 24, 2025")
        self.assertEqual(youtube.format_upload_date(""), "N/A")
        self.assertEqual(youtube.format_size(365_568), "357 KB")
        self.assertEqual(youtube.format_size(None), "N/A")


class YtCallbackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(-1001162202776)

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_callback_downloads_audio_and_sends_audio_message(self) -> None:
        from tempfile import TemporaryDirectory

        answered: list = []

        async def answer(text=None, **kwargs):
            answered.append(text)

        with TemporaryDirectory() as tmp:
            audio_file = Path(tmp) / "song.mp3"
            audio_file.write_bytes(b"mp3" * 16)
            download = youtube.Download(
                path=audio_file, title="Song", duration=60, video_id="abc12345678",
                audio_only=True, audio_format="mp3", filesize=1024,
                webpage_url="https://www.youtube.com/watch?v=abc12345678",
            )
            query = SimpleNamespace(
                data="yt|audio|abc12345678|mp3|42",
                answer=answer,
                from_user=SimpleNamespace(id=42),
                message=SimpleNamespace(message_id=9, chat=SimpleNamespace(id=-100)),
            )
            update = SimpleNamespace(callback_query=query, effective_message=None)
            before = len(self.h.bot.calls)
            with patch.object(youtube, "available", return_value=True), patch.object(
                youtube, "download_sync", return_value=download
            ) as dl, patch.object(youtube, "thumbnail_sync", return_value=None):
                await legacy.yt_callback(update, self.h.context())
        self.assertEqual(answered[0], "Mengunduh MP3...")
        self.assertEqual(dl.call_args.kwargs["audio_only"], True)
        self.assertEqual(dl.call_args.kwargs["audio_format"], "mp3")
        names = [name for name, _a, _k in self.h.bot.calls[before:]]
        self.assertIn("send_audio", names)
        self.assertNotIn("send_video", names)
        audio_call = next(k for n, _a, k in self.h.bot.calls[before:] if n == "send_audio")
        self.assertIn("Audio only (MP3)", audio_call["caption"])
        self.assertEqual(audio_call["title"], "Song")
        self.assertIn("reply_markup", audio_call)

    async def test_other_user_cannot_press_the_button(self) -> None:
        from types import SimpleNamespace

        answered: list[dict] = []

        async def answer(text=None, **kwargs):
            answered.append({"text": text, **kwargs})

        query = SimpleNamespace(
            data="yt|audio|abc12345678|mp3|42",
            answer=answer,
            from_user=SimpleNamespace(id=999),
            message=SimpleNamespace(message_id=9, chat=SimpleNamespace(id=-100)),
        )
        update = SimpleNamespace(callback_query=query, effective_message=None)
        before = len(self.h.bot.calls)
        with patch.object(youtube, "download_sync") as dl:
            await legacy.yt_callback(update, self.h.context())
        self.assertEqual(dl.call_count, 0)
        self.assertTrue(answered and answered[0].get("show_alert"))
        self.assertIn("milik pemilik", answered[0]["text"])
        self.assertEqual(len(self.h.bot.calls), before)

    async def test_double_tap_is_dropped_while_a_download_runs(self) -> None:
        import asyncio as _asyncio
        from types import SimpleNamespace
        from tempfile import TemporaryDirectory

        answered: list = []
        started = _asyncio.Event()
        release = _asyncio.Event()
        calls: list[str] = []

        async def answer(text=None, **kwargs):
            answered.append(text)

        with TemporaryDirectory() as tmp:
            video_file = Path(tmp) / "v.mp4"
            video_file.write_bytes(b"v" * 16)
            download = youtube.Download(
                path=video_file, title="V", duration=30, resolution="1280x720",
                video_id="abc12345678", filesize=2048,
                webpage_url="https://www.youtube.com/watch?v=abc12345678",
            )

            def fake_download(*args, **kwargs):
                calls.append("dl")
                return download

            async def slow_send(*args, **kwargs):
                started.set()
                await release.wait()

            query = SimpleNamespace(
                data="yt|video|abc12345678|720", answer=answer,
                from_user=SimpleNamespace(id=42),
                message=SimpleNamespace(message_id=9, chat=SimpleNamespace(id=-100)),
            )
            update = SimpleNamespace(callback_query=query, effective_message=None)
            with patch.object(youtube, "available", return_value=True), patch.object(
                youtube, "download_sync", side_effect=fake_download
            ), patch.object(youtube, "thumbnail_sync", return_value=None), patch.object(
                legacy, "_send_youtube_media", side_effect=slow_send
            ):
                first = _asyncio.create_task(legacy.yt_callback(update, self.h.context()))
                await _asyncio.wait_for(started.wait(), 5)
                await legacy.yt_callback(update, self.h.context())
                release.set()
                await _asyncio.wait_for(first, 10)
        self.assertEqual(calls, ["dl"])
        self.assertIn("Masih mengunduh", " ".join(str(a) for a in answered))
        self.assertFalse(legacy._YT_LOCKS.get((-100, 42, "abc12345678")) is not None and
                         legacy._YT_LOCKS[(-100, 42, "abc12345678")].locked())

    async def test_pressed_button_is_removed_from_both_keyboards(self) -> None:
        from types import SimpleNamespace
        from tempfile import TemporaryDirectory
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup

        async def answer(text=None, **kwargs):
            pass

        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton("MP3", callback_data="yt|audio|abc12345678|mp3|42"),
            InlineKeyboardButton("AAC", callback_data="yt|audio|abc12345678|aac|42"),
        ]])
        with TemporaryDirectory() as tmp:
            audio_file = Path(tmp) / "song.mp3"
            audio_file.write_bytes(b"mp3" * 16)
            download = youtube.Download(
                path=audio_file, title="Song", duration=60, video_id="abc12345678",
                audio_only=True, audio_format="mp3", filesize=1024,
                webpage_url="https://www.youtube.com/watch?v=abc12345678",
            )
            query = SimpleNamespace(
                data="yt|audio|abc12345678|mp3|42", answer=answer,
                from_user=SimpleNamespace(id=42),
                message=SimpleNamespace(
                    message_id=9, chat=SimpleNamespace(id=-100), reply_markup=markup,
                ),
            )
            update = SimpleNamespace(callback_query=query, effective_message=None)
            before = len(self.h.bot.calls)
            with patch.object(youtube, "available", return_value=True), patch.object(
                youtube, "download_sync", return_value=download
            ), patch.object(youtube, "thumbnail_sync", return_value=None):
                await legacy.yt_callback(update, self.h.context())
        markup_calls = [
            k for n, _a, k in self.h.bot.calls[before:] if n == "edit_message_reply_markup"
        ]
        self.assertEqual(len(markup_calls), 1)
        edited = markup_calls[0]["reply_markup"]
        labels = [b.text for row in edited.inline_keyboard for b in row]
        self.assertNotIn("MP3", labels)
        self.assertIn("AAC", labels)
        audio_call = next(
            k for n, _a, k in self.h.bot.calls[before:] if n == "send_audio"
        )
        sent_labels = [
            b.text for row in audio_call["reply_markup"].inline_keyboard for b in row
        ]
        self.assertNotIn("🎵 MP3", sent_labels)
        self.assertIn("🎵 AAC", sent_labels)

    async def test_callback_downloads_requested_resolution(self) -> None:
        from types import SimpleNamespace
        from tempfile import TemporaryDirectory

        async def answer(text=None, **kwargs):
            pass

        with TemporaryDirectory() as tmp:
            video_file = Path(tmp) / "v.mp4"
            video_file.write_bytes(b"v" * 16)
            download = youtube.Download(
                path=video_file, title="V", duration=30, resolution="1280x720",
                video_id="abc12345678", filesize=2048,
                webpage_url="https://www.youtube.com/watch?v=abc12345678",
            )
            query = SimpleNamespace(
                data="yt|video|abc12345678|720",
                answer=answer,
                from_user=SimpleNamespace(id=42),
                message=SimpleNamespace(message_id=9, chat=SimpleNamespace(id=-100)),
            )
            update = SimpleNamespace(callback_query=query, effective_message=None)
            before = len(self.h.bot.calls)
            with patch.object(youtube, "available", return_value=True), patch.object(
                youtube, "download_sync", return_value=download
            ) as dl, patch.object(youtube, "thumbnail_sync", return_value=None):
                await legacy.yt_callback(update, self.h.context())
        self.assertEqual(dl.call_args.kwargs["max_height"], 720)
        names = [name for name, _a, _k in self.h.bot.calls[before:]]
        self.assertIn("send_video", names)
        video_call = next(k for n, _a, k in self.h.bot.calls[before:] if n == "send_video")
        self.assertIn("Video 720p", video_call["caption"])


class LegacyGateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    def invoke(self, text="", args=None, **kw):
        return self.h.invoke(text, args, **kw)

    async def enable(self, chat_id: int, *fields: str) -> None:
        for field in fields:
            await self.h.runtime.services.settings.set_flag(chat_id, "supergroup", field, "ON")

    async def test_cm_silent_for_non_sudo_when_ig_off(self) -> None:
        update, context = self.invoke(
            "/cm https://www.instagram.com/p/abc/", ["https://www.instagram.com/p/abc/"]
        )
        await legacy.cm(update, context)
        self.assertEqual(update.effective_message.replies, [])

    async def test_cm_sudo_allowed_outside_whitelist(self) -> None:
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(-100999)  # group not in the whitelist
        update, context = self.invoke("/cm", [])
        await legacy.cm(update, context)
        self.assertTrue(update.effective_message.replies)
        self.assertIn("/cm <link sosmed>", update.effective_message.replies[0])

    async def test_cm_sudo_allowed_in_dm(self) -> None:
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(self.h.sudo_id, chat_type="private")
        update, context = self.invoke("/cm", [])
        await legacy.cm(update, context)
        self.assertIn("/cm <link sosmed>", update.effective_message.replies[0])

    async def test_cm_non_sudo_allowed_in_whitelisted_chat(self) -> None:
        self.h.chat = FakeChat(-1001162202776)
        update, context = self.invoke("/cm", [])
        await legacy.cm(update, context)
        self.assertIn("/cm <link sosmed>", update.effective_message.replies[0])

    async def test_cyt_silent_for_non_sudo_when_youtube_off(self) -> None:
        await self.h.runtime.services.settings.set_flag(-100, "supergroup", "youtube", "OFF")
        update, context = self.invoke("/cyt https://youtu.be/x", ["https://youtu.be/x"])
        await legacy.cyt(update, context)
        self.assertEqual(update.effective_message.replies, [])

    async def test_cyt_silent_in_dm_for_non_sudo(self) -> None:
        self.h.chat = FakeChat(42, chat_type="private")
        update, context = self.invoke("/cyt https://youtu.be/x", ["https://youtu.be/x"])
        await legacy.cyt(update, context)
        self.assertEqual(update.effective_message.replies, [])

    async def test_autodl_downloads_social_link_in_whitelisted_chat(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({
                "success": True,
                "caption": "cap",
                "media": [{"url": "https://cdn.test/1.jpg"}],
            })
        )
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        self.h.runtime.settings = replace(
            self.h.runtime.settings, api_socmed_base="http://api.test"
        )
        self.h.chat = FakeChat(-1001162202776)  # whitelisted, non-sudo user 42
        await self.enable(-1001162202776, "ig")
        update, context = self.h.invoke("lihat ini https://www.instagram.com/p/abc/")
        await legacy.autodl(update, context)
        self.assertTrue(client.calls)
        self.assertTrue(any(name == "send_media_group" for name, _a, _k in self.h.bot.calls))
        # the user's own message is not a /cm command and must stay
        self.assertFalse(update.effective_message.deleted)

    async def test_cm_command_works_for_non_sudo_in_whitelisted_chat(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({
                "success": True,
                "caption": "cap",
                "media": [{"url": "https://cdn.test/1.jpg"}],
            })
        )
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        self.h.runtime.settings = replace(
            self.h.runtime.settings, api_socmed_base="http://api.test"
        )
        self.h.chat = FakeChat(-1001162202776)  # whitelisted, non-sudo user 42
        await self.enable(-1001162202776, "ig")
        update, context = self.h.invoke(
            "/cm https://www.instagram.com/p/abc/", ["https://www.instagram.com/p/abc/"]
        )
        await legacy.cm(update, context)
        self.assertTrue(client.calls)
        self.assertTrue(any(name == "send_media_group" for name, _a, _k in self.h.bot.calls))

    async def test_cyt_command_works_for_non_sudo_in_whitelisted_chat(self) -> None:
        calls: list[dict] = []

        async def fake_ytdlp(update, context, url, **kwargs):
            calls.append({"url": url, **kwargs})

        self.h.chat = FakeChat(-1001162202776)
        await self.enable(-1001162202776, "youtube")
        update, context = self.h.invoke("/cyt https://youtu.be/abc", ["https://youtu.be/abc"])
        with patch.object(legacy, "_ytdlp_download", side_effect=fake_ytdlp):
            await legacy.cyt(update, context)
        self.assertEqual(calls[0]["url"], "https://youtu.be/abc")

    async def test_autodl_bare_url_deletes_message(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({"success": True, "caption": "cap", "media": [{"url": "https://cdn.test/1.jpg"}]})
        )
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        self.h.runtime.settings = replace(
            self.h.runtime.settings, api_socmed_base="http://api.test"
        )
        self.h.chat = FakeChat(-1001162202776)
        await self.enable(-1001162202776, "ig")
        update, context = self.h.invoke("https://www.instagram.com/p/abc/")
        await legacy.autodl(update, context)
        self.assertTrue(update.effective_message.deleted)
        self.assertTrue(client.calls)

    async def test_autodl_url_with_args_keeps_message(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({"success": True, "caption": "cap", "media": [{"url": "https://cdn.test/1.jpg"}]})
        )
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        self.h.runtime.settings = replace(
            self.h.runtime.settings, api_socmed_base="http://api.test"
        )
        self.h.chat = FakeChat(-1001162202776)
        await self.enable(-1001162202776, "ig")
        update, context = self.h.invoke("https://www.instagram.com/p/abc/ lihat ini")
        await legacy.autodl(update, context)
        self.assertFalse(update.effective_message.deleted)
        self.assertTrue(client.calls)

    async def test_cm_command_always_deletes_message(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({"success": True, "caption": "cap", "media": [{"url": "https://cdn.test/1.jpg"}]})
        )
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        self.h.runtime.settings = replace(
            self.h.runtime.settings, api_socmed_base="http://api.test"
        )
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(-1001162202776)
        update, context = self.h.invoke(
            "/cm https://www.instagram.com/p/abc/", ["https://www.instagram.com/p/abc/"]
        )
        await legacy.cm(update, context)
        self.assertTrue(update.effective_message.deleted)
        first_kwargs = update.effective_message.reply_kwargs[0]
        self.assertFalse(first_kwargs.get("do_quote", True))
        self.assertIsNone(first_kwargs.get("reply_to_message_id"))

    async def test_cyt_command_always_deletes_message(self) -> None:
        async def fake_ytdlp(update, context, url, **kwargs):
            return None

        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(-1001162202776)
        update, context = self.h.invoke("/cyt https://youtu.be/abc", ["https://youtu.be/abc"])
        with patch.object(legacy, "_ytdlp_download", side_effect=fake_ytdlp):
            await legacy.cyt(update, context)
        self.assertTrue(update.effective_message.deleted)

    async def test_autodl_ignored_when_ig_off(self) -> None:
        client = FakeLegacyClient(get=FakeResponse({"success": True, "media": []}))
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        self.h.chat = FakeChat(-100999)
        await self.h.runtime.services.settings.set_flag(-100999, "supergroup", "ig", "OFF")
        update, context = self.h.invoke("https://www.instagram.com/p/abc/")
        await legacy.autodl(update, context)
        self.assertEqual(client.calls, [])
        self.assertEqual(update.effective_message.replies, [])

    async def test_autodl_ignores_commands(self) -> None:
        self.h.chat = FakeChat(-1001162202776)
        update, context = self.h.invoke("/cm https://www.instagram.com/p/abc/")
        await legacy.autodl(update, context)
        self.assertEqual(update.effective_message.replies, [])

    async def test_setting_ig_off_blocks_cm(self) -> None:
        self.h.chat = FakeChat(-100777)
        await self.enable(-100777, "ig")
        await self.h.runtime.services.settings.set_flag(-100777, "supergroup", "ig", "OFF")
        update, context = self.invoke(
            "/cm https://www.instagram.com/p/abc/", ["https://www.instagram.com/p/abc/"]
        )
        await legacy.cm(update, context)
        self.assertEqual(update.effective_message.replies, [])

    async def test_setting_reddit_off_blocks_reddit_cm(self) -> None:
        self.h.chat = FakeChat(-100777)
        await self.h.runtime.services.settings.set_flag(-100777, "supergroup", "reddit", "OFF")
        update, context = self.invoke(
            "/cm https://www.reddit.com/r/x/comments/abc/",
            ["https://www.reddit.com/r/x/comments/abc/"],
        )
        await legacy.cm(update, context)
        self.assertEqual(update.effective_message.replies, [])

    async def test_setting_reddit_off_keeps_instagram(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({"success": True, "caption": "c", "media": [{"url": "https://cdn.test/1.jpg"}]})
        )
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        self.h.runtime.settings = replace(
            self.h.runtime.settings, api_socmed_base="http://api.test"
        )
        self.h.chat = FakeChat(-100777)
        await self.h.runtime.services.settings.set_flag(-100777, "supergroup", "reddit", "OFF")
        await self.enable(-100777, "ig")
        update, context = self.h.invoke("https://www.instagram.com/p/abc/")
        await legacy.autodl(update, context)
        self.assertTrue(client.calls)

    async def test_sudo_bypasses_ig_off(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({"success": True, "caption": "c", "media": [{"url": "https://cdn.test/1.jpg"}]})
        )
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        self.h.runtime.settings = replace(
            self.h.runtime.settings, api_socmed_base="http://api.test"
        )
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(-100777)
        update, context = self.invoke(
            "/cm https://www.instagram.com/p/abc/", ["https://www.instagram.com/p/abc/"]
        )
        await legacy.cm(update, context)
        self.assertTrue(client.calls)


class SettingMenuTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(-100555)

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_setting_warns_in_private_chat(self) -> None:
        from timerbot.infrastructure.telegram.handlers import setting as setting_handler

        self.h.chat = FakeChat(self.h.sudo_id, chat_type="private")
        update, context = self.h.invoke("/setting", [])
        await setting_handler.setting(update, context)
        message = update.effective_message
        self.assertEqual(len(message.replies), 1)
        self.assertIn("cuma bisa dipakai di grup", message.replies[0])
        self.assertNotIn("reply_markup", message.reply_kwargs[0])

    async def test_setting_menu_has_inline_buttons(self) -> None:
        from timerbot.infrastructure.telegram.handlers import setting as setting_handler

        update, context = self.h.invoke("/setting", [])
        await setting_handler.setting(update, context)
        message = update.effective_message
        self.assertIn("• ig: ❌ OFF", message.replies[0])
        markup = message.reply_kwargs[0]["reply_markup"]
        datas = [btn.callback_data for row in markup.inline_keyboard for btn in row]
        self.assertFalse(any(d.startswith("set:sosmed") for d in datas))
        self.assertIn("set:youtube:ON", datas)
        self.assertIn("set:reddit:ON", datas)
        for platform in ("ig", "fb", "tiktok", "twitter", "threads"):
            self.assertIn(f"set:{platform}:ON", datas)
        self.assertFalse(any(d.startswith("set:capcut") for d in datas))
        # single toggle buttons for spam/nsfw (checked = ON), no separate OFF flags
        self.assertIn("set:spam:ON", datas)
        self.assertIn("set:nsfw:ON", datas)
        self.assertFalse(any(d in ("set:spam:OFF", "set:nsfw:OFF", "set:en:OFF", "set:asl:OFF") for d in datas))
        self.assertIn("set:asl:ON", datas)
        self.assertIn("set:asl:UMUR", datas)
        self.assertIn("set:close", datas)
        # days toggle: inactive day sets it, no 'en OFF' button
        self.assertIn("set:en:Mon", datas)
        self.assertEqual(sum(1 for d in datas if d.startswith("set:en:")), 7)
        self.assertTrue(any(d.startswith("set:en:") for d in datas))

    async def test_sudo_non_admin_can_use_setting(self) -> None:
        from types import SimpleNamespace

        from timerbot.infrastructure.telegram.handlers import setting as setting_handler

        chat = FakeChat(-100555)

        async def get_member(uid):
            return SimpleNamespace(status="member", user=SimpleNamespace(id=uid))

        chat.get_member = get_member
        self.h.chat = chat
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        update, context = self.h.invoke("/setting ig on", ["ig", "on"])
        await setting_handler.setting(update, context)
        self.assertIn("aktif", update.effective_message.replies[0])

        self.h.user = FakeUser(42, "biasa")
        update, context = self.h.invoke("/setting ig off", ["ig", "off"])
        await setting_handler.setting(update, context)
        self.assertIn("gak bisa", update.effective_message.replies[0])

    async def test_active_day_button_turns_english_day_off(self) -> None:
        from timerbot.infrastructure.telegram.handlers import setting as setting_handler

        await self.h.runtime.services.settings.set_english_day(-100555, "supergroup", "Mon")
        text, markup = await setting_handler.build_menu(self.h.runtime, -100555)
        datas = {btn.callback_data: btn.text for row in markup.inline_keyboard for btn in row}
        self.assertEqual(datas.get("set:en:OFF"), "✅ Mon")
        self.assertIn("set:en:Tue", datas)

        update, context = self.h.invoke("/setting en off", ["en", "off"])
        await setting_handler.setting(update, context)
        self.assertIsNone(await self.h.runtime.services.settings.english_day(-100555))

    async def test_setting_ig_text_command(self) -> None:
        from timerbot.infrastructure.telegram.handlers import setting as setting_handler

        update, context = self.h.invoke("/setting ig on", ["ig", "on"])
        await setting_handler.setting(update, context)
        self.assertIn("aktif", update.effective_message.replies[0])
        self.assertTrue(await self.h.runtime.services.settings.feature_enabled(-100555, "ig"))

        update, context = self.h.invoke("/setting ig off", ["ig", "off"])
        await setting_handler.setting(update, context)
        self.assertIn("non aktif", update.effective_message.replies[0])
        self.assertFalse(await self.h.runtime.services.settings.feature_enabled(-100555, "ig"))

    async def test_close_button_removes_keyboard(self) -> None:
        from types import SimpleNamespace

        from timerbot.infrastructure.telegram.handlers import setting as setting_handler

        class FakeQuery:
            def __init__(self, chat, user) -> None:
                self.data = "set:close"
                self.message = FakeMessage("menu", chat, user)
                self.answers: list[tuple] = []
                self.edits: list[tuple[str, object]] = []

            async def answer(self, text=None, show_alert=False):
                self.answers.append((text, show_alert))

            async def edit_message_text(self, text, reply_markup=None, parse_mode=None):
                self.edits.append((text, reply_markup))

        chat = FakeChat(-100555)
        user = FakeUser(self.h.sudo_id, "owner")
        query = FakeQuery(chat, user)
        update = SimpleNamespace(
            callback_query=query, effective_chat=chat, effective_user=user,
            effective_message=query.message,
        )
        _, context = self.h.invoke("/setting")
        await setting_handler.setting_callback(update, context)
        self.assertEqual(len(query.edits), 1)
        text, markup = query.edits[0]
        self.assertIsNone(markup)
        self.assertNotIn("Tekan tombol", text)
        self.assertIn("• ig:", text)
        self.assertTrue(any("ditutup" in str(a[0]) for a in query.answers))

    async def test_setting_callback_toggles_and_edits_message(self) -> None:
        from types import SimpleNamespace

        from timerbot.infrastructure.telegram.handlers import setting as setting_handler

        class FakeQuery:
            def __init__(self, chat, user) -> None:
                self.data = "set:youtube:OFF"
                self.message = FakeMessage("menu", chat, user)
                self.answers: list[tuple] = []
                self.edits: list[str] = []

            async def answer(self, text=None, show_alert=False):
                self.answers.append((text, show_alert))

            async def edit_message_text(self, text, reply_markup=None, parse_mode=None):
                self.edits.append(text)

        chat = FakeChat(-100555)
        user = FakeUser(self.h.sudo_id, "owner")
        query = FakeQuery(chat, user)
        update = SimpleNamespace(
            callback_query=query, effective_chat=chat, effective_user=user,
            effective_message=query.message,
        )
        _, context = self.h.invoke("/setting")
        await setting_handler.setting_callback(update, context)
        self.assertFalse(await self.h.runtime.services.settings.feature_enabled(-100555, "youtube"))
        self.assertTrue(any("tersimpan" in str(a[0]) for a in query.answers))
        self.assertTrue(query.edits)
        self.assertIn("• youtube: ❌ OFF", query.edits[0])

    async def test_setting_callback_answers_before_db_write(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        from timerbot.infrastructure.telegram.handlers import setting as setting_handler

        events: list[str] = []

        class FakeQuery:
            def __init__(self, chat, user) -> None:
                self.data = "set:spam:ON"
                self.message = FakeMessage("menu", chat, user)

            async def answer(self, text=None, show_alert=False):
                events.append("answer")

            async def edit_message_text(self, text, reply_markup=None, parse_mode=None):
                events.append("edit")

        chat = FakeChat(-100555)
        user = FakeUser(self.h.sudo_id, "owner")
        query = FakeQuery(chat, user)
        update = SimpleNamespace(
            callback_query=query, effective_chat=chat, effective_user=user,
            effective_message=query.message,
        )
        _, context = self.h.invoke("/setting")
        service = self.h.runtime.services.settings
        original = service.set_flag

        async def spy(chat_id, chat_type, field, value):
            events.append("write")
            await original(chat_id, chat_type, field, value)

        with patch.object(service, "set_flag", new=spy):
            await setting_handler.setting_callback(update, context)
        self.assertEqual(events[0], "answer")
        self.assertLess(events.index("answer"), events.index("write"))
        self.assertTrue(await service.feature_enabled(-100555, "spam"))

    async def test_settings_all_flags_reads_every_flag(self) -> None:
        service = self.h.runtime.services.settings
        await service.set_flag(-100555, "supergroup", "ig", "ON")
        await service.set_english_day(-100555, "supergroup", "Mon")
        flags = await service.all_flags(-100555)
        self.assertEqual(flags.get("ig"), "ON")
        self.assertEqual(flags.get("english_day"), "Mon")
        self.assertIsNone(flags.get("spam"))


class RichCaptionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(-100555)
        self.h.runtime.settings = replace(
            self.h.runtime.settings, api_socmed_base="http://api.test"
        )

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    def test_build_rich_caption_blockquote(self) -> None:
        caption = legacy.build_rich_caption(
            "https://instagram.com/p/x", "baris satu\nbaris dua", username="tvonenews",
            fullname="tvOne", platform="instagram",
        )
        self.assertIn(
            '<a href="https://instagram.com/p/x">@tvonenews on instagram</a> (tvOne)', caption
        )
        self.assertIn("<blockquote expandable>baris satu<br>baris dua</blockquote>", caption)

    def test_parse_media_items_thumbnail_fallbacks(self) -> None:
        from timerbot.infrastructure.integrations.social import parse_media_items

        # Twitter/X video entry without its own thumbnail -> top-level thumbnail
        payload = {
            "success": True,
            "thumbnail": "https://pbs.twimg.com/top.jpg",
            "media": [{"type": "video", "url": "https://v.test/x.mp4"}],
        }
        items = parse_media_items("api/twit", payload, "cap")
        self.assertEqual(items[0]["thumb"], "https://pbs.twimg.com/top.jpg".replace("twimg", "twimg"))

        # Threads video entry carries thumbnail_url instead of thumbnail
        payload = {
            "success": True,
            "media": [{"type": "video", "media_url": "https://v.test/t.mp4",
                       "thumbnail_url": "https://cdn.test/th.jpg"}],
        }
        items = parse_media_items("api/thread", payload, "cap")
        self.assertEqual(items[0]["thumb"], "https://cdn.test/th.jpg")

    def test_youtube_caption_html_hyperlinks_title(self) -> None:
        from timerbot.infrastructure.integrations import youtube as youtube_module

        html = youtube_module.build_caption_html(
            title="A & B", channel="chan", duration=125, view_count=1000,
            filesize=2 * 1024 * 1024, height=720, url="https://youtu.be/x",
        )
        self.assertIn('<a href="https://youtu.be/x"><b>🎬 A &amp; B</b></a>', html)
        self.assertIn("Video 720p", html)
        self.assertIn("2.0 MB", html)

    async def test_cm_single_media_uses_rich_caption(self) -> None:
        client = FakeLegacyClient(
            get=FakeResponse({
                "success": True, "caption": "Stasiun radio misterius",
                "username": "tvonenews", "fullname": "tvOne",
                "media": [{"url": "https://cdn.test/1.mp4", "type": "video"}],
            })
        )
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        rich_calls: list[dict] = []

        async def fake_rich(context, chat_id, **kwargs):
            rich_calls.append({"chat_id": chat_id, **kwargs})
            return True, ""

        update, context = self.h.invoke(
            "/cm https://www.instagram.com/p/abc/", ["https://www.instagram.com/p/abc/"]
        )
        with patch.object(legacy, "send_rich_media", side_effect=fake_rich):
            await legacy.cm(update, context)
        self.assertEqual(len(rich_calls), 1)
        call = rich_calls[0]
        self.assertIn("blockquote expandable", call["html"])
        self.assertIn("Stasiun radio misterius", call["html"])
        self.assertIn("@tvonenews on instagram", call["html"])
        self.assertEqual(call["items"], [{"kind": "video", "url": "https://cdn.test/1.mp4"}])
        self.assertFalse(any(name == "send_media_group" for name, _a, _k in self.h.bot.calls))

    async def test_cm_rich_url_rejected_falls_back_to_upload(self) -> None:
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace

        client = FakeLegacyClient(
            get=FakeResponse({
                "success": True, "caption": "cap x", "username": "streamvaulteu",
                "fullname": "StreamVault",
                "media": [{
                    "url": "https://video.twimg.com/x.mp4", "type": "video",
                    "thumbnail": "https://pbs.twimg.com/t.jpg",
                }],
            })
        )
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        rich_calls: list[dict] = []

        async def fake_rich(context, chat_id, **kwargs):
            rich_calls.append({"chat_id": chat_id, **kwargs})
            if len(rich_calls) == 1:
                return False, "Bad Request: failed to get HTTP URL content"
            return True, ""

        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "x.mp4"
        path.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        update, context = self.h.invoke(
            "/cm https://x.com/streamvaulteu/status/1", ["https://x.com/streamvaulteu/status/1"]
        )
        try:
            with patch.object(legacy, "send_rich_media", side_effect=fake_rich), patch.object(
                legacy, "download_media",
                new=AsyncMock(return_value=SimpleNamespace(success=True, path=path)),
            ):
                await legacy.cm(update, context)
        finally:
            tmp.cleanup()
        self.assertEqual(len(rich_calls), 2)
        first, second = rich_calls
        self.assertEqual(first["items"][0]["kind"], "video")
        self.assertIn("url", first["items"][0])
        self.assertEqual(first["items"][0]["thumb_url"], "https://pbs.twimg.com/t.jpg")
        self.assertEqual(second["items"][0]["kind"], "video")
        self.assertIn("path", second["items"][0])
        self.assertIn("thumb_path", second["items"][0])
        self.assertEqual(second["html"], first["html"])
        self.assertIn("@streamvaulteu on twitter", second["html"])
        self.assertFalse(any(name == "send_media_group" for name, _a, _k in self.h.bot.calls))

    async def test_youtube_video_uses_rich_caption(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v.mp4"
            path.write_bytes(b"\x00\x00\x00\x18ftypmp42")
            update, context = self.h.invoke("/x")
            rich_calls: list[dict] = []

            async def fake_rich(context, chat_id, **kwargs):
                rich_calls.append({"chat_id": chat_id, **kwargs})
                return True, ""

            from timerbot.infrastructure.integrations import youtube as youtube_module

            caption_html = youtube_module.build_caption_html(
                title="Judul", channel="chan", duration=10, url="https://youtu.be/x"
            )
            with patch.object(legacy, "send_rich_media", side_effect=fake_rich):
                await legacy._send_youtube_media(
                    context, update.effective_message, path, "**🎬 Judul**", None, None,
                    caption_html=caption_html,
                    duration=10, audio=False, title="Judul", performer="chan", reply=False,
                )
        self.assertEqual(len(rich_calls), 1)
        self.assertEqual(rich_calls[0]["items"][0]["kind"], "video")
        self.assertIn("https://youtu.be/x", rich_calls[0]["html"])
        self.assertIn("<b>🎬 Judul</b>", rich_calls[0]["html"])
        self.assertFalse(any(name == "send_video" for name, _a, _k in self.h.bot.calls))

    async def test_youtube_audio_uses_rich_caption(self) -> None:
        import tempfile
        from pathlib import Path

        from timerbot.infrastructure.integrations import youtube as youtube_module

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.mp3"
            path.write_bytes(b"ID3\x04\x00")
            update, context = self.h.invoke("/x")
            rich_calls: list[dict] = []

            async def fake_rich(context, chat_id, **kwargs):
                rich_calls.append({"chat_id": chat_id, **kwargs})
                return True, ""

            caption_html = youtube_module.build_caption_html(
                title="Judul", channel="chan", audio_only=True, audio_format="mp3", url="https://youtu.be/x"
            )
            with patch.object(legacy, "send_rich_media", side_effect=fake_rich):
                await legacy._send_youtube_media(
                    context, update.effective_message, path, "**🎬 Judul**", None, None,
                    caption_html=caption_html,
                    audio=True, title="Judul", performer="chan", reply=False,
                )
        self.assertEqual(len(rich_calls), 1)
        self.assertEqual(rich_calls[0]["items"][0]["kind"], "audio")
        self.assertIn("Audio only (MP3)", rich_calls[0]["html"])
        self.assertFalse(any(name == "send_audio" for name, _a, _k in self.h.bot.calls))

    def test_multi_media_refs_use_slideshow(self) -> None:
        from timerbot.infrastructure.telegram.rich import _with_media_refs

        media = [
            {"id": "m0", "media": {"type": "photo", "media": "attach://m0"}},
            {"id": "m1", "media": {"type": "photo", "media": "attach://m1"}},
        ]
        html = _with_media_refs("caption", media, "html")
        self.assertIn("<tg-slideshow>", html)
        self.assertEqual(html.count("<img"), 2)
        self.assertIn("caption", html)

class PingCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_ping_replies_pong_then_edits_with_ms(self) -> None:
        from timerbot.infrastructure.telegram.handlers import status

        h = await BotHarness().start()
        try:
            update, context = h.invoke("/ping")
            await status.ping(update, context)
            message = update.effective_message
            self.assertEqual(message.replies, ["pong"])
            edited = message.replies_to[0].edits
            self.assertTrue(edited)
            self.assertTrue(edited[0].startswith("pong — "))
            self.assertTrue(edited[0].endswith(" ms"))
        finally:
            await h.stop()


class BashAnsiTests(unittest.TestCase):
    def test_strip_ansi_removes_colours_and_cr(self) -> None:
        from timerbot.infrastructure.telegram.handlers.admin import strip_ansi

        raw = "\x1b[1m\x1b[36m1\x1b[39m\x1b[22m  kandang\n\x1b[32m\x1b[1monline\x1b[22m\x1b[39m"
        self.assertEqual(strip_ansi(raw), "1  kandang\nonline")
        self.assertEqual(strip_ansi("a\rb\rc"), "c")

if __name__ == "__main__":
    unittest.main()
