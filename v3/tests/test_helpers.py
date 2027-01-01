"""Tests for pure helpers: kamus, social parsing/url building, birthday windows."""
from __future__ import annotations

import datetime
import unittest

from timerbot.application.english_day import english_day_window
from timerbot.domain.kamus import _MESSAGES, kamus
from timerbot.domain.text import clean_text_for_detection
from timerbot.infrastructure.integrations.social import (
    build_caption,
    detect_social_endpoint,
    extract_first_url,
    parse_media_items,
    strip_query,
)


class KamusTests(unittest.TestCase):
    def test_every_key_has_both_languages(self) -> None:
        for key, translations in _MESSAGES.items():
            self.assertIn("id", translations, key)
            self.assertIn("en", translations, key)

    def test_kamus_returns_a_translation(self) -> None:
        self.assertIn(kamus("cmd_start"), _MESSAGES["cmd_start"]["id"] + _MESSAGES["cmd_start"]["en"])


class SocialTests(unittest.TestCase):
    def test_detect_endpoint(self) -> None:
        self.assertEqual(detect_social_endpoint("x.com"), "api/twit")
        self.assertEqual(detect_social_endpoint("www.instagram.com"), "api/ig")
        self.assertEqual(detect_social_endpoint("vt.tiktok.com"), "api/tiktok")
        self.assertIsNone(detect_social_endpoint("example.com"))
        self.assertIsNone(detect_social_endpoint(None))

    def test_extract_first_url(self) -> None:
        self.assertEqual(
            extract_first_url("cek ini https://a.example/x yuk"), "https://a.example/x"
        )
        self.assertEqual(extract_first_url("tanpa link"), None)
        self.assertEqual(
            extract_first_url("klik", ["https://b.example/y"]), "https://b.example/y"
        )

    def test_strip_query(self) -> None:
        self.assertEqual(strip_query("https://a.example/p?q=1"), "https://a.example/p")

    def test_build_caption_truncates(self) -> None:
        caption = build_caption("https://a.example/p", "x" * 2000)
        self.assertIsNotNone(caption)
        self.assertLessEqual(len(caption), 1024)
        self.assertTrue(caption.endswith("..."))
        # the link is always part of the caption, even when the post has no text
        self.assertEqual(build_caption("https://a.example/p", None), "https://a.example/p")
        self.assertEqual(build_caption("https://a.example/p", ""), "https://a.example/p")
        with_author = build_caption("https://a.example/p", "hi", username="user", fullname="Full Name")
        self.assertIn("@user (Full Name)", with_author)
        self.assertIn("https://a.example/p", with_author)
        same_name = build_caption("https://a.example/p", None, username="user", fullname="User")
        self.assertNotIn("(User)", same_name)
        long_caption = build_caption("https://a.example/p", "a_" * 800, username="user", fullname="Full Name")
        self.assertLessEqual(len(long_caption), 1024)
        self.assertTrue(long_caption.endswith("..."))

    def test_parse_media_items(self) -> None:
        payload = {
            "success": True,
            "media": [
                {"type": "photo", "url": "https://img/1.jpg"},
                {"type": "video", "url": "https://img/2.mp4", "thumbnail": "https://img/2.jpg"},
            ],
            "caption": "hola",
        }
        items = parse_media_items("api/ig", payload, "cap")
        self.assertEqual([item["kind"] for item in items], ["photo", "video"])
        self.assertIsNone(items[0]["caption"])
        self.assertEqual(items[1]["caption"], "cap")
        self.assertEqual(items[1]["thumb"], "https://img/2.jpg")

    def test_parse_media_items_failure(self) -> None:
        self.assertEqual(parse_media_items("api/ig", {"success": False}, None), [])


class LangdetectHelperTests(unittest.TestCase):
    def test_clean_text(self) -> None:
        self.assertEqual(
            clean_text_for_detection("@ani https://x.example \"quote\" HALO dunia"),
            "    dunia",
        )

    def test_english_day_window_uses_wib(self) -> None:
        # 2026-12-31 20:00 UTC == 2027-01-01 03:00 WIB (Friday)
        tanggal, hari = english_day_window(datetime.datetime(2026, 12, 31, 20, 0))
        self.assertEqual(tanggal, "2027-01-01")
        self.assertEqual(hari, "Fri")


if __name__ == "__main__":
    unittest.main()
