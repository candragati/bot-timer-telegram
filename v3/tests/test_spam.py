"""Tests for the spam heuristics (ported behaviour)."""
from __future__ import annotations

import unittest

from timerbot.domain.spam import is_spam_text, remove_urls_no_regex


class RemoveUrlsTests(unittest.TestCase):
    def test_removes_http_links(self) -> None:
        self.assertEqual(remove_urls_no_regex("cek https://example.com/x yuk"), "cek  yuk")

    def test_removes_www_links(self) -> None:
        self.assertEqual(remove_urls_no_regex("lihat www.example.com ya"), "lihat  ya")

    def test_removes_bare_domains(self) -> None:
        self.assertEqual(remove_urls_no_regex("buka contoh.co.id sekarang"), "buka  sekarang")

    def test_keeps_sentences_with_dots(self) -> None:
        # "halo." has a trailing dot whose suffix is empty, so it is kept.
        self.assertEqual(remove_urls_no_regex("halo. apa kabar"), "halo. apa kabar")


class IsSpamTextTests(unittest.TestCase):
    def test_latin_text_is_not_spam(self) -> None:
        self.assertFalse(is_spam_text("halo semua apa kabar"))

    def test_non_latin_dominates(self) -> None:
        self.assertTrue(is_spam_text("Привет мир как дела"))

    def test_emoji_is_ignored(self) -> None:
        self.assertFalse(is_spam_text("halo semua \U0001F600\U0001F44D"))

    def test_urls_are_ignored(self) -> None:
        self.assertFalse(is_spam_text("https://example.com/привет"))


if __name__ == "__main__":
    unittest.main()
