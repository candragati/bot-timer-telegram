"""Async language detection using Google's public translate endpoint.

The legacy bot used the synchronous ``googletrans`` library. This module
replaces it with one ``httpx`` request and keeps the text-cleanup rules from
the original ``modul/langdetect.py`` as a pure, testable function.
"""
from __future__ import annotations

import httpx

DETECT_URL = "https://translate.googleapis.com/translate_a/single"
REQUEST_TIMEOUT = 10.0

from timerbot.domain.text import clean_text_for_detection  # re-exported

__all__ = ["LanguageDetector", "clean_text_for_detection"]


class LanguageDetector:
    """Detects the language code of a message over one reused HTTP client."""

    def __init__(self, timeout: float = REQUEST_TIMEOUT, client: httpx.AsyncClient | None = None) -> None:
        self._timeout = timeout
        self._shared = client
        self._client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._shared is not None and not self._shared.is_closed:
            return self._shared
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def detect(self, text: str) -> str | None:
        """Return an ISO-639-1 code (e.g. ``"en"``) or ``None`` on failure."""
        if not text.strip():
            return None
        params = {"client": "gtx", "sl": "auto", "tl": "en", "dt": "t", "q": text}
        response = await self._http().get(DETECT_URL, params=params)
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, list) and len(payload) > 2 and isinstance(payload[2], str):
            return payload[2] or None
        return None
