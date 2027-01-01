"""Reused HTTP client for the opt-in legacy commands (``/cm`` ``/cyt`` ``/itungin``).

One lazily-created ``httpx.AsyncClient`` is shared across calls instead of a
fresh client per request; :meth:`LegacyHttpClient.aclose` is invoked from
``Integrations.aclose()`` on bot shutdown.
"""
from __future__ import annotations

import httpx

DEFAULT_TIMEOUT = 60.0


class LegacyHttpClient:
    """Lazily-created, reused ``httpx.AsyncClient`` for legacy handlers."""

    def __init__(self, timeout: float = DEFAULT_TIMEOUT) -> None:
        self._timeout = timeout
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        """The shared client, created on first access and recreated if closed."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=True,
                verify=False,
                headers={"User-Agent": "Mozilla"},
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


__all__ = ["DEFAULT_TIMEOUT", "LegacyHttpClient"]
