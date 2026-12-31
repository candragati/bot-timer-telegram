"""Media downloading and ffmpeg slideshow creation for the social downloader."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import httpx

logger = logging.getLogger(__name__)


class SlideshowError(RuntimeError):
    """Raised when ffmpeg/ffprobe fails."""


@dataclass(frozen=True)
class DownloadedFile:
    path: Path | None
    success: bool
    error: str | None = None
    size: int = 0


async def download_media(
    temp_dir: Path, media_url: str, client: httpx.AsyncClient | None = None
) -> DownloadedFile:
    """Download ``media_url`` into ``temp_dir`` with a random file name."""
    try:
        own_client = client is None
        client = client or httpx.AsyncClient(timeout=60.0, follow_redirects=True)
        try:
            response = await client.get(media_url)
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            extension = "." + (content_type.split("/")[-1] if "/" in content_type else "tmp")
            filename = f"media_{os.urandom(4).hex()}{extension}"
            filepath = Path(temp_dir) / filename
            await asyncio.to_thread(filepath.write_bytes, response.content)
        finally:
            if own_client:
                await client.aclose()
        if ".heic" in media_url:
            converted = await asyncio.to_thread(convert_heic_to_jpeg, str(filepath))
            if converted:
                filepath = Path(converted)
        return DownloadedFile(path=filepath, success=True, size=filepath.stat().st_size)
    except Exception as exc:
        return DownloadedFile(path=None, success=False, error=str(exc))


def convert_heic_to_jpeg(input_path: str, max_size: int = 320, quality: int = 75) -> str | None:
    """Convert a HEIC image (requires ``pillow-heif``) to a small JPEG."""
    try:
        from PIL import Image
        from pillow_heif import register_heif_opener

        register_heif_opener()
        image = Image.open(input_path).convert("RGB")
        width, height = image.size
        ratio = min(max_size / width, max_size / height)
        image = image.resize((int(width * ratio), int(height * ratio)), Image.Resampling.LANCZOS)
        new_path = input_path.rsplit(".", 1)[0] + ".jpg"
        current_quality = quality
        while current_quality > 5:
            image.save(new_path, "JPEG", quality=current_quality, optimize=True)
            if os.path.getsize(new_path) <= 200 * 1024:
                break
            current_quality -= 5
        return new_path
    except Exception as exc:  # pragma: no cover - requires Pillow + pillow-heif
        logger.warning("HEIC conversion failed: %s", exc)
        return None


async def _run(cmd: Sequence[str]) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _stdout, stderr = await process.communicate()
    return process.returncode or 0, stderr.decode(errors="replace")


async def _run_checked(cmd: Sequence[str]) -> str:
    code, stderr = await _run(cmd)
    if code != 0:
        raise SlideshowError(f"{cmd[0]} failed ({code}): {stderr.strip()}")
    return stderr


async def _probe_duration(path: str) -> float:
    process = await asyncio.create_subprocess_exec(
        "ffprobe", "-hide_banner", "-loglevel", "error", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        raise SlideshowError(f"ffprobe failed: {stderr.decode(errors='replace')}")
    return float(stdout.decode().strip())


async def _download_all(
    temp_dir: Path, urls: Iterable[str], client: httpx.AsyncClient | None = None
) -> list[Path]:
    files: list[Path] = []
    async with contextlib.AsyncExitStack() as stack:
        if client is None:
            client = await stack.enter_async_context(
                httpx.AsyncClient(timeout=60.0, follow_redirects=True)
            )
        for url in urls:
            result = await download_media(temp_dir, url, client)
            if not result.success or result.path is None:
                raise SlideshowError(result.error or "download failed")
            files.append(result.path)
    return files


async def create_slideshow(
    temp_dir: Path,
    image_urls: Sequence[str],
    audio_url: str,
    output_path: Path,
    *,
    duration_per_image: int = 3,
    threads: int = 32,
    client: httpx.AsyncClient | None = None,
) -> Path:
    """Combine still images and an audio track into a 720x1280 MP4.

    Ported from ``bot_timer.create_slideshow_ffmpeg``; the scale/pad filter and
    duration arithmetic are unchanged. ``client`` may supply a shared
    ``httpx.AsyncClient``; otherwise one is created for this call.
    """
    temp_dir = Path(temp_dir)
    image_paths = await _download_all(temp_dir, image_urls, client)
    audio_download = await download_media(temp_dir, audio_url, client)
    if not audio_download.success or audio_download.path is None:
        raise SlideshowError(audio_download.error or "audio download failed")
    audio_path = str(audio_download.path)
    audio_duration = await _probe_duration(audio_path)

    concat_file = temp_dir / "images.txt"
    slideshow_video = temp_dir / "slideshow_temp.mp4"
    temp_audio = temp_dir / "audio_temp.aac"
    video_filter = (
        "scale="
        "'if(gt(a,0.5625),720,-2)':"
        "'if(gt(a,0.5625),-2,1280)',"
        "pad=720:1280:(ow-iw)/2:(oh-ih)/2:black"
    )

    if len(image_paths) == 1:
        await _run_checked(
            [
                "ffmpeg", "-noautorotate", "-y", "-hide_banner", "-loglevel", "error",
                "-threads", str(threads), "-loop", "1", "-i", str(image_paths[0]),
                "-t", str(audio_duration), "-vf", video_filter,
                "-pix_fmt", "yuv420p", "-c:v", "libx264", str(slideshow_video),
            ]
        )
        await _run_checked(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-threads", str(threads), "-i", audio_path, "-c:a", "aac", str(temp_audio),
            ]
        )
    else:
        total_duration_concat = 0
        lines: list[str] = []
        total_images = len(image_paths)
        for index, path in enumerate(image_paths):
            lines.append(f"file '{path.resolve()}'\n")
            if index == total_images - 1:
                if audio_duration < total_duration_concat + 3:
                    lines.append(f"duration {duration_per_image}\n")
                else:
                    lines.append(f"duration {audio_duration - total_duration_concat - 3}\n")
            else:
                lines.append(f"duration {duration_per_image}\n")
                total_duration_concat += duration_per_image
        lines.append(f"file '{image_paths[-1].resolve()}'\n")
        await asyncio.to_thread(concat_file.write_text, "".join(lines), encoding="utf-8")

        await _run_checked(
            [
                "ffmpeg", "-noautorotate", "-y", "-hide_banner", "-loglevel", "error",
                "-threads", str(threads), "-f", "concat", "-safe", "0", "-i", str(concat_file),
                "-vf", video_filter, "-pix_fmt", "yuv420p", "-c:v", "libx264",
                str(slideshow_video),
            ]
        )
        slideshow_duration = await _probe_duration(str(slideshow_video))
        if audio_duration < slideshow_duration:
            await _run_checked(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-threads", str(threads), "-stream_loop", "-1", "-i", audio_path,
                    "-t", str(slideshow_duration), "-c:a", "aac", str(temp_audio),
                ]
            )
        else:
            await _run_checked(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-threads", str(threads), "-i", audio_path,
                    "-t", str(slideshow_duration), "-c:a", "aac", str(temp_audio),
                ]
            )
        concat_file.unlink(missing_ok=True)

    await _run_checked(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-threads", str(threads), "-i", str(slideshow_video), "-i", str(temp_audio),
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", str(output_path),
        ]
    )
    return output_path
