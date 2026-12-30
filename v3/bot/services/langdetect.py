"""Async language detection using Google's public translate endpoint.

The legacy bot used the synchronous ``googletrans`` library. This module
replaces it with one ``httpx`` request and keeps the text-cleanup rules from
the original ``modul/langdetect.py`` as a pure, testable function.
"""
from __future__ import annotations

import re

import httpx

DETECT_URL = "https://translate.googleapis.com/translate_a/single"
REQUEST_TIMEOUT = 10.0

_MENTION_OR_URL_RE = re.compile(r"(?:\@|https?\://)\S+")
_QUOTED_RE = re.compile(r'".*?"')
_SLASH_TAIL_RE = re.compile(r"/.*")
_UPPER_WORD_RE = re.compile(r"\b[A-Z\.]{2,}s?\b")


def clean_text_for_detection(text: str) -> str:
    """Remove mentions, links, quotes, slash commands and SHOUTING acronyms."""
    cleaned = _MENTION_OR_URL_RE.sub("", text)
    cleaned = _QUOTED_RE.sub("", cleaned)
    cleaned = _SLASH_TAIL_RE.sub("", cleaned)
    cleaned = _UPPER_WORD_RE.sub("", cleaned)
    return cleaned


class LanguageDetector:
    """Detects the language code of a message."""

    def __init__(self, timeout: float = REQUEST_TIMEOUT) -> None:
        self._timeout = timeout

    async def detect(self, text: str) -> str | None:
        """Return an ISO-639-1 code (e.g. ``"en"``) or ``None`` on failure."""
        if not text.strip():
            return None
        params = {"client": "gtx", "sl": "auto", "tl": "en", "dt": "t", "q": text}
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.get(DETECT_URL, params=params)
            response.raise_for_status()
            payload = response.json()
        if isinstance(payload, list) and len(payload) > 2 and isinstance(payload[2], str):
            return payload[2] or None
        return None
