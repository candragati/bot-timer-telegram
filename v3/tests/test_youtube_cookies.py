"""Tests for ``/cyt --cookies``: net-export parsing, DB storage, replacement.

The real Chrome net-export capture used during development (2 MB, 22 YouTube
cookies incl. SID/LOGIN_INFO) is not in the repo; the fixtures here mirror its
shape: mostly redacted ``cookie: ***`` headers with a couple of raw cookie lines.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from timerbot.infrastructure.integrations import youtube_cookies as yc
from timerbot.infrastructure.telegram.handlers import legacy
from tests.support import BotHarness, FakeChat, FakeUser

SAMPLE_NETLOG = {
    "constants": {"activeFieldTrialGroups": ["SomeTrial:Enabled"]},
    "events": [
        {"params": {"headers": ["cookie: ***", "x-foo: bar"]}},
        {
            "params": {
                "headers": [
                    "cookie: VISITOR_INFO1_LIVE=visitor123; SID=sidvalue; "
                    "LOGIN_INFO=loginvalue===; __Secure-3PSID=psidvalue"
                ]
            }
        },
        {"params": {"headers": ["cookie: SID=short"]}},
    ],
    "polledData": {},
}
SAMPLE_JSON = json.dumps(
    [
        {
            "name": "SID",
            "value": "jsonsid",
            "domain": ".youtube.com",
            "path": "/",
            "secure": True,
            "expirationDate": 1893456000,
        }
    ]
)
SAMPLE_NETSCAPE = (
    "# Netscape HTTP Cookie File\n"
    ".youtube.com\tTRUE\t/\tTRUE\t0\tSID\tnetscape_sid\n"
)


class ParseTests(unittest.TestCase):
    def test_netlog_picks_the_longest_session_cookie_header(self) -> None:
        cookies = yc.parse_netlog_cookies(json.dumps(SAMPLE_NETLOG))
        by_name = {name: value for _d, _f, _p, _s, _e, name, value in cookies}
        self.assertEqual(by_name["SID"], "sidvalue")
        self.assertEqual(by_name["LOGIN_INFO"], "loginvalue===")  # '=' inside value
        self.assertEqual(by_name["VISITOR_INFO1_LIVE"], "visitor123")
        self.assertEqual(by_name["__Secure-3PSID"], "psidvalue")
        self.assertEqual(len(cookies), 4)  # the short SID header is ignored

    def test_netlog_redacted_only_returns_nothing(self) -> None:
        redacted = {"constants": {}, "events": [{"params": {"headers": ["cookie: ***"]}}], "polledData": {}}
        self.assertEqual(yc.parse_netlog_cookies(json.dumps(redacted)), [])

    def test_netscape_parser_roundtrip(self) -> None:
        cookies = yc.parse_netscape(SAMPLE_NETSCAPE)
        self.assertEqual(len(cookies), 1)
        self.assertEqual(cookies[0][5], "SID")
        self.assertEqual(cookies[0][6], "netscape_sid")

    def test_json_export_parser(self) -> None:
        cookies = yc.parse_json_cookies(SAMPLE_JSON)
        self.assertEqual(len(cookies), 1)
        self.assertEqual(cookies[0][5], "SID")
        self.assertEqual(cookies[0][6], "jsonsid")
        self.assertEqual(cookies[0][0], ".youtube.com")

    def test_json_parser_accepts_wrapped_list(self) -> None:
        wrapped = json.dumps({"cookies": json.loads(SAMPLE_JSON)})
        self.assertEqual(len(yc.parse_json_cookies(wrapped)), 1)

    def test_looks_like_netlog(self) -> None:
        self.assertTrue(yc.looks_like_netlog(json.dumps(SAMPLE_NETLOG).encode()))
        self.assertFalse(yc.looks_like_netlog(b'[{"name": "SID", "value": "x"}]'))
        self.assertFalse(yc.looks_like_netlog(SAMPLE_NETSCAPE.encode()))

    def test_parse_cookies_detects_each_format(self) -> None:
        netlog = yc.parse_cookies(json.dumps(SAMPLE_NETLOG).encode(), "chrome-net-export-log.json")
        self.assertEqual(len(netlog), 4)
        json_cookies = yc.parse_cookies(SAMPLE_JSON.encode(), "cookies.json")
        self.assertEqual(len(json_cookies), 1)
        netscape = yc.parse_cookies(SAMPLE_NETSCAPE.encode(), "cookies.txt")
        self.assertEqual(len(netscape), 1)


class StorageTests(unittest.TestCase):
    def test_save_writes_netscape_with_restrictive_mode(self) -> None:
        with TemporaryDirectory() as tmp:
            result = yc.save_cookies_file(
                json.dumps(SAMPLE_NETLOG).encode(), base_dir=Path(tmp),
                filename="chrome-net-export-log.json",
            )
            self.assertTrue(result.ok, result.error)
            self.assertEqual(result.count, 4)
            self.assertEqual(result.path, (Path(tmp) / "storage" / "youtube_cookies.txt").resolve())
            text = result.path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("# Netscape HTTP Cookie File"))
            self.assertIn("SID\tsidvalue", text)
            self.assertEqual(result.path.stat().st_mode & 0o777, 0o600)

    def test_garbage_upload_does_not_clobber_a_working_session(self) -> None:
        with TemporaryDirectory() as tmp:
            good = yc.save_cookies_file(
                json.dumps(SAMPLE_NETLOG).encode(), base_dir=Path(tmp), filename="chrome-net-export-log.json"
            )
            bad = yc.save_cookies_file(b"<html>not cookies</html>", base_dir=Path(tmp), filename="x.txt")
            self.assertFalse(bad.ok)
            self.assertIn("tidak ada cookie", bad.error or "")
            self.assertEqual(len(yc.parse_netscape(good.path.read_text(encoding="utf-8"))), 4)

    def test_new_upload_replaces_the_previous_file(self) -> None:
        with TemporaryDirectory() as tmp:
            first = yc.save_cookies_file(
                json.dumps(SAMPLE_NETLOG).encode(), base_dir=Path(tmp), filename="chrome-net-export-log.json"
            )
            second = yc.save_cookies_file(SAMPLE_JSON.encode(), base_dir=Path(tmp), filename="cookies.json")
            self.assertEqual(first.path, second.path)
            text = second.path.read_text(encoding="utf-8")
            self.assertIn("SID\tjsonsid", text)
            self.assertNotIn("sidvalue", text)  # replaced, not appended

    def test_replace_cookies_removes_the_old_path(self) -> None:
        with TemporaryDirectory() as tmp:
            old = Path(tmp) / "old_cookies.txt"
            old.write_text(SAMPLE_NETSCAPE, encoding="utf-8")
            new = Path(tmp) / "new" / "youtube_cookies.txt"
            new.parent.mkdir(parents=True)
            new.write_text(SAMPLE_NETSCAPE, encoding="utf-8")
            removed = yc.replace_cookies(str(old), new)
            self.assertEqual(removed, str(old.resolve()))
            self.assertFalse(old.exists())
            self.assertTrue(new.exists())

    def test_replace_cookies_same_path_keeps_the_file(self) -> None:
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "youtube_cookies.txt"
            target.write_text(SAMPLE_NETSCAPE, encoding="utf-8")
            self.assertIsNone(yc.replace_cookies(str(target), target))
            self.assertTrue(target.exists())

    def test_replace_cookies_missing_old_path_is_a_noop(self) -> None:
        with TemporaryDirectory() as tmp:
            new = Path(tmp) / "youtube_cookies.txt"
            new.write_text(SAMPLE_NETSCAPE, encoding="utf-8")
            self.assertIsNone(yc.replace_cookies("/nonexistent/cookies.txt", new))

    def test_read_for_use_returns_a_temp_copy(self) -> None:
        with TemporaryDirectory() as tmp:
            stored = Path(tmp) / "youtube_cookies.txt"
            stored.write_text(SAMPLE_NETSCAPE, encoding="utf-8")
            tmp_copy = yc.read_for_use(stored)
            try:
                self.assertIsNotNone(tmp_copy)
                self.assertNotEqual(tmp_copy, stored)
                self.assertEqual(tmp_copy.read_text(encoding="utf-8"), stored.read_text(encoding="utf-8"))
                self.assertEqual(tmp_copy.stat().st_mode & 0o777, 0o600)
                tmp_copy.write_text("yt-dlp modified me", encoding="utf-8")
                self.assertIn("netscape_sid", stored.read_text(encoding="utf-8"))
            finally:
                tmp_copy.unlink(missing_ok=True)

    def test_read_for_use_missing_file_returns_none(self) -> None:
        self.assertIsNone(yc.read_for_use(Path("/nonexistent/cookies.txt")))


class CookieCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(-1001162202776)
        self.account = yc.AccountInfo(logged_in=True, account_name="testuser", http_status=200)

        async def fake_probe(html: str = "", *, cookies=None):
            return self.account

        self._probe_patch = patch.object(yc, "probe_account", side_effect=fake_probe)
        self._probe_patch.start()

    async def asyncTearDown(self) -> None:
        self._probe_patch.stop()
        await self.h.stop()

    def _reply_document(self, payload: bytes, filename: str = "chrome-net-export-log.json"):
        async def get_file(file_id):
            async def _bytes():
                return bytearray(payload)

            return SimpleNamespace(download_as_bytearray=_bytes)

        self.h.bot.get_file = get_file
        return SimpleNamespace(document=SimpleNamespace(file_id="FILE1", file_name=filename))

    async def test_reply_netlog_is_saved_and_path_stored_in_db(self) -> None:
        payload = json.dumps(SAMPLE_NETLOG).encode()
        reply = self._reply_document(payload)
        update, context = self.h.invoke(
            "/cyt --cookies", ["--cookies"], reply_to_message=reply
        )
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
            await legacy.cyt(update, context)
        stored = await self.h.runtime.bot_config.get_youtube_cookies()
        self.assertIsNotNone(stored)
        self.assertTrue(Path(stored).is_absolute())
        self.assertTrue(Path(stored).is_file())
        self.assertIn("SID\tsidvalue", Path(stored).read_text(encoding="utf-8"))
        self.assertEqual(len(posted), 1)
        markdown = posted[0]["rich_message"]["markdown"]
        self.assertIn("Cookies YouTube valid & disimpan", markdown)
        self.assertIn("4", markdown)
        self.assertIn(stored, markdown)
        self.assertIn("Akun: `testuser`", markdown)

    async def test_uploading_new_cookies_replaces_old_file_and_db_path(self) -> None:
        first = self._reply_document(json.dumps(SAMPLE_NETLOG).encode())
        update, context = self.h.invoke("/cyt --cookies", ["--cookies"], reply_to_message=first)
        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=_OfflineClient(),
        ):
            await legacy.cyt(update, context)
        first_path = await self.h.runtime.bot_config.get_youtube_cookies()

        second = self._reply_document(SAMPLE_JSON.encode(), "cookies.json")
        update, context = self.h.invoke("/cyt --cookies", ["--cookies"], reply_to_message=second)
        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=_OfflineClient(),
        ):
            await legacy.cyt(update, context)
        second_path = await self.h.runtime.bot_config.get_youtube_cookies()
        self.assertEqual(first_path, second_path)
        text = Path(second_path).read_text(encoding="utf-8")
        self.assertIn("SID\tjsonsid", text)
        self.assertNotIn("sidvalue", text)

    async def test_cookies_url_is_downloaded(self) -> None:
        payload = SAMPLE_NETSCAPE.encode()

        class FakeResponse:
            status_code = 200
            content = payload

        class FakeClient:
            def __init__(self):
                self.calls: list[str] = []

            async def head(self, url, follow_redirects=True):
                return SimpleNamespace(status_code=200, headers={"content-type": "text/plain"})

            async def get(self, url, **kwargs):
                self.calls.append(url)
                return FakeResponse()

        fake_client = FakeClient()
        self.h.runtime.integrations.legacy = SimpleNamespace(client=fake_client)
        update, context = self.h.invoke(
            "/cyt --cookies http://example.com/cookies.txt",
            ["--cookies", "http://example.com/cookies.txt"],
        )
        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=_OfflineClient(),
        ):
            await legacy.cyt(update, context)
        self.assertEqual(fake_client.calls[0], "http://example.com/cookies.txt")
        stored = await self.h.runtime.bot_config.get_youtube_cookies()
        self.assertTrue(Path(stored).is_file())
        self.assertIn("netscape_sid", Path(stored).read_text(encoding="utf-8"))

    async def test_missing_cookies_source_gives_the_usage(self) -> None:
        update, context = self.h.invoke("/cyt --cookies", ["--cookies"])
        await legacy.cyt(update, context)
        self.assertTrue(update.effective_message.replies)
        self.assertIn("cookies", update.effective_message.replies[0].lower())

    async def test_cookies_and_youtube_link_in_one_command_downloads(self) -> None:
        reply = self._reply_document(json.dumps(SAMPLE_NETLOG).encode())
        update, context = self.h.invoke(
            "/cyt --cookies https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            ["--cookies", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"],
            reply_to_message=reply,
        )
        started: list[str] = []

        async def fake_download(update_, context_, url, *a, **kw):
            started.append(url)

        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=_OfflineClient(),
        ), patch.object(legacy, "_ytdlp_download", side_effect=fake_download):
            await legacy.cyt(update, context)
        self.assertEqual(started, ["https://www.youtube.com/watch?v=dQw4w9WgXcQ"])
        self.assertIsNotNone(await self.h.runtime.bot_config.get_youtube_cookies())

    async def test_download_uses_stored_cookies_via_temp_copy(self) -> None:
        with TemporaryDirectory() as tmp:
            stored = Path(tmp) / "youtube_cookies.txt"
            stored.write_text(SAMPLE_NETSCAPE, encoding="utf-8")
            await self.h.runtime.bot_config.set_youtube_cookies(str(stored))
            seen: list[str | None] = []

            def fake_probe(url, **kwargs):
                seen.append(kwargs.get("cookies"))
                from timerbot.infrastructure.integrations import youtube

                return youtube.VideoInfo()

            def fake_download(url, **kwargs):
                seen.append(kwargs.get("cookies"))
                from timerbot.infrastructure.integrations import youtube

                return youtube.Download(path=None, error="stop here")

            update, context = self.h.invoke(
                "/cyt https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                ["https://www.youtube.com/watch?v=dQw4w9WgXcQ"],
            )
            with patch(
                "timerbot.infrastructure.integrations.youtube.available", return_value=True
            ), patch(
                "timerbot.infrastructure.integrations.youtube.probe_sync", side_effect=fake_probe
            ), patch(
                "timerbot.infrastructure.integrations.youtube.download_sync", side_effect=fake_download
            ):
                await legacy.cyt(update, context)
            self.assertEqual(len(seen), 2)
            for cookie_arg in seen:
                self.assertIsNotNone(cookie_arg)
                self.assertNotEqual(cookie_arg, str(stored))  # temp copy, not the canonical file
                self.assertFalse(Path(cookie_arg).exists())  # cleaned up after use
            self.assertTrue(stored.exists())


class AccountProbeTests(unittest.TestCase):
    """parse_account_info reads the login state from the youtube.com HTML."""

    def test_logged_in_page_reports_account_name(self) -> None:
        html = '...yvConfig:{"LOGGED_IN":true,"USER_ACCOUNT_NAME":"fuyauu","ZWIEBACK":"x"}...'
        info = yc.parse_account_info(html, 200)
        self.assertTrue(info.logged_in)
        self.assertEqual(info.account_name, "fuyauu")
        self.assertTrue(info.ok)

    def test_logged_out_page_is_not_ok(self) -> None:
        info = yc.parse_account_info('<html>"LOGGED_IN":false</html>', 200)
        self.assertFalse(info.logged_in)
        self.assertFalse(info.ok)

    def test_page_without_marker_is_not_ok(self) -> None:
        info = yc.parse_account_info("<html>hello</html>", 200)
        self.assertFalse(info.ok)
        self.assertEqual(info.http_status, 200)

    def test_channel_title_fallback(self) -> None:
        info = yc.parse_account_info('"LOGGED_IN":true,"CHANNEL_TITLE":"My Channel"')
        self.assertEqual(info.account_name, "My Channel")

    def test_cookies_dict_reads_netscape(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cookies.txt"
            path.write_text(SAMPLE_NETSCAPE, encoding="utf-8")
            self.assertEqual(yc.cookies_dict(path), {"SID": "netscape_sid"})

    def test_cookies_dict_missing_file_is_empty(self) -> None:
        self.assertEqual(yc.cookies_dict(Path("/nonexistent/x.txt")), {})


class CookieValidationFlowTests(unittest.IsolatedAsyncioTestCase):
    """Invalid cookies must not replace a working session."""

    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(-1001162202776)

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    def _reply_document(self, payload: bytes):
        async def get_file(file_id):
            async def _bytes():
                return bytearray(payload)

            return SimpleNamespace(download_as_bytearray=_bytes)

        self.h.bot.get_file = get_file
        return SimpleNamespace(document=SimpleNamespace(file_id="F", file_name="cookies.txt"))

    async def test_invalid_cookies_are_discarded_and_old_session_kept(self) -> None:
        from unittest.mock import AsyncMock

        good = yc.save_cookies_file(
            json.dumps(SAMPLE_NETLOG).encode(), base_dir=self.h.settings.base_dir,
            filename="chrome-net-export-log.json",
        )
        await self.h.runtime.bot_config.set_youtube_cookies(str(good.path))
        old_text = good.path.read_text(encoding="utf-8")
        update, context = self.h.invoke(
            "/cyt --cookies", ["--cookies"],
            reply_to_message=self._reply_document(SAMPLE_JSON.encode()),
        )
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
        ), patch.object(
            yc, "probe_account",
            new=AsyncMock(return_value=yc.AccountInfo(logged_in=False, http_status=200)),
        ):
            await legacy.cyt(update, context)
        # the bad upload was thrown away; the previous session file is intact
        self.assertEqual(good.path.read_text(encoding="utf-8"), old_text)
        self.assertEqual(
            await self.h.runtime.bot_config.get_youtube_cookies(), str(good.path)
        )
        markdown = posted[-1]["rich_message"]["markdown"]
        self.assertIn("Cookies invalid", markdown)
        self.assertIn("tidak login", markdown)

    async def test_valid_cookies_report_account_name(self) -> None:
        from unittest.mock import AsyncMock

        update, context = self.h.invoke(
            "/cyt --cookies", ["--cookies"],
            reply_to_message=self._reply_document(json.dumps(SAMPLE_NETLOG).encode()),
        )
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
        ), patch.object(
            yc, "probe_account",
            new=AsyncMock(return_value=yc.AccountInfo(
                logged_in=True, account_name="fuyauu", http_status=200
            )),
        ):
            await legacy.cyt(update, context)
        markdown = posted[-1]["rich_message"]["markdown"]
        self.assertIn("Cookies YouTube valid", markdown)
        self.assertIn("Akun: `fuyauu`", markdown)

    async def test_progress_status_is_edited_while_processing(self) -> None:
        from unittest.mock import AsyncMock

        update, context = self.h.invoke(
            "/cyt --cookies", ["--cookies"],
            reply_to_message=self._reply_document(json.dumps(SAMPLE_NETLOG).encode()),
        )
        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=_OfflineClient(),
        ), patch.object(
            yc, "probe_account",
            new=AsyncMock(return_value=yc.AccountInfo(logged_in=True, account_name="u")),
        ):
            await legacy.cyt(update, context)
        message = update.effective_message
        self.assertTrue(any("Memproses cookies" in r for r in message.replies))
        status = message.replies_to[0]
        self.assertTrue(any("Memvalidasi cookies" in e for e in status.edits))


class CookiesUrlProbeTests(unittest.IsolatedAsyncioTestCase):
    """The cookies URL must be a direct file: HEAD rejects HTML/interstitial pages."""

    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(-1001162202776)
        self._probe_patch = patch.object(
            yc, "probe_account",
            new=AsyncMock(return_value=yc.AccountInfo(logged_in=True, account_name="probeuser")),
        )
        self._probe_patch.start()

    async def asyncTearDown(self) -> None:
        self._probe_patch.stop()
        await self.h.stop()

    def _client(self, status=200, headers=None, body=b"# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tval\n"):
        class Response:
            def __init__(self):
                self.status_code = status
                self.headers = headers or {}
                self.content = body

        class Client:
            def __init__(self):
                self.head_calls: list[str] = []
                self.get_calls: list[str] = []

            async def head(self, url, follow_redirects=True):
                self.head_calls.append(url)
                response = Response()
                response.status_code = status
                response.headers = headers or {}
                return response

            async def get(self, url, **kwargs):
                self.get_calls.append(url)
                return Response()

        return Client()

    async def test_head_is_called_before_get(self) -> None:
        client = self._client(headers={"content-type": "text/plain"})
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        update, context = self.h.invoke(
            "/cyt --cookies http://example.com/cookies.txt",
            ["--cookies", "http://example.com/cookies.txt"],
        )
        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=_OfflineClient(),
        ):
            await legacy.cyt(update, context)
        self.assertEqual(client.head_calls, ["http://example.com/cookies.txt"])
        self.assertEqual(client.get_calls, ["http://example.com/cookies.txt"])

    async def test_html_page_url_is_rejected_before_download(self) -> None:
        client = self._client(headers={"content-type": "text/html; charset=utf-8"}, body=b"<html>login</html>")
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        update, context = self.h.invoke(
            "/cyt --cookies http://example.com/stream/1",
            ["--cookies", "http://example.com/stream/1"],
        )
        await legacy.cyt(update, context)
        self.assertEqual(client.get_calls, [])  # never fetched the page
        self.assertIn("halaman", "\n".join(update.effective_message.replies_to[0].edits))
        self.assertIsNone(await self.h.runtime.bot_config.get_youtube_cookies())

    async def test_404_url_is_rejected(self) -> None:
        client = self._client(status=404, headers={})
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        update, context = self.h.invoke(
            "/cyt --cookies http://example.com/missing.txt",
            ["--cookies", "http://example.com/missing.txt"],
        )
        await legacy.cyt(update, context)
        self.assertEqual(client.get_calls, [])
        self.assertIn("HTTP 404", "\n".join(update.effective_message.replies_to[0].edits))

    async def test_attachment_disposition_allows_html_type(self) -> None:
        client = self._client(
            headers={"content-type": "text/html", "content-disposition": "attachment; filename=cookies.txt"}
        )
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        update, context = self.h.invoke(
            "/cyt --cookies http://example.com/download",
            ["--cookies", "http://example.com/download"],
        )
        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=_OfflineClient(),
        ):
            await legacy.cyt(update, context)
        self.assertEqual(client.get_calls, ["http://example.com/download"])
        self.assertIsNotNone(await self.h.runtime.bot_config.get_youtube_cookies())

    async def test_oversized_file_is_rejected(self) -> None:
        client = self._client(headers={"content-type": "application/json", "content-length": str(100 * 1024 * 1024)})
        self.h.runtime.integrations.legacy = SimpleNamespace(client=client)
        update, context = self.h.invoke(
            "/cyt --cookies http://example.com/big.json",
            ["--cookies", "http://example.com/big.json"],
        )
        await legacy.cyt(update, context)
        self.assertEqual(client.get_calls, [])
        self.assertIn("terlalu besar", "\n".join(update.effective_message.replies_to[0].edits))


class _OfflineClient:
    """AsyncClient stand-in: rich messages land in the anchor replies instead."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, json=None):
        class R:
            @staticmethod
            def json():
                return {"ok": False, "description": "offline test"}

        return R()


if __name__ == "__main__":
    unittest.main()
