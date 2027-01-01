"""yt-dlp backed YouTube download for the legacy ``/cyt`` command.

The legacy path calls the dead ``qiospay.site`` API (NXDOMAIN since 2025), so
``/cyt`` now downloads with yt-dlp when the API is unavailable. yt-dlp is an
optional dependency (``pip install yt-dlp``); without it the handler reports a
clear message instead of silently doing nothing.

All blocking work (extraction + download) runs in a worker thread; callers pass
``asyncio.to_thread``. Progress is not streamed, only the final file path.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

#: Telegram's bot upload ceiling is 50 MB (2 GB with a local Bot API server).
MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024
DEFAULT_MAX_HEIGHT = 480


@dataclass(frozen=True)
class Download:
    """Result of a yt-dlp download."""

    path: Path | None
    title: str = ""
    duration: int | None = None
    resolution: str = ""
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.path is not None and self.error is None


def available() -> bool:
    """True when the optional ``yt_dlp`` module can be imported."""
    try:
        import importlib.util

        return importlib.util.find_spec("yt_dlp") is not None
    except Exception:
        return False


def _format_for(max_height: int) -> str:
    """Prefer a video+audio merge capped at ``max_height``.

    ``bestvideo`` alone is video-only on YouTube; without a separate audio
    stream Telegram receives a silent file. The trailing ``/b`` keeps very old
    videos (single pre-merged stream) working.
    """
    return (
        f"bv*[height<={max_height}]+ba/b[height<={max_height}]/b"
        " / worst"  # last resort: any playable stream
    )


def download_sync(
    url: str,
    *,
    out_dir: Path,
    max_height: int = DEFAULT_MAX_HEIGHT,
    max_filesize: int = MAX_UPLOAD_BYTES,
    cookies: str | None = None,
) -> Download:
    """Download ``url`` with yt-dlp; returns a :class:`Download` (never raises)."""
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.utils import DownloadError
    except Exception as exc:  # pragma: no cover - optional dependency
        return Download(path=None, error=f"yt-dlp tidak terpasang: {exc}")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    options = {
        "format": _format_for(max_height),
        "outtmpl": str(out_dir / "%(title).120s [%(id)s].%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "merge_output_format": "mp4",
        "max_filesize": max_filesize,
        "socket_timeout": 30,
        "retries": 3,
        "restrictfilenames": True,
        "windowsfilenames": True,
        "cachedir": False,
    }
    if cookies:
        options["cookiefile"] = cookies
    try:
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
            if info is None:
                return Download(path=None, error="tidak ada hasil dari yt-dlp")
            if info.get("entries"):
                info = next((entry for entry in info["entries"] if entry), None)
                if info is None:
                    return Download(path=None, error="playlist tanpa entri")
            target = info.get("requested_downloads") or []
            downloaded = None
            if target:
                downloaded = target[0].get("filepath")
            if not downloaded:
                downloaded = ydl.prepare_filename(info)
            path = Path(downloaded)
            if not path.exists():
                return Download(
                    path=None,
                    title=str(info.get("title") or ""),
                    error="file hasil download tidak ditemukan",
                )
            size = path.stat().st_size
            if max_filesize and size > max_filesize:
                path.unlink(missing_ok=True)
                return Download(
                    path=None,
                    title=str(info.get("title") or ""),
                    error=f"ukuran file melebihi batas ({size} byte)",
                )
            return Download(
                path=path,
                title=str(info.get("title") or ""),
                duration=info.get("duration"),
                resolution=str(info.get("resolution") or ""),
            )
    except DownloadError as exc:
        message = str(exc)
        if "maximum file size" in message.lower() or "larger than" in message.lower():
            message = "ukuran file melebihi batas"
        return Download(path=None, error=message)
    except Exception as exc:  # pragma: no cover - network/format failures
        return Download(path=None, error=str(exc))
