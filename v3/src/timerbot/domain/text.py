"""Pure text helpers shared by the language detector and its use case."""
from __future__ import annotations

import re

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
