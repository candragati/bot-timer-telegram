"""Async wrapper around the NudeDetector NSFW classifier."""
from __future__ import annotations

import asyncio
import gc
import logging
from typing import Any

from timerbot.domain.errors import NsfwUnavailableError

logger = logging.getLogger(__name__)

IGNORED_CLASSES = frozenset({"FACE_FEMALE", "FACE_MALE"})


class NsfwService:
    """Lazily loads the (heavy) NudeDetector model once per process."""

    def __init__(self) -> None:
        self._detector: Any | None = None

    def _load(self) -> Any:
        if self._detector is None:
            try:
                from nudenet import NudeDetector  # imported lazily: heavy dependency
            except Exception as exc:  # pragma: no cover - optional dependency
                raise NsfwUnavailableError(str(exc)) from exc
            self._detector = NudeDetector()
        return self._detector

    async def aclose(self) -> None:
        """Drop the loaded detector so the ONNX model can be freed on shutdown."""
        if self._detector is None:
            return
        self._detector = None
        # The model is a large native object; collect so the memory is returned
        # before the process exits or the runtime is rebuilt in tests.
        await asyncio.to_thread(gc.collect)

    def _detect_sync(self, image_path: str) -> list[dict[str, Any]]:
        return list(self._load().detect(image_path))

    async def analyse(self, image_path: str) -> tuple[float, str]:
        """Return ``(max_unsafe_score_0_to_100, human_readable_details)``."""
        results = await asyncio.to_thread(self._detect_sync, image_path)
        details = ""
        scores: list[float] = []
        for item in results:
            if item["class"] in IGNORED_CLASSES:
                continue
            details += f"{item['class']} {item['score'] * 100:,.2f}%\n"
            scores.append(float(item["score"]))
        unsafe_score = max(scores, default=0.0)
        return round(unsafe_score * 100, 2), details
