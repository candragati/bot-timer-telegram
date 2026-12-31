"""Heuristics used by the ``/spam`` command and the automatic spam filter.

Ported from the legacy ``bot_timer.remove_urls_no_regex`` / ``proses_spam``
methods; the behaviour is intentionally identical.
"""
from __future__ import annotations


def remove_urls_no_regex(text: str) -> str:
    """Strip http(s):// and www. links and bare domain tokens from ``text``."""
    result: list[str] = []
    i = 0
    length = len(text)
    while i < length:
        if text[i:i + 7].lower() == "http://" or text[i:i + 8].lower() == "https://":
            while i < length and not text[i].isspace():
                i += 1
        elif text[i:i + 4].lower() == "www.":
            while i < length and not text[i].isspace():
                i += 1
        else:
            j = i
            while j < length and not text[j].isspace():
                j += 1
            token = text[i:j]
            if "." in token and len(token.split(".")[-1]) >= 2:
                i = j
            else:
                result.append(text[i])
                i += 1
    return "".join(result)


def is_spam_text(text: str) -> bool:
    """Return ``True`` when non-Latin characters outnumber Latin characters.

    Emoji ranges and emoji modifiers are ignored, as in the original bot.
    """
    cleaned = remove_urls_no_regex(text)
    unicode_count = 0
    normal_count = 0
    for char in cleaned:
        cp = ord(char)
        if 0x0000 <= cp <= 0x024F:
            normal_count += 1
        elif (0x1F300 <= cp <= 0x1FAFF) or (0x2600 <= cp <= 0x27BF):
            continue
        elif cp == 0x200D or (0xFE0E <= cp <= 0xFE0F) or (0x1F3FB <= cp <= 0x1F3FF):
            continue
        else:
            unicode_count += 1
    return unicode_count > normal_count
