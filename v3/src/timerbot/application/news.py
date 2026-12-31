"""News headline use case (``/berita``): pure URL/format helpers + service."""
from __future__ import annotations

import html
import logging

from timerbot.domain.ports import NewsFetcherPort

logger = logging.getLogger(__name__)

NEWS_URL = "https://news.google.com/rss"


def build_feed_url(args: list[str]) -> str | None:
    """Build the Google News RSS URL for the legacy argument forms.

    Returns ``None`` when the language argument is invalid.
    """
    if not args:
        return NEWS_URL
    if len(args) == 1:
        language = args[0].lower()
        if language == "id":
            return NEWS_URL + "?hl=id&gl=ID&ceid=ID:id"
        if language == "en":
            return NEWS_URL + "?hl=en-ID&gl=ID&ceid=ID:en"
        return None
    language = args[0].lower()
    if language == "id":
        suffix = "&hl=id&gl=ID&ceid=ID:id"
    elif language == "en":
        suffix = "&hl=en-ID&gl=ID&ceid=ID:en"
    else:
        return None
    search = "/search?q=" + "+".join(args[1:])
    return f"{NEWS_URL}{search}{suffix}"


def format_headlines(entries: list[dict[str, str]], limit: int = 10) -> str:
    """Render RSS entries as Telegram HTML links."""
    lines: list[str] = []
    for index, entry in enumerate(entries[:limit]):
        title = html.escape(str(entry.get("title", "")))
        link = html.escape(str(entry.get("link", "")), quote=True)
        lines.append(f'{index + 1}. <a href="{link}">{title}</a>\n')
    return "".join(lines)


class NewsService:
    """Fetches and formats Google News headlines."""

    def __init__(self, fetcher: NewsFetcherPort) -> None:
        self._fetcher = fetcher

    async def headlines(self, args: list[str]) -> tuple[str, str]:
        """Return ``(status, html_text)`` with status ``ok``/``empty``/``bad_language``."""
        url = build_feed_url(args)
        if url is None:
            return "bad_language", ""
        entries = await self._fetcher.fetch_entries(url)
        text = format_headlines(entries)
        if not text:
            return "empty", ""
        return "ok", text
