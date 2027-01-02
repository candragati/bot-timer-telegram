"""Helpers for the legacy social-media / YouTube auto-download commands.

The original bot had these handlers registered but commented out; they are
kept available behind ``ENABLE_LEGACY_COMMANDS``. Parsing is split into pure
functions so it can be unit-tested without network access.
"""
from __future__ import annotations

import html
from typing import Any
from urllib.parse import urlparse

MAX_CAPTION = 1024

TIKTOK_HOSTS = frozenset({"www.tiktok.com", "tiktok.com", "vt.tiktok.com", "vm.tiktok.com"})


def detect_social_endpoint(hostname: str | None) -> str | None:
    """Map a hostname to an API path prefix (``api/...``) or ``None``."""
    if not hostname:
        return None
    host = hostname.lower()
    if "twitter.com" in host or "x.com" in host:
        return "api/twit"
    if "facebook" in host or "fb" in host:
        return "api/fb"
    if "threads" in host:
        return "api/thread"
    if "instagram" in host:
        return "api/ig"
    if "capcut" in host:
        return "api/capcut"
    if "reddit" in host or "redd" in host:
        return "api/reddit"
    if host in TIKTOK_HOSTS:
        return "api/tiktok"
    return None


def extract_first_url(text: str, link_urls: list[str] | None = None) -> str | None:
    """Find the first URL in message text plus text-link entity URLs."""
    import re

    candidates = [text or ""] + list(link_urls or [])
    match = re.search(r"(https?://[^\s]+)", " ".join(candidates))
    return match.group(1) if match else None


def strip_query(url: str) -> str:
    """``scheme://host/path`` without query string, as used in captions."""
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def _escape_legacy_markdown(text: str) -> str:
    for char in ("_", "*", "`", "["):
        text = text.replace(char, f"\\{char}")
    return text


def build_caption(
    link: str,
    text: str | None,
    username: str | None = None,
    fullname: str | None = None,
) -> str:
    """Compose the Telegram caption (max 1024 chars incl. Markdown escaping).

    The link is always present (even for posts without a caption, e.g. IG stories or
    photo albums), followed by ``@username (Full Name)`` when the API returned one.
    The body is escaped first, then trimmed to fit 1024 chars with a trailing ``...``.
    """
    header = link
    if username:
        author = f"@{username}"
        if fullname and str(fullname).strip() and str(fullname).strip().lower() != str(username).strip().lower():
            author += f" ({fullname})"
        header = f"{link}\n{author}"
    header = _escape_legacy_markdown(header)
    body = _escape_legacy_markdown((text or "").strip())
    if not body:
        return header[:MAX_CAPTION]
    budget = MAX_CAPTION - len(header) - 2
    if len(body) > budget:
        if budget <= 3:
            body = ""
        else:
            cut = body[: budget - 3]
            # never leave a dangling escape backslash (odd run at the end)
            while cut.endswith("\\") and (len(cut) - len(cut.rstrip("\\"))) % 2 == 1:
                cut = cut[:-1]
            body = cut + "..."
    if not body:
        return header[:MAX_CAPTION]
    return f"{header}\n\n{body}"


def parse_media_items(sosmed: str, payload: dict[str, Any], caption: str | None) -> list[dict[str, Any]]:
    """Turn an API payload into a list of media descriptors.

    Each descriptor is ``{"kind": "photo"|"video", "url": str, "thumb": str|None,
    "caption": str|None}``. Malformed entries are skipped.
    """
    items: list[dict[str, Any]] = []
    if not payload.get("success"):
        return items

    if sosmed == "api/capcut":
        if payload.get("highest_video"):
            items.append(
                {
                    "kind": "video",
                    "url": payload["highest_video"],
                    "thumb": payload.get("cover_url"),
                    "caption": caption,
                }
            )
        return items

    if sosmed == "api/tiktok" and payload.get("video"):
        items.append(
            {
                "kind": "video",
                "url": payload["video"][-1],
                "thumb": payload.get("thumbnail"),
                "caption": caption,
            }
        )
        return items

    raw_items = payload.get("media") or payload.get("photos") or []
    payload_thumb = payload.get("thumbnail") or ""
    total = len(raw_items)
    for index, entry in enumerate(raw_items):
        item_caption = caption if index == total - 1 else None
        try:
            if sosmed == "api/tiktok":
                items.append(
                    {
                        "kind": "photo",
                        "url": entry,
                        "thumb": None,
                        "caption": item_caption,
                    }
                )
                continue
            is_video = str(entry.get("type", "")).upper() == "VIDEO"
            if not is_video:
                if sosmed == "api/thread":
                    url = entry["media_url"]
                elif sosmed == "api/fb":
                    url = entry["imageHigh"]
                else:
                    url = entry["url"]
                items.append({"kind": "photo", "url": url, "thumb": None, "caption": item_caption})
            else:
                thumb = (
                    entry.get("thumbnail")
                    or entry.get("thumbnail_url")
                    or payload_thumb
                    or ""
                )
                if sosmed == "api/thread":
                    url = entry["media_url"]
                elif sosmed == "api/fb":
                    url = entry.get("hd_url") or entry.get("sd_url")
                else:
                    url = entry["url"]
                items.append(
                    {"kind": "video", "url": url, "thumb": thumb, "caption": item_caption}
                )
        except (KeyError, TypeError, AttributeError):
            continue
    return items


def escape_html(value: Any) -> str:
    """Escape text for Telegram HTML parse mode."""
    return html.escape(str(value), quote=False)
