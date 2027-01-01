"""Redact IP addresses from log output.

``/log`` renders lines back to Telegram and the log file itself is shipped as
an attachment; hosts and endpoints (``http://168.107.88.149:8082/bot``) must
not leak in clear text. Every IPv4 quad keeps its first octet and replaces the
remaining three with ``-``; IPv6 keeps its first group. The same function is
applied at write time (formatter) and at display time (handler), so old lines
already on disk are masked too.
"""
from __future__ import annotations

import re

_IPV4_RE = re.compile(r"(?<![\w.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\w.])")
# at least two colons so plain "12:30" timestamps are never touched
# IPv6 only when it carries at least two colons and a hex letter or a "::"
# compression. ``12:30:45`` (clock time) must never be rewritten, so a
# multi-colon string of pure decimal groups is rejected in ``_mask_v6``.
_IPV6_RE = re.compile(
    r"(?<![\w:])((?:[0-9A-Fa-f]{1,4}:){2,7}[0-9A-Fa-f]{0,4})(?![\w:])"
)

REDACTED_OCTETS = "-.-.-"


def _octet_ok(value: str) -> bool:
    return value.isdigit() and len(value) <= 3 and int(value) <= 255


def _mask_v4(match: re.Match[str]) -> str:
    parts = match.groups()
    if not all(_octet_ok(part) for part in parts):
        return match.group(0)
    return f"{parts[0]}.{REDACTED_OCTETS}"


def _mask_v6(match: re.Match[str]) -> str:
    raw = match.group(1)
    groups = [group for group in raw.strip(":").split(":") if group]
    if len(groups) < 2:
        return match.group(0)
    # Pure decimal groups with no "::" is a time-of-day (12:30:45), not a host.
    has_hex = any(ch in raw.lower() for ch in "abcdef")
    if "::" not in raw and not has_hex and all(group.isdigit() and int(group) < 60
                                              for group in groups):
        return match.group(0)
    first = groups[0]
    return first + ":" + ":-" * (len(groups) - 1)


# compressed forms that start with "::" (``::1``, ``::ffff:10.0.0.1``)
_IPV6_LEADING_RE = re.compile(r"(?<![\w:])(::[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4})*)(?![\w:])")


def redact_ips(text: str) -> str:
    """Mask every IPv4/IPv6 address found in ``text``."""
    if not text:
        return text
    masked = _IPV4_RE.sub(_mask_v4, text)
    masked = _IPV6_RE.sub(_mask_v6, masked)
    return _IPV6_LEADING_RE.sub("::" + "-", masked)
