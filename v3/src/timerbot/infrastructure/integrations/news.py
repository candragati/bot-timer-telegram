"""Async RSS fetcher for ``/berita`` (Google News), replacing sync feedparser."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import feedparser
import httpx

logger = logging.getLogger(__name__)

NEWS_URL = "https://news.google.com/rss"
REQUEST_TIMEOUT = 20.0


class NewsClient:
    """Downloads an RSS feed with a reused HTTP client and parses it off-loop."""

    def __init__(self, timeout: float = REQUEST_TIMEOUT, client: httpx.AsyncClient | None = None) -> None:
        self._timeout = timeout
        self._shared = client
        self._client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._shared is not None and not self._shared.is_closed:
            return self._shared
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self._timeout, follow_redirects=True)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def fetch_entries(self, url: str) -> list[dict[str, str]]:
        """Return ``[{title, link}, ...]`` for the feed at ``url``."""
        response = await self._http().get(url)
        response.raise_for_status()
        feed = await asyncio.to_thread(feedparser.parse, response.content)
        entries: list[dict[str, str]] = []
        for entry in list(feed.entries):
            data: dict[str, Any] = dict(entry)
            entries.append(
                {"title": str(data.get("title", "")), "link": str(data.get("link", ""))}
            )
        return entries
