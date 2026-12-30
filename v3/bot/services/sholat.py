"""Async client for the banghasan.com prayer-time API."""
from __future__ import annotations

from typing import Any

import httpx

CITIES_URL = "https://api.banghasan.com/sholat/format/json/kota"
SCHEDULE_URL = "https://api.banghasan.com/sholat/format/json/jadwal/kota/{kota_id}/tanggal/{tanggal}"
REQUEST_TIMEOUT = 20.0


class SholatService:
    """Fetches city lists and daily prayer schedules."""

    def __init__(self, timeout: float = REQUEST_TIMEOUT) -> None:
        self._timeout = timeout

    async def cities(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.get(CITIES_URL)
            response.raise_for_status()
            payload = response.json()
        return list(payload.get("kota", []))

    async def schedule(self, kota_id: str, tanggal: str) -> dict[str, str]:
        """Return the raw ``jadwal.data`` mapping for ``tanggal`` (YYYY-MM-DD)."""
        url = SCHEDULE_URL.format(kota_id=kota_id, tanggal=tanggal)
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.get(url)
            response.raise_for_status()
            payload = response.json()
        return dict(payload["jadwal"]["data"])
