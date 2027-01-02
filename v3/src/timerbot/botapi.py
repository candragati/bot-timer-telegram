"""Optional custom Telegram Bot API endpoint (Local Bot API Server).

``BOT_API_URL`` in the environment can point the bot at a self-hosted Bot API
server (e.g. ``http://127.0.0.1:8082/``). When it is unset, ``none``, or the
server does not answer ``getMe`` at startup, the official endpoint
``https://api.telegram.org/bot`` is used instead.
"""
from __future__ import annotations

import logging

import httpx

from timerbot.config import Settings

logger = logging.getLogger(__name__)

OFFICIAL_BOT_API = "https://api.telegram.org/bot"


def bot_api_base(value: str | None) -> str:
    """Normalise ``BOT_API_URL`` to a PTB ``base_url`` ending in ``/bot``.

    ``None``, empty, ``none``, ``official`` and ``default`` mean the official
    endpoint. Any other value gets a ``/bot`` suffix (and no trailing slash).
    """
    cleaned = (value or "").strip()
    if not cleaned or cleaned.lower() in {"none", "official", "default"}:
        return OFFICIAL_BOT_API
    base = cleaned.rstrip("/")
    if not base.endswith("/bot"):
        base += "/bot"
    return base


def probe_bot_api(base_url: str, token: str, timeout: float = 2.0) -> bool:
    """Return ``True`` when ``{base_url}{token}/getMe`` answers ``ok``."""
    try:
        response = httpx.get(f"{base_url}{token}/getMe", timeout=timeout)
        return response.status_code == 200 and bool(response.json().get("ok"))
    except (httpx.HTTPError, OSError, ValueError):
        return False


def pick_bot_api(settings: Settings) -> str:
    """Choose the Bot API base: custom (if reachable) else official."""
    base = bot_api_base(settings.bot_api_url)
    if base == OFFICIAL_BOT_API:
        return base
    if probe_bot_api(base, settings.token):
        logger.info("Using custom Bot API endpoint %s", base)
        return base
    logger.warning(
        "Custom Bot API endpoint %s is unreachable; falling back to %s",
        base, OFFICIAL_BOT_API,
    )
    return OFFICIAL_BOT_API


# --------------------------------------------------------------------------- #
# Local Bot API fallback for oversized uploads
# --------------------------------------------------------------------------- #

_FILE_TOO_LARGE_HINTS = (
    "file is too big",
    "file is too large",
    "file too large",
    "request entity too large",
    "payload too large",
    "entity too large",
)

#: Bot instances (by id) that should replay oversized uploads on the local server.
_FALLBACK_BASE: dict[int, str] = {}
_FALLBACK_BOTS: dict[int, object] = {}
#: Local-primary bots (by id) -> official base URL to replay connection failures on.
_OFFICIAL_FALLBACK: dict[int, str] = {}
_OFFICIAL_FALLBACK_BOTS: dict[int, object] = {}
_PATCHED = False
_ORIGINAL_POST = None  # set by _ensure_patch(); tests may patch it


def is_file_too_large(exc: BaseException) -> bool:
    """True when a Bot API error means the upload exceeded the endpoint limit."""
    if getattr(exc, "code", None) == 413:
        return True
    text = str(exc).lower()
    return any(hint in text for hint in _FILE_TOO_LARGE_HINTS)


def rewind_input_files(value: object) -> None:
    """Seek every InputFile handle in a ``_post`` payload back to byte 0.

    PTB reads the file during the failed upload; retrying the same payload through
    the local Bot API needs the stream at the beginning again.
    """
    from telegram import InputFile

    if isinstance(value, InputFile):
        content = getattr(value, "input_file_content", None)
        seek = getattr(content, "seek", None)
        if callable(seek):
            try:
                seek(0)
            except Exception:  # pragma: no cover - non-seekable stream
                pass
        return
    if isinstance(value, dict):
        for item in value.values():
            rewind_input_files(item)
        return
    if isinstance(value, (list, tuple, set)):
        for item in value:
            rewind_input_files(item)
        return
    if hasattr(value, "media") or hasattr(value, "thumbnail"):
        for attr in ("media", "thumbnail"):
            if hasattr(value, attr):
                rewind_input_files(getattr(value, attr))


def _make_fallback_bot(token: str, base_url: str):
    from telegram import Bot
    from telegram.request import HTTPXRequest

    request = HTTPXRequest(
        connection_pool_size=8,
        read_timeout=120.0,
        write_timeout=900.0,
        media_write_timeout=900.0,
        connect_timeout=30.0,
        pool_timeout=5.0,
        httpx_kwargs={"verify": False},
    )
    return Bot(token=token, base_url=base_url, request=request)


def _make_official_fallback_bot(token: str, base_url: str):
    """Official-endpoint Bot with the same tuned HTTP requests as the primary."""
    from telegram import Bot
    from telegram.request import HTTPXRequest

    request = HTTPXRequest(
        connection_pool_size=128,
        read_timeout=30.0,
        write_timeout=60.0,
        media_write_timeout=120.0,
        connect_timeout=10.0,
        pool_timeout=5.0,
        httpx_kwargs={"verify": False},
    )
    get_updates_request = HTTPXRequest(
        connection_pool_size=8,
        read_timeout=40.0,
        write_timeout=20.0,
        connect_timeout=10.0,
        pool_timeout=5.0,
        httpx_kwargs={"verify": False},
    )
    return Bot(
        token=token, base_url=base_url, request=request,
        get_updates_request=get_updates_request,
    )


def _ensure_patch() -> None:
    """Wrap ``telegram.Bot._post`` once so registered bots retry large uploads."""
    global _PATCHED, _ORIGINAL_POST
    if _PATCHED:
        return
    from telegram import Bot
    from telegram.error import BadRequest, NetworkError, TimedOut

    _ORIGINAL_POST = Bot._post

    async def _post(self, endpoint, data=None, **kwargs):
        try:
            return await _ORIGINAL_POST(self, endpoint, data, **kwargs)
        except BadRequest as exc:
            base = _FALLBACK_BASE.get(id(self))
            if not base or not is_file_too_large(exc):
                raise
            logger.info(
                "Bot API %s rejected upload (%s); retrying via local Bot API %s",
                endpoint, exc, base,
            )
            rewind_input_files(data)
            fallback = _FALLBACK_BOTS.get(id(self))
            if fallback is None:
                fallback = _make_fallback_bot(self.token, base)
                _FALLBACK_BOTS[id(self)] = fallback
            return await fallback._post(endpoint, data, **kwargs)
        except NetworkError as exc:
            # Local Bot API down (connection refused/reset): replay on the official endpoint.
            if isinstance(exc, TimedOut):
                raise
            base = _OFFICIAL_FALLBACK.get(id(self))
            if not base:
                raise
            logger.warning(
                "Bot API %s failed on local primary (%s); retrying via %s",
                endpoint, exc, base,
            )
            rewind_input_files(data)
            fallback = _OFFICIAL_FALLBACK_BOTS.get(id(self))
            if fallback is None:
                fallback = _make_official_fallback_bot(self.token, base)
                _OFFICIAL_FALLBACK_BOTS[id(self)] = fallback
            return await _ORIGINAL_POST(fallback, endpoint, data, **kwargs)

    Bot._post = _post
    _PATCHED = True


def install_large_file_fallback(bot, bot_api_url: str | None) -> None:
    """Register ``bot`` so 'file is too big' uploads replay via ``bot_api_url``.

    Regular updates/messages keep using the official endpoint; only oversized
    uploads (over the 50 MB official limit) hit the local Bot API server.
    """
    base = bot_api_base(bot_api_url)
    if base == OFFICIAL_BOT_API:
        return
    _ensure_patch()
    _FALLBACK_BASE[id(bot)] = base


def install_official_fallback(bot, official_base_url: str = OFFICIAL_BOT_API) -> None:
    """Register a local-primary ``bot`` to fail over to the official endpoint.

    Connection-level failures (local Bot API stopped/unreachable) replay the same
    call — including ``getUpdates`` — on ``official_base_url``.
    """
    _ensure_patch()
    _OFFICIAL_FALLBACK[id(bot)] = official_base_url
