"""Tests for the reputation certificate (``/sertifikat``) and cross-group totals."""
from __future__ import annotations

import unittest
from unittest.mock import patch
from unittest.mock import AsyncMock

from timerbot.application.reputation import ReputationService
from timerbot.infrastructure.certificate import render_certificate
from timerbot.infrastructure.telegram.handlers import reputasi
from tests.support import BotHarness, FakeChat, FakeMessage, FakeUser


class CertificateRenderTests(unittest.TestCase):
    def test_render_certificate_png(self) -> None:
        png = render_certificate("Budi Santoso", 12, 2, "Ahli", 3, "02 January 2027")
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertGreater(len(png), 3000)

    def test_tiers(self) -> None:
        self.assertEqual(ReputationService.tier(0, 0), "Anggota Biasa")
        self.assertEqual(ReputationService.tier(1, 0), "Anggota Baik")
        self.assertEqual(ReputationService.tier(12, 2), "Ahli")
        self.assertEqual(ReputationService.tier(60, 0), "Legenda")
        self.assertEqual(ReputationService.tier(0, 5), "Perusak")


class SertifikatHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_sertifikat_cross_group_totals(self) -> None:
        for chat_id, good, bad in ((-100, 1, 0), (-200, 1, 0), (-200, 0, 1)):
            await self.h.db.execute(
                "INSERT INTO reputasi (tanggal, chat_id, chat_type, user_id, user_name, "
                "reputasi_good, reputasi_bad, alasan, user_id_from, user_name_from) "
                "VALUES ('2027-01-02', ?, 'supergroup', 777, 'budi', ?, ?, 'alasan', 1, 'a')",
                (chat_id, good, bad),
            )
        target = FakeUser(777, "budi")
        reply = FakeMessage("pesan", FakeChat(-100), target)
        message = FakeMessage("", FakeChat(-100), FakeUser(42, "pemberi"), reply_to_message=reply)
        message.reply_photo = AsyncMock()
        self.h.chat = message.chat
        self.h.user = message.from_user
        update, context = self.h.invoke("/sertifikat", message=message)
        await reputasi.sertifikat(update, context)
        message.reply_photo.assert_awaited_once()
        kwargs = message.reply_photo.await_args.kwargs
        self.assertIn("Anggota Baik", kwargs["caption"])
        self.assertIn("⭐ 2", kwargs["caption"])
        self.assertIn("💩 1", kwargs["caption"])
        self.assertIn("lintas 2 grup", kwargs["caption"])
        self.assertTrue(kwargs["photo"].getvalue().startswith(b"\x89PNG"))

    async def test_sertifikat_passes_current_group_title_as_community(self) -> None:
        from unittest.mock import patch

        chat = FakeChat(-100)
        chat.title = "Squad Mabar"
        me = FakeUser(42, "budi")
        message = FakeMessage("", chat, me)
        message.reply_photo = AsyncMock()
        self.h.chat = chat
        self.h.user = me
        update, context = self.h.invoke("/sertifikat", message=message)
        captured: dict = {}

        def fake_render(*args, **kwargs):
            captured.update(kwargs)
            return b"\x89PNG\r\n\x1a\n" + b"0" * 100

        with patch.object(reputasi, "render_certificate", side_effect=fake_render):
            await reputasi.sertifikat(update, context)
        self.assertEqual(captured.get("community"), "Squad Mabar")
        message.reply_photo.assert_awaited_once()

    async def test_sertifikat_self_without_reply(self) -> None:
        me = FakeUser(42, "budi")
        message = FakeMessage("", FakeChat(-100), me)
        message.reply_photo = AsyncMock()
        self.h.chat = message.chat
        self.h.user = me
        update, context = self.h.invoke("/sertifikat", message=message)
        await reputasi.sertifikat(update, context)
        message.reply_photo.assert_awaited_once()
        caption = message.reply_photo.await_args.kwargs["caption"]
        self.assertIn("Anggota Biasa", caption)
        self.assertIn("lintas 0 grup", caption)


class SertifikatUsernameTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_sertifikat_username_arg_via_get_chat_member(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        chat = FakeChat(-100)
        self.h.chat = chat
        self.h.user = FakeUser(42, "pemberi")
        self.h.bot.get_chat_member = AsyncMock(
            return_value=SimpleNamespace(user=FakeUser(777, "riko"))
        )
        message = FakeMessage("", chat, self.h.user)
        message.reply_photo = AsyncMock()
        update, context = self.h.invoke("/sertifikat @rikoarianto", ["@rikoarianto"], message=message)
        await reputasi.sertifikat(update, context)
        message.reply_photo.assert_awaited_once()
        self.h.bot.get_chat_member.assert_awaited_once_with(-100, "rikoarianto")
        self.assertIn("riko", message.reply_photo.await_args.kwargs["caption"])

    async def test_sertifikat_username_falls_back_to_db(self) -> None:
        from unittest.mock import AsyncMock

        await self.h.db.execute(
            "INSERT INTO reputasi (tanggal, chat_id, chat_type, user_id, user_name, "
            "reputasi_good, reputasi_bad, alasan, user_id_from, user_name_from) "
            "VALUES ('2027-01-02', -100, 'supergroup', 777, 'rikoarianto', 3, 0, 'ok', 1, 'a')"
        )
        chat = FakeChat(-100)
        self.h.chat = chat
        self.h.user = FakeUser(42, "pemberi")

        async def failing(chat_id, username):
            raise Exception("user not found")

        self.h.bot.get_chat_member = failing
        message = FakeMessage("", chat, self.h.user)
        message.reply_photo = AsyncMock()
        update, context = self.h.invoke("/sertifikat @rikoarianto", ["@rikoarianto"], message=message)
        await reputasi.sertifikat(update, context)
        message.reply_photo.assert_awaited_once()
        caption = message.reply_photo.await_args.kwargs["caption"]
        self.assertIn("Terpelajar", caption)
        self.assertIn("⭐ 3", caption)

class SertifikatNicknameTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_sertifikat_uses_profile_photo(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import io as _io

        from PIL import Image

        buf = _io.BytesIO()
        Image.new("RGB", (64, 64), (10, 80, 160)).save(buf, format="PNG")
        photo_bytes = bytearray(buf.getvalue())

        chat = FakeChat(-100)
        self.h.chat = chat
        self.h.user = FakeUser(42, "pemberi")
        message = FakeMessage("", chat, self.h.user)
        message.reply_photo = AsyncMock()
        sizes = [SimpleNamespace(file_id="small"), SimpleNamespace(file_id="big")]
        self.h.bot.get_user_profile_photos = AsyncMock(
            return_value=SimpleNamespace(total_count=1, photos=[sizes])
        )
        self.h.bot.get_file = AsyncMock(
            return_value=SimpleNamespace(download_as_bytearray=AsyncMock(return_value=photo_bytes))
        )
        update, context = self.h.invoke("/sertifikat", [], message=message)
        await reputasi.sertifikat(update, context)
        self.h.bot.get_user_profile_photos.assert_awaited_once_with(42, limit=1)
        message.reply_photo.assert_awaited_once()
        photo = message.reply_photo.await_args.kwargs["photo"]
        data = photo.read() if hasattr(photo, "read") else photo.getvalue()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")

    async def test_sertifikat_username_shows_nickname(self) -> None:
        from unittest.mock import AsyncMock

        await self.h.db.execute(
            "INSERT INTO reputasi (tanggal, chat_id, chat_type, user_id, user_name, "
            "reputasi_good, reputasi_bad, alasan, user_id_from, user_name_from, username) "
            "VALUES ('2027-01-02', -100, 'supergroup', 777, 'Riko Arianto', 3, 0, 'ok', 1, 'a', 'rikoarianto')"
        )
        chat = FakeChat(-100)
        self.h.chat = chat
        self.h.user = FakeUser(42, "pemberi")

        async def failing(chat_id, username):
            raise Exception("not admin")

        self.h.bot.get_chat_member = failing
        message = FakeMessage("", chat, self.h.user)
        message.reply_photo = AsyncMock()
        update, context = self.h.invoke("/sertifikat @rikoarianto", ["@rikoarianto"], message=message)
        await reputasi.sertifikat(update, context)
        caption = message.reply_photo.await_args.kwargs["caption"]
        self.assertIn("Riko Arianto", caption)
        self.assertNotIn("@rikoarianto", caption.split("—")[1].split("\n")[0])

    def test_with_media_refs_prefixes_tg_links(self) -> None:
        from timerbot.infrastructure.telegram.rich import _with_media_refs

        media = [
            {"id": "m0", "media": {"type": "video", "media": "attach://m0"}},
            {"id": "m1", "media": {"type": "photo", "media": "https://x/y.jpg"}},
        ]
        text = _with_media_refs("**cap**\n\n> body", media)
        self.assertTrue(text.startswith("<tg-slideshow>"))
        self.assertIn("![media](tg://video?id=m0)", text)
        self.assertIn("![media](tg://photo?id=m1)", text)
        self.assertIn("</tg-slideshow>", text)
        self.assertIn("**cap**", text)
        single = _with_media_refs("cap", media[:1])
        self.assertTrue(single.startswith("![media](tg://video?id=m0)\n"))

class CertificateRendererTests(unittest.TestCase):
    def test_render_certificate_avatar_and_poop_row_pillow_fallback(self) -> None:
        from pathlib import Path
        from unittest.mock import patch

        from timerbot.infrastructure import certificate

        avatar = Path("/tmp/avatar.png").read_bytes() if Path("/tmp/avatar.png").exists() else b""
        if not avatar:
            from PIL import Image
            import io as _io

            buf = _io.BytesIO()
            Image.new("RGB", (64, 64), (30, 120, 200)).save(buf, format="PNG")
            avatar = buf.getvalue()
        with patch.object(certificate, "_node_env", return_value=None):
            png = certificate.render_certificate(
                "Riko ꦲꦏ꧀ 😀", 7, 46, "TERPELAJAR", 2, "02 January 2027",
                avatar=avatar, base_dir=None,
            )
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertGreater(len(png), 5000)

    def test_ensure_node_deps_ready_and_missing_npm(self) -> None:
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from timerbot.infrastructure import certificate

        with tempfile.TemporaryDirectory() as tmp:
            v3 = Path(tmp)
            with patch.object(certificate, "_scripts_dir", return_value=v3):
                self.assertFalse(certificate.node_deps_ready())
                with patch.object(certificate.shutil, "which", return_value=None):
                    self.assertFalse(certificate.ensure_node_deps())
                canvas_dir = v3 / "node_modules" / "@napi-rs" / "canvas"
                canvas_dir.mkdir(parents=True)
                self.assertTrue(certificate.node_deps_ready())
                self.assertTrue(certificate.ensure_node_deps())

    def test_render_certificate_with_reviews(self) -> None:
        from unittest.mock import patch

        from timerbot.infrastructure import certificate

        reviews = [
            {"alasan": "membantu jawab soal", "from": "budi", "kind": "good", "tanggal": "2026-12-31"},
            {"alasan": "bad word", "from": "andi", "kind": "bad", "tanggal": "2026-12-30"},
        ]
        with patch.object(certificate, "_node_env", return_value=None):
            png = certificate.render_certificate(
                "Riko", 7, 0, "TERPELAJAR", 2, "02 January 2027",
                avatar=None, base_dir=None, reviews=reviews,
            )
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        from PIL import Image
        import io as _io

        image = Image.open(_io.BytesIO(png))
        self.assertEqual(image.size, (1280, 920))

    def test_normalize_reviews_dedupes_identical(self) -> None:
        from timerbot.infrastructure.certificate import _normalize_reviews

        reviews = _normalize_reviews([
            {"alasan": "Selalu fast respon", "from": "Rian", "kind": "good", "tanggal": "2026-12-31"},
            {"alasan": "  selalu   FAST respon ", "from": "rian", "kind": "good", "tanggal": "2026-12-30"},
            {"alasan": "Selalu fast respon", "from": "Maya", "kind": "good", "tanggal": "2026-12-29"},
            {"alasan": "Selalu fast respon", "from": "Rian", "kind": "bad", "tanggal": "2026-12-28"},
        ])
        self.assertEqual(len(reviews), 3)
        self.assertEqual([r["from"] for r in reviews], ["Rian", "Maya", "Rian"])
        self.assertEqual([r["kind"] for r in reviews], ["good", "good", "bad"])

    def test_normalize_reviews_strips_invisible_fillers(self) -> None:
        from timerbot.infrastructure.certificate import _normalize_reviews

        reviews = _normalize_reviews([
            {
                "alasan": "bad\u200b boy\u3164",
                "from": "\u3164(\";(\"\u200c GNU/std::sakty",
                "kind": "bad",
                "tanggal": "2027-01-02",
            },
        ])
        self.assertEqual(reviews[0]["from"], "(\";(\" GNU/std::sakty")
        self.assertEqual(reviews[0]["alasan"], "bad boy")

    def test_long_review_giver_wraps_inside_column(self) -> None:
        import io as _io
        from unittest.mock import patch

        from PIL import Image

        from timerbot.infrastructure import certificate

        reviews = [{
            "alasan": "thanks pak",
            "from": "kucingkuadalimaruparupabulungandragati",
            "kind": "good",
            "tanggal": "2021-03-28",
        }]
        with patch.object(certificate, "_node_env", return_value=None):
            png = certificate.render_certificate(
                "BMG", 3, 0, "TERPELAJAR", 2, "2 Januari 2027", None, None, reviews
            )
        image = Image.open(_io.BytesIO(png)).convert("RGB")
        px = image.load()
        for gx in (300, 520, 740, 960):
            for y in range(715, 800):
                for x in range(gx + 1, gx + 19):
                    r, g, b = px[x, y]
                    self.assertFalse(
                        r < 120 and g < 120 and b < 120,
                        f"review text leaked into gutter at {x},{y}",
                    )

    def test_normalize_reviews_formats_date(self) -> None:
        from timerbot.infrastructure.certificate import _normalize_reviews

        reviews = _normalize_reviews([
            {"alasan": " ok ", "from": "budi", "kind": "good", "tanggal": "2026-12-31"},
            {"alasan": "x", "from": "a", "kind": "bad", "date": "kemarin"},
        ])
        self.assertEqual(reviews[0]["date"], "31/12/2026")
        self.assertEqual(reviews[0]["alasan"], "ok")
        self.assertEqual(reviews[1]["date"], "kemarin")
        self.assertEqual(reviews[1]["kind"], "bad")

    def test_community_label_uses_group_title(self) -> None:
        from timerbot.infrastructure.certificate import _community_label

        self.assertEqual(_community_label(None), "KOMUNITAS SRABATSROBOT")
        self.assertEqual(_community_label("   "), "KOMUNITAS SRABATSROBOT")
        self.assertEqual(_community_label("  Grup   Test "), "KOMUNITAS GRUP TEST")
        self.assertEqual(_community_label("Komunitas Warga Santai"), "KOMUNITAS WARGA SANTAI")

    def test_clean_name_strips_invisible_fillers(self) -> None:
        from timerbot.infrastructure.certificate import clean_name

        self.assertEqual(clean_name("\u3164(\";\" GNU"), "(\";\" GNU")
        self.assertEqual(clean_name("\u200bRiko\ufeff"), "Riko")

    def test_node_renderer_used_when_available(self) -> None:
        import os
        import shutil
        from pathlib import Path

        from timerbot.infrastructure import certificate

        if not shutil.which("node") or not os.environ.get("NODE_PATH"):
            self.skipTest("node + NODE_PATH not available in this environment")
        base = Path(os.environ["NODE_PATH"]).parent
        fonts = sorted(str(p) for p in (base / "storage" / "fonts").glob("*.ttf"))
        if not fonts:
            self.skipTest("fonts not prepared")
        with patch.object(certificate, "ensure_fonts", return_value=fonts):
            png = certificate.render_certificate(
                "Riko ꦲꦏ꧀ꦱꦿ 😀🎉", 7, 46, "TERPELAJAR", 2, "02 January 2027",
                avatar=None, base_dir=base,
            )
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertGreater(len(png), 5000)

    def test_node_render_retries_with_request_file(self) -> None:
        import json as _json
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch

        from timerbot.infrastructure import certificate

        calls: list[tuple] = []

        def fake_run(cmd, **kwargs):
            calls.append((cmd, kwargs))
            if len(calls) == 1:
                return SimpleNamespace(returncode=-6, stderr="uv__io_poll EEXIST", stdout="")
            request = _json.loads(Path(cmd[2]).read_text())
            Path(request["out"]).write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 100)
            return SimpleNamespace(returncode=0, stderr="", stdout="")

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(certificate, "_find_node", return_value="/usr/bin/node"), patch.object(
                certificate, "ensure_fonts", return_value=[]
            ), patch.object(certificate.subprocess, "run", side_effect=fake_run):
                data = certificate._render_node(
                    {"name": "x", "good": 1, "bad": 0, "tier": "t", "groups": 1,
                     "date": "d", "reviews": []},
                    None,
                    tmp,
                )
        self.assertTrue(data and data.startswith(b"\x89PNG"))
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[1][1].get("start_new_session"))
        self.assertEqual(calls[1][0][2].endswith("request.json"), True)

if __name__ == "__main__":
    unittest.main()
