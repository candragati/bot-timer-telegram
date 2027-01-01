"""Async wrapper around the KawalCorona API and its history chart."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Sequence

import httpx

BASE_URL = "https://api.kawalcorona.com"
PROVINCES_URL = f"{BASE_URL}/indonesia/provinsi"
REQUEST_TIMEOUT = 20.0

# Chart palette (R, G, B) for the three series.
_SERIES_COLORS = ((220, 50, 47), (40, 160, 80), (120, 120, 120))
_SERIES_LABELS = ("positif", "sembuh", "meninggal")


class CoronaService:
    """Fetches Indonesian COVID statistics and renders history charts."""

    def __init__(self, timeout: float = REQUEST_TIMEOUT, client: httpx.AsyncClient | None = None) -> None:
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

    async def provinces(self) -> list[dict[str, Any]]:
        """Return the list of province attribute dicts."""
        response = await self._http().get(PROVINCES_URL)
        response.raise_for_status()
        payload = response.json()
        return [item["attributes"] for item in payload]

    @staticmethod
    def render_chart(
        *,
        prefix: Path,
        title: str,
        history: Sequence[tuple],
    ) -> Path:
        """Render a PNG line chart for ``history`` rows using Pillow.

        ``history`` rows are ``(positif, sembuh, meninggal, 'YYYY-MM-DD')``.
        Returns the PNG path. Blocking; call via ``render_chart_async``.
        """
        from PIL import Image, ImageDraw, ImageFont

        width, height = 600, 400
        margin_left, margin_right, margin_top, margin_bottom = 55, 20, 55, 45
        image = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(image)
        try:
            font = ImageFont.load_default(size=12)
            title_font = ImageFont.load_default(size=16)
        except TypeError:  # Pillow < 10.1 has no size argument
            font = ImageFont.load_default()
            title_font = font

        plot_left = margin_left
        plot_right = width - margin_right
        plot_top = margin_top
        plot_bottom = height - margin_bottom

        series = [
            [int(row[0] or 0) for row in history],
            [int(row[1] or 0) for row in history],
            [int(row[2] or 0) for row in history],
        ]
        labels = [str(row[3]) for row in history]
        max_value = max((max(values) for values in series if values), default=0) or 1
        point_count = len(history)

        # Title and legend
        draw.text((plot_left, 12), str(title).upper(), fill=(0, 0, 0), font=title_font)
        legend_x = plot_left
        for color, label in zip(_SERIES_COLORS, _SERIES_LABELS):
            draw.line([(legend_x, 38), (legend_x + 18, 38)], fill=color, width=3)
            draw.text((legend_x + 22, 32), label, fill=(60, 60, 60), font=font)
            legend_x += 110

        # Axes
        draw.line([(plot_left, plot_top), (plot_left, plot_bottom)], fill=(180, 180, 180))
        draw.line([(plot_left, plot_bottom), (plot_right, plot_bottom)], fill=(180, 180, 180))
        for step in range(5):
            value = max_value * step / 4
            y = plot_bottom - (plot_bottom - plot_top) * step / 4
            draw.line([(plot_left, y), (plot_right, y)], fill=(235, 235, 235))
            draw.text((4, y - 6), str(int(value)), fill=(100, 100, 100), font=font)

        def point(index: int, value: int) -> tuple[float, float]:
            if point_count == 1:
                x = (plot_left + plot_right) / 2
            else:
                x = plot_left + (plot_right - plot_left) * index / (point_count - 1)
            y = plot_bottom - (plot_bottom - plot_top) * (value / max_value)
            return x, y

        for values, color in zip(series, _SERIES_COLORS):
            points = [point(index, value) for index, value in enumerate(values)]
            if len(points) > 1:
                draw.line(points, fill=color, width=2)
            for x, y in points:
                draw.ellipse([x - 3, y - 3, x + 3, y + 3], fill=color)

        # X labels: short day numbers, thinned out when crowded.
        stride = max(1, point_count // 12)
        for index in range(0, point_count, stride):
            x, _ = point(index, 0)
            label = labels[index][8:10] or labels[index]
            draw.text((x - 6, plot_bottom + 6), label, fill=(60, 60, 60), font=font)

        png_path = prefix.with_suffix(".png")
        image.save(png_path, format="PNG")
        return png_path

    async def render_chart_async(
        self, *, prefix: Path, title: str, history: Sequence[tuple]
    ) -> Path:
        return await asyncio.to_thread(
            self.render_chart, prefix=prefix, title=title, history=list(history)
        )
