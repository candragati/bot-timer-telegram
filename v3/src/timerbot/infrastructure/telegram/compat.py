"""Helpers to extract author information from a forwarded message.

PTB v22 replaced ``Message.forward_from`` with ``Message.forward_origin``;
these helpers provide the username/id the legacy code expected.
"""
from __future__ import annotations

from typing import Any


def forwarded_author(message: Any) -> tuple[str | None, int | None]:
    """Return ``(username, user_id)`` of the original author, if available."""
    origin = getattr(message, "forward_origin", None)
    if origin is None:
        return None, None
    sender_user = getattr(origin, "sender_user", None)
    if sender_user is not None:
        return getattr(sender_user, "username", None), getattr(sender_user, "id", None)
    hidden_name = getattr(origin, "sender_user_name", None)
    if hidden_name:
        return hidden_name, None
    chat = getattr(origin, "sender_chat", None) or getattr(origin, "chat", None)
    if chat is not None:
        return getattr(chat, "username", None), getattr(chat, "id", None)
    return None, None


def forwarded_metadata(message: Any) -> tuple[str | None, str | None]:
    """Return ``(forward_username, forward_name)`` as stored in ``rekam_log``."""
    origin = getattr(message, "forward_origin", None)
    if origin is None:
        return None, None
    sender_user = getattr(origin, "sender_user", None)
    if sender_user is not None:
        first = getattr(sender_user, "first_name", None) or ""
        last = getattr(sender_user, "last_name", None) or ""
        return getattr(sender_user, "username", None), f"{first} {last}"
    hidden_name = getattr(origin, "sender_user_name", None)
    if hidden_name:
        return None, hidden_name
    chat = getattr(origin, "sender_chat", None) or getattr(origin, "chat", None)
    if chat is not None:
        return getattr(chat, "username", None), getattr(chat, "title", None)
    return None, None
