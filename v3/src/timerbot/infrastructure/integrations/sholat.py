"""Async client for the banghasan.com prayer-time API."""
from __future__ import annotations

from typing import Any

import httpx

CITIES_URL = "https://api.banghasan.com/sholat/format/json/kota"
SCHEDULE_URL = "https://api.banghasan.com/sholat/format/json/jadwal/kota/{kota_id}/tanggal/{tanggal}"
REQUEST_TIMEOUT = 20.0


class SholatService:
    """Fetches city lists and daily prayer schedules over one reused client."""

    def __init__(self, timeout: float = REQUEST_TIMEOUT) -> None:
        self._timeout = timeout
        self._client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self._timeout, follow_redirects=True)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def cities(self) -> list[dict[str, Any]]:
        response = await self._http().get(CITIES_URL)
        response.raise_for_status()
        payload = response.json()
        return list(payload.get("kota", []))

    async def schedule(self, kota_id: str, tanggal: str) -> dict[str, str]:
        """Return the raw ``jadwal.data`` mapping for ``tanggal`` (YYYY-MM-DD)."""
        url = SCHEDULE_URL.format(kota_id=kota_id, tanggal=tanggal)
        response = await self._http().get(url)
        response.raise_for_status()
        payload = response.json()
        return dict(payload["jadwal"]["data"])
