"""Best-effort IceTea bridge notification used by the ASL flow."""
from __future__ import annotations

import logging

import httpx

logger = logging.getLogger(__name__)

ICETEA_URL = "https://telegram-bot.teainside.org/api.php"
REQUEST_TIMEOUT = 10.0


class IceTeaBridge:
    """Notifies the external IceTea bridge that a member answered the ASL prompt."""

    def __init__(self, api_key: str | None, timeout: float = REQUEST_TIMEOUT, client: httpx.AsyncClient | None = None) -> None:
        self._api_key = api_key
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

    async def notify_asl(self, *, chat_id: int, user_id: str, message_id: int) -> None:
        """Report an ASL answer; silently skipped when no API key is configured."""
        if not self._api_key:
            return
        try:
            await self._http().get(
                ICETEA_URL,
                params={
                    "action": "asl_msg",
                    "key": self._api_key,
                    "chat_id": chat_id,
                    "user_id": user_id,
                    "msg_id": message_id,
                },
            )
        except Exception:
            logger.debug("IceTea bridge call failed", exc_info=True)
