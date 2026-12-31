"""Text and escaping helpers shared across handlers."""
from __future__ import annotations

from typing import Any

from telegram import MessageEntity, User


def escape_markdown_v2(text: Any) -> str:
    """Escape Telegram MarkdownV2 special characters outside code blocks."""
    special_chars = (
        "_", "*", "[", "]", "(", ")", "~", "`", ">", "#",
        "+", "-", "=", "|", "{", "}", ".", "!",
    )
    return "".join(f"\\{c}" if c in special_chars else c for c in str(text))


def display_name(user: User | None, fallback: str = "") -> str:
    """Best-effort human label for a Telegram user."""
    if user is None:
        return fallback
    return user.username or user.first_name or fallback or str(user.id)


def full_name(user: User | None) -> str | None:
    """``first_name last_name`` as the legacy code stored it."""
    if user is None:
        return None
    parts = [part for part in (user.first_name, user.last_name) if part]
    return " ".join(parts) or None


def custom_emoji_count(entities: list[MessageEntity] | None) -> int:
    """Number of ``custom_emoji`` entities in a message's entity list."""
    if not entities:
        return 0
    return sum(1 for entity in entities if entity.type == "custom_emoji")
