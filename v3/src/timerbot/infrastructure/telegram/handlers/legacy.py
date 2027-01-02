"""Legacy commands that were disabled/commented out in the original bot.

They are registered only when ``ENABLE_LEGACY_COMMANDS=true``:

* ``/cm``       – auto-download social media links (old ``cmedia``)
* ``/cyt``      – YouTube download via qiospay (old ``cyt``)
* ``/usmedia``  – update an existing media row by keyword (old ``umedia.smedia``)
* ``/umedia``   – resend archived media rows missing ``image_size`` (old ``umedia.echo``)
* ``/itungin``  – OCR + solve a photographed formula (old ``kalkulus.itungin``)
"""
from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import tempfile
import time
import traceback
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx
from telegram import InputMediaPhoto, InputMediaVideo, Update
from telegram.error import BadRequest, RetryAfter, TimedOut
from telegram.ext import ContextTypes

from timerbot.domain.kamus import kamus
from timerbot.infrastructure.telegram.rich import send_rich_media
from timerbot.infrastructure.telegram.runtime import get_runtime
from timerbot.infrastructure.integrations.slideshow import create_slideshow, download_media
from timerbot.infrastructure.integrations.social import (
    build_caption,
    detect_social_endpoint,
    extract_first_url,
    parse_media_items,
    strip_query,
)
from .media import describe_media, send_saved_media

logger = logging.getLogger(__name__)

MEDIA_CHUNK_SIZE = 10
MEDIA_SEND_WORKERS = 16

#: Idle ceiling for one yt-dlp download: no progress for this long = stuck (probe 90 s).
YTDLP_TIMEOUT_SECONDS = float(os.environ.get("CYT_TIMEOUT", "900"))
YTDLP_PROBE_TIMEOUT_SECONDS = 90.0


def _first_url(message) -> str | None:
    text = message.text or message.caption or ""
    link_urls = [
        entity.url
        for entity in (message.entities or [])
        if entity.type == "text_link" and getattr(entity, "url", None)
    ]
    return extract_first_url(text, link_urls)


async def _delete_source_message(message) -> None:
    """Remove the triggering message (command or bare link) before processing."""
    try:
        await message.delete()
    except Exception:
        pass


_SOCIAL_FEATURES = {
    "api/ig": "ig",
    "api/fb": "fb",
    "api/tiktok": "tiktok",
    "api/twit": "twitter",
    "api/thread": "threads",
}


def _features_for_url(url: str | None) -> tuple[str, ...]:
    """Settings fields that must be ON for ``url`` (per-platform switches)."""
    if not url:
        return ()
    if _is_youtube(url):
        return ("youtube",)
    endpoint = detect_social_endpoint(urlparse(url).hostname)
    if endpoint == "api/reddit":
        return ("reddit",)
    platform = _SOCIAL_FEATURES.get(endpoint or "")
    if platform:
        return (platform,)
    if endpoint:
        # e.g. capcut: no feature switch exists -> never enabled for non-sudo
        return ("capcut",)
    return ()


async def _legacy_command_allowed(update: Update, context: ContextTypes.DEFAULT_TYPE,
                                   feature: str | tuple[str, ...] = "sosmed") -> bool:
    """``/cm``, ``/cyt`` and autodl gate.

    Sudo users may use them anywhere (DM or any group). Other users only in
    groups where the per-chat ``feature`` switch (sosmed/youtube/reddit) is not
    OFF (default ON); everyone else is ignored silently.
    """
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return False
    if user.id in runtime.settings.sudo_ids:
        return True
    if chat.type not in ("group", "supergroup"):
        return False
    features = (feature,) if isinstance(feature, str) else tuple(feature)
    try:
        for item in features:
            if not await runtime.services.settings.feature_enabled(chat.id, item):
                return False
        return True
    except Exception:
        logger.exception("could not read %s setting", features)
        return False


async def _send_media_chunks(bot, chat_id: int, medias: list, reply_to: int | None) -> None:
    """Send every media-group chunk concurrently (bounded by MEDIA_SEND_WORKERS)."""
    chunks = [medias[i:i + MEDIA_CHUNK_SIZE] for i in range(0, len(medias), MEDIA_CHUNK_SIZE)]
    if not chunks:
        return
    sem = asyncio.Semaphore(MEDIA_SEND_WORKERS)

    # Telegram downloads remote URLs server-side before answering; the default 5 s
    # read timeout is far too short and a retry after a timeout duplicates the album.
    call_kwargs = {"read_timeout": 120, "write_timeout": 120}

    async def _send(chunk: list) -> None:
        async with sem:
            try:
                await bot.send_media_group(
                    chat_id, media=chunk, reply_to_message_id=reply_to, **call_kwargs
                )
            except RetryAfter as exc:
                await asyncio.sleep(float(exc.retry_after))
                await bot.send_media_group(
                    chat_id, media=chunk, reply_to_message_id=reply_to, **call_kwargs
                )
            except TimedOut:
                # The request may already have been accepted server-side; never retry here.
                logger.warning("send_media_group timed out; skipping retry to avoid duplicate media")

    await asyncio.gather(*(_send(chunk) for chunk in chunks))


def _to_input_media(items: list[dict]) -> list:
    medias = []
    for item in items:
        if item["kind"] == "photo":
            medias.append(
                InputMediaPhoto(media=item["url"], caption=item["caption"], parse_mode="Markdown")
            )
        else:
            # PTB v22 ``thumbnail`` must be a FileInput; remote URLs are left to Telegram.
            medias.append(
                InputMediaVideo(media=item["url"], caption=item["caption"], parse_mode="Markdown")
            )
    return medias


async def _extract_video_thumb(video_path: Path, out_dir: Path) -> Path | None:
    """Grab a frame with ffmpeg when the API payload has no thumbnail."""
    from timerbot.infrastructure.integrations import youtube

    ffmpeg = youtube.ffmpeg_location()
    if not ffmpeg:
        return None
    out = out_dir / f"{video_path.stem}.thumb.jpg"
    try:
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-y", "-ss", "1", "-i", str(video_path),
            "-frames:v", "1", "-vf", "scale=320:-2", str(out),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=30)
    except Exception:
        return None
    if out.exists() and out.stat().st_size > 0:
        return out
    return None


async def _resend_downloaded(
    bot, chat_id: int, items: list[dict], reply_to: int | None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Fallback when Telegram cannot fetch remote URLs: upload downloaded files.

    Files (and video thumbnails) are fetched concurrently (MEDIA_SEND_WORKERS).
    """
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        sem = asyncio.Semaphore(MEDIA_SEND_WORKERS)

        async def _fetch(item: dict):
            async with sem:
                result = await download_media(temp_path, item["url"], client)
                if not result.success or result.path is None:
                    return None
                thumb_path = None
                if item["kind"] != "photo" and item.get("thumb"):
                    thumb_result = await download_media(temp_path, item["thumb"], client)
                    if thumb_result.success and thumb_result.path is not None:
                        thumb_path = thumb_result.path
                if item["kind"] != "photo" and thumb_path is None:
                    thumb_path = await _extract_video_thumb(result.path, temp_path)
                return result.path, thumb_path

        fetched = await asyncio.gather(*(_fetch(item) for item in items))
        handles: list = []
        medias: list = []
        try:
            for item, pair in zip(items, fetched):
                if pair is None:
                    continue
                path, thumb_path = pair
                handle = await asyncio.to_thread(path.open, "rb")
                handles.append(handle)
                if item["kind"] == "photo":
                    medias.append(
                        InputMediaPhoto(media=handle, caption=item["caption"], parse_mode="Markdown")
                    )
                else:
                    kwargs = {}
                    if thumb_path is not None:
                        thumb_handle = await asyncio.to_thread(thumb_path.open, "rb")
                        handles.append(thumb_handle)
                        kwargs["thumbnail"] = thumb_handle
                    medias.append(
                        InputMediaVideo(media=handle, caption=item["caption"],
                                        parse_mode="Markdown", **kwargs)
                    )
            if not medias:
                return False
            try:
                await _send_media_chunks(bot, chat_id, medias, reply_to)
            except Exception:
                logger.exception("Failed to send downloaded media")
                return False
            return True
        finally:
            for handle in handles:
                await asyncio.to_thread(handle.close)


async def _send_rich_downloaded(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    items: list[dict],
    html: str,
    reply_to: int | None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Rich caption retry: download the media locally and upload via attach://.

    Telegram rejects remote URLs it cannot fetch (hotlink protection, expired
    signed URLs); uploading the bytes keeps the rich caption instead of falling
    back to the old plain caption.
    """
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        sem = asyncio.Semaphore(MEDIA_SEND_WORKERS)

        async def _fetch(item: dict):
            async with sem:
                result = await download_media(temp_path, item["url"], client)
                if not result.success or result.path is None:
                    return None
                thumb_path = None
                if item["kind"] != "photo" and item.get("thumb"):
                    thumb_result = await download_media(temp_path, item["thumb"], client)
                    if thumb_result.success and thumb_result.path is not None:
                        thumb_path = thumb_result.path
                if item["kind"] != "photo" and thumb_path is None:
                    thumb_path = await _extract_video_thumb(result.path, temp_path)
                return result.path, thumb_path

        fetched = await asyncio.gather(*(_fetch(item) for item in items))
        rich_items = []
        for item, pair in zip(items, fetched):
            if pair is None:
                continue
            path, thumb_path = pair
            entry = {"kind": item["kind"], "path": path, "filename": path.name}
            if thumb_path is not None:
                entry["thumb_path"] = thumb_path
            if item.get("duration"):
                entry["duration"] = item["duration"]
            rich_items.append(entry)
        if not rich_items:
            return False
        ok, _detail = await send_rich_media(
            context, chat_id, html=html, items=rich_items, reply_to_message_id=reply_to
        )
        return ok


async def _edit_status(status_msg, text: str) -> None:
    """Edit the processing placeholder in place (falls back to nothing on failure)."""
    if status_msg is None:
        return
    try:
        await status_msg.edit_text(text)
    except Exception:
        pass


async def _delete_status(status_msg) -> None:
    """Remove the processing placeholder once the media is out."""
    if status_msg is None:
        return
    try:
        await status_msg.delete()
    except Exception:
        pass


_PLATFORM_NAMES = {
    "api/ig": "instagram",
    "api/tiktok": "tiktok",
    "api/fb": "facebook",
    "api/twit": "twitter",
    "api/thread": "threads",
    "api/reddit": "reddit",
    "api/capcut": "capcut",
}


def build_rich_caption(
    link: str,
    text: str | None,
    username: str | None = None,
    fullname: str | None = None,
    platform: str | None = None,
) -> str:
    """Rich HTML caption: hyperlinked author + expandable blockquote body."""
    from html import escape as _html_escape

    href = _html_escape(link, quote=True)
    if username:
        label = f"@{username}" + (f" on {platform}" if platform else "")
        author = f'<a href="{href}">{_html_escape(label)}</a>'
        if (
            fullname
            and str(fullname).strip()
            and str(fullname).strip().lower() != str(username).strip().lower()
        ):
            author += f" ({_html_escape(str(fullname).strip())})"
    else:
        author = f'<a href="{href}">{_html_escape(link)}</a>'
    body = (text or "").strip()
    if not body:
        return author
    quoted = "<br>".join(_html_escape(line) for line in body.split("\n"))
    return f"{author}\n\n<blockquote expandable>{quoted}</blockquote>"


async def cm(update: Update, context: ContextTypes.DEFAULT_TYPE, *,
             delete_source: bool = True) -> None:
    """``/cm`` — download media from a social-media link in the message."""
    runtime = get_runtime(context)
    settings = runtime.settings
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    # Detect the URL first, then delete the source message and talk to the chat
    # directly (replying to a deleted message fails on Telegram).
    url = _first_url(message)
    reply_target = message.message_id
    if message.reply_to_message is not None:
        # ``/cm`` as a reply: take the link from the replied-to message and answer there.
        reply_target = message.reply_to_message.message_id
        if not url:
            url = _first_url(message.reply_to_message)
    if not await _legacy_command_allowed(update, context, _features_for_url(url)):
        return
    if delete_source:
        await _delete_source_message(message)
        if reply_target == message.message_id:
            reply_target = None

    async def _reply(text: str, **kwargs):
        if delete_source:
            # source message is gone: send to the chat without quoting it
            return await message.reply_text(text, do_quote=False, **kwargs)
        return await message.reply_text(text, **kwargs)

    if not url:
        await _reply("pakai: /cm <link sosmed> (Instagram/TikTok/Facebook/Twitter/Reddit)")
        return
    parsed = urlparse(url)
    sosmed = detect_social_endpoint(parsed.hostname)
    if sosmed is None:
        await _reply("link sosmed tidak dikenali (Instagram/TikTok/Facebook/Twitter/Reddit)")
        return
    base = settings.api_socmed_base
    if not base:
        logger.error("API_SOCMED environment variable not set")
        await _reply(
            "api socmed tidak terdeteksi, ketik `export API_SOCMED=url`, di terminal anda untuk export api nya",
            parse_mode="Markdown",
        )
        return
    status_msg = await _reply("⏳ processing...", reply_to_message_id=reply_target)

    link = f"{base.rstrip('/')}/{sosmed}?url={quote(url, safe='')}"
    headers = {}
    if settings.api_socmed_token:
        headers["x-api-token"] = settings.api_socmed_token
    try:
        response = await runtime.integrations.legacy.client.get(link, headers=headers, timeout=60.0)
        payload = response.json()
    except Exception as exc:
        logger.error("API request failed: %s", exc)
        await _edit_status(status_msg, f"❌ API request failed: {exc}")
        return
    if not payload.get("success"):
        error_msg = payload.get("msg") or "gagal"
        logger.error("API request failed with message: %s", error_msg)
        await _edit_status(status_msg, error_msg)
        return

    caption_text = payload.get("caption") or payload.get("title") or ""
    caption = build_caption(
        strip_query(url),
        caption_text,
        username=payload.get("username"),
        fullname=payload.get("fullname"),
    )
    items = parse_media_items(sosmed, payload, caption)
    if not items:
        fallback = payload.get("caption") or payload.get("text")
        await _edit_status(status_msg, fallback or "media tidak ditemukan")
        return
    medias = _to_input_media(items)
    sent_rich = False
    caption_html = build_rich_caption(
        strip_query(url),
        caption_text,
        username=payload.get("username"),
        fullname=payload.get("fullname"),
        platform=_PLATFORM_NAMES.get(sosmed or "", (sosmed or "").split("/")[-1]),
    )
    if items:
        try:
            sent_rich, _detail = await send_rich_media(
                context,
                chat.id,
                html=caption_html,
                items=[
                    {
                        "kind": item["kind"],
                        "url": item["url"],
                        **({"thumb_url": item["thumb"]} if item.get("thumb") else {}),
                        **({"duration": item["duration"]} if item.get("duration") else {}),
                    }
                    for item in items
                ],
                reply_to_message_id=reply_target,
            )
        except Exception:
            logger.exception("rich caption send failed")
        if not sent_rich:
            try:
                sent_rich = await _send_rich_downloaded(
                    context, chat.id, items, caption_html, reply_target,
                    runtime.integrations.legacy.client,
                )
            except Exception:
                logger.exception("rich caption upload retry failed")
    if not sent_rich:
        try:
            await _send_media_chunks(context.bot, chat.id, medias, reply_target)
        except BadRequest:
            if not await _resend_downloaded(
                context.bot, chat.id, items, reply_target, runtime.integrations.legacy.client
            ):
                await _edit_status(status_msg, "❌ gagal mengirim media")
                return
        except Exception as exc:
            logger.exception("Failed to send media")
            await _edit_status(status_msg, f"Failed to send media: {exc}")
            return
    await _delete_status(status_msg)

    if sosmed == "api/tiktok" and not payload.get("video") and payload.get("music"):
        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                output = Path(temp_dir) / f"tiktok_merged_{message.message_id}.mp4"
                await create_slideshow(
                    Path(temp_dir), [item["url"] for item in items], payload["music"][0], output,
                    client=runtime.integrations.legacy.client,
                )
                handle = await asyncio.to_thread(output.open, "rb")
                try:
                    await context.bot.send_video(
                        chat_id=chat.id, video=handle, caption=strip_query(url),
                        reply_to_message_id=reply_target,
                    )
                finally:
                    await asyncio.to_thread(handle.close)
        except Exception:
            logger.exception("tiktok slideshow failed")



async def autodl(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Auto-download links dropped in chat (no /cm or /cyt needed).

    Same gate as the commands: sudo users anywhere, non-sudo users in groups
    whose ``sosmed`` setting is not OFF (default ON). Messages that start with
    ``/`` are left to the normal command handlers, and bot accounts are ignored.
    """
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    if getattr(user, "is_bot", False):
        return
    text = message.text or message.caption or ""
    if text.lstrip().startswith("/"):
        return
    url = next(
        (
            item for item in _all_urls(message)
            if _is_youtube(item) or detect_social_endpoint(urlparse(item).hostname)
        ),
        None,
    )
    if not url:
        return
    if not await _legacy_command_allowed(update, context, _features_for_url(url)):
        return
    # Bare "[url]" messages are removed; "args [url]" / "[url] args" stay.
    rest = text.replace(url, "", 1).strip()
    bare_url = not rest and len(_all_urls(message)) == 1
    logger.info("autodl chat=%s user=%s url=%s delete=%s", chat.id, user.id, url, bare_url)
    if _is_youtube(url):
        await cyt(update, context, delete_source=bare_url)
    else:
        await cm(update, context, delete_source=bare_url)


def _all_urls(message) -> list[str]:
    """Every URL in the message text plus text-link entity URLs."""
    text = message.text or message.caption or ""
    urls = re.findall(r"https?://[^\s]+", text)
    for entity in (message.entities or []):
        if entity.type == "text_link" and getattr(entity, "url", None):
            urls.append(entity.url)
    seen: list[str] = []
    for item in urls:
        if item not in seen:
            seen.append(item)
    return seen


def _is_youtube(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return "youtube.com" in host or "youtu.be" in host


def _cookies_source_url(args: list[str], message) -> str | None:
    """URL given after ``--cookies`` (first non-YouTube URL allowed here)."""
    for index, arg in enumerate(args):
        if arg == "--cookies" and index + 1 < len(args):
            candidate = args[index + 1]
            if candidate.startswith("http"):
                return candidate
    for url in _all_urls(message):
        if not _is_youtube(url):
            return url
    return None


#: Content types that mean "the URL is a page, not a downloadable cookie file".
PAGE_CONTENT_TYPES = ("text/html", "application/xhtml", "application/xml")
#: Max cookie file size accepted over HTTP (netlogs are a few MB; anything
#: bigger is not a cookie export and would waste memory).
MAX_COOKIES_BYTES = 64 * 1024 * 1024


async def _probe_cookies_url(client, url: str) -> tuple[bool, str, dict]:
    """HEAD the cookies URL to confirm it is directly downloadable.

    A streaming/share page answers 200 with ``text/html`` (or a redirect to an
    interstitial), and GETting it would parse an HTML page as "cookies" and
    report a confusing parse error. HEAD first: reject non-2xx, HTML pages,
    and anything that advertises ``Content-Disposition: attachment`` absence
    with a page-like type. Returns ``(ok, reason, headers)``.
    """
    try:
        head = await client.head(url, follow_redirects=True)
    except TypeError:  # pragma: no cover - httpx without per-call redirects
        head = await client.head(url)
    except Exception as exc:
        return False, f"HEAD gagal: {exc}", {}
    status = getattr(head, "status_code", 0)
    headers = {str(k).lower(): str(v) for k, v in (getattr(head, "headers", {}) or {}).items()}
    if status == 405:  # method not allowed: try a ranged GET below
        return True, "", headers
    if status >= 400:
        return False, f"HTTP {status} (bukan file yang bisa diunduh)", headers
    content_type = headers.get("content-type", "").split(";")[0].strip().lower()
    disposition = headers.get("content-disposition", "").lower()
    if content_type in PAGE_CONTENT_TYPES and "attachment" not in disposition:
        return False, (
            f"URL mengembalikan halaman ({content_type}), bukan file cookies. "
            "Pakai link direct/download atau upload file-nya."
        ), headers
    length = headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_COOKIES_BYTES:
        return False, f"file terlalu besar ({int(length)} byte)", headers
    return True, "", headers


async def _fetch_cookies_bytes(context, message, args) -> tuple[bytes | None, str]:
    """Read an uploaded (reply) cookie file or download a cookies URL."""
    reply = getattr(message, "reply_to_message", None)
    document = getattr(reply, "document", None) if reply is not None else None
    if document is not None:
        try:
            file = await context.bot.get_file(document.file_id)
            data = bytes(await file.download_as_bytearray())
            return data, document.file_name or "cookies.txt"
        except Exception as exc:
            logger.warning("/cyt cookies download failed: %s", exc)
            return None, f"gagal mengambil file: {exc}"
    url = _cookies_source_url(args, message)
    if url:
        client = get_runtime(context).integrations.legacy.client
        ok, reason, _headers = await _probe_cookies_url(client, url)
        if not ok:
            logger.warning("/cyt cookies url rejected url=%s reason=%s", url, reason)
            return None, reason
        try:
            response = await client.get(url)
            status = getattr(response, "status_code", 200)
            if status != 200:
                return None, f"HTTP {status}"
            content = response.content
            if len(content) > MAX_COOKIES_BYTES:
                return None, f"file terlalu besar ({len(content)} byte)"
            name = urlparse(url).path.rsplit("/", 1)[-1] or "cookies.txt"
            return content, name
        except Exception as exc:
            logger.warning("/cyt cookies fetch failed: %s", exc)
            return None, f"gagal mengunduh: {exc}"
    return None, (
        "kirim `/cyt --cookies <url>` atau reply ke file cookies (.txt/.json) "
        "atau `chrome-net-export-log.json`"
    )


async def _store_cookies(update, context, args, *, deleted: bool = False) -> bool:
    """Handle ``/cyt --cookies``: parse the upload, save it, replace the old one.

    Returns ``True`` when cookies were stored, ``False`` when the command was
    only about cookies (report already sent). The handler continues to a video
    download when the same message also carries a YouTube link.
    """
    from timerbot.infrastructure.integrations import youtube_cookies

    runtime = get_runtime(context)
    message = update.effective_message
    if message is None:
        return False
    from timerbot.infrastructure.telegram.rich import send_rich

    status = await message.reply_text("⏳ Memproses cookies...", do_quote=not deleted)
    data, name_or_error = await _fetch_cookies_bytes(context, message, args)
    if data is None:
        await _edit_status_text(context, status, f"❌ Cookies gagal: {name_or_error}")
        return False
    cookies = await asyncio.to_thread(
        youtube_cookies.parse_cookies, data, name_or_error
    )
    if not cookies:
        await _edit_status_text(
            context, status,
            "❌ Cookies gagal: tidak ada cookie yang parseable (butuh Netscape .txt, "
            "JSON, atau Chrome net-export log)",
        )
        return False
    await _edit_status_text(
        context, status,
        f"⏳ Memvalidasi cookies ({len(cookies)} cookie) ke YouTube...",
    )
    account = await youtube_cookies.probe_account(
        cookies=youtube_cookies.cookies_to_dict(cookies)
    )
    logger.info(
        "/cyt cookies probe logged_in=%s account=%s status=%s error=%s",
        account.logged_in, account.account_name, account.http_status, account.error,
    )
    if not account.ok:
        # Validation happens BEFORE writing: the previous working session file
        # and DB pointer are untouched, and no junk file is created.
        detail = account.error or (
            f"tidak login (LOGGED_IN false, HTTP {account.http_status})"
        )
        text = (
            "❌ **Cookies invalid** — tidak dipakai\n\n"
            f"Alasan: {detail}\n"
            "Sesi lama (kalau ada) tidak diubah."
        )
        ok, _detail = await send_rich(context, message.chat.id, markdown=text)
        if not ok:
            await _edit_status_text(context, status, text)
        return False
    result = await asyncio.to_thread(
        youtube_cookies.write_cookies, cookies, base_dir=runtime.settings.base_dir
    )
    if not result.ok or result.path is None:
        await _edit_status_text(context, status, f"❌ Cookies gagal: {result.error}")
        return False
    previous = await runtime.bot_config.get_youtube_cookies()
    removed = youtube_cookies.replace_cookies(previous, result.path)
    await runtime.bot_config.set_youtube_cookies(str(result.path))
    logger.info(
        "/cyt cookies saved path=%s count=%s replaced=%s removed=%s account=%s",
        result.path, result.count, result.replaced, removed, account.account_name,
    )
    lines = [
        "✅ **Cookies YouTube valid & disimpan**",
        "",
        f"📄 `{result.path}`",
        f"🍪 `{result.count}` cookie (Netscape format)",
    ]
    if account.account_name:
        lines.append(f"👤 Akun: `{account.account_name}`")
    if account.channel_title and account.channel_title != account.account_name:
        lines.append(f"📺 Channel: `{account.channel_title}`")
    if removed:
        lines.append(f"🧹 File lama dihapus: `{removed}`")
    elif previous and previous != str(result.path):
        lines.append(f"ℹ️ Path lama di DB: `{previous}` (tidak ada di disk)")
    text = "\n".join(lines)
    ok, _detail = await send_rich(context, message.chat.id, markdown=text)
    if not ok:
        await _edit_status_text(context, status, text)
    else:
        try:
            await status.delete()
        except Exception:
            pass
    return True


async def _ensure_runtime(context, status) -> None:
    """Install a JS runtime (deno) when the server has none.

    ``Requested format is not available`` with valid cookies means yt-dlp has
    no JS runtime for YouTube's challenge. When the search comes up empty this
    downloads deno once and edits the status to say so.
    """
    from timerbot.infrastructure.integrations import youtube

    if youtube.js_runtime() is not None:
        return True
    runtime = get_runtime(context)
    base_dir = runtime.settings.base_dir
    target = Path(base_dir) / youtube.DENO_STORE_DIR / youtube.DENO_BINARY
    await _edit_status_text(
        context, status,
        f"⏳ Tidak ada JS runtime (node/deno) — mengunduh deno ke `{target}`...",
    )
    installed = await asyncio.to_thread(youtube.ensure_js_runtime, base_dir)
    logger.info(
        "/cyt js runtime bootstrap installed=%s target=%s error=%s",
        installed, target, youtube.LAST_INSTALL_ERROR or "-",
    )
    if installed is None:
        detail = youtube.LAST_INSTALL_ERROR or "unduhan gagal"
        tb = youtube.LAST_INSTALL_TRACEBACK
        logger.warning("/cyt js runtime install traceback:\n%s", tb or "(none)")
        text = (
            f"❌ Gagal menyiapkan JS runtime: {detail}\n"
            f"Target: `{target}`\n"
            "Coba `/cyt` lagi, atau periksa akses GitHub dari server."
        )
        if tb:
            text += f"\n\n```\n{tb[-1500:].strip()}\n```"
        await _edit_status_text(context, status, text)
        return False
    return True


async def _ensure_ffmpeg(context, status) -> None:
    """Download a static ffmpeg when missing (needed to merge video+audio).

    Without ffmpeg yt-dlp writes ``.fNNN`` fragments only and no final file.
    """
    from timerbot.infrastructure.integrations import youtube

    if youtube.ffmpeg_location():
        return
    runtime = get_runtime(context)
    base_dir = runtime.settings.base_dir
    target = Path(base_dir) / youtube.FFMPEG_STORE_DIR / youtube.FFMPEG_BINARY
    await _edit_status_text(
        context, status,
        f"⏳ ffmpeg belum ada (perlu untuk merge video+audio) — "
        f"mengunduh ffmpeg statis ke `{target}`...",
    )
    installed = await asyncio.to_thread(youtube.ensure_ffmpeg, base_dir)
    logger.info("/cyt ffmpeg bootstrap installed=%s", installed)
    if installed is None:
        await _edit_status_text(
            context, status,
            "❌ Gagal menyiapkan ffmpeg: unduhan gagal.\n"
            f"Target: `{target}`\n"
            "Video bisa diunduh tanpa merge, tapi hasilnya tanpa suara — "
            "pasang ffmpeg atau ulangi `/cyt`.",
        )


async def _ensure_ytdlp(context, status) -> None:
    """Install the standalone yt-dlp binary when the Python module is unusable.

    yt-dlp >= 2026.10.26 needs Python >= 3.11; a bot on Python 3.10 is stuck
    on 2026.10.21, a build that cannot list a single YouTube format. In that
    case the official self-contained ``yt-dlp_linux`` is downloaded once to
    ``<base_dir>/storage/yt-dlp`` and used for every subsequent download.
    """
    from timerbot.infrastructure.integrations import youtube

    if youtube.python_ytdlp_usable():
        return
    if youtube.ytdlp_binary():
        return
    runtime = get_runtime(context)
    version = youtube.ytdlp_version() or "tidak ada"
    await _edit_status_text(
        context, status,
        f"⏳ yt-dlp {version} tidak bisa dipakai di Python ini "
        "(butuh >= 2026.11.23 / Python 3.11) — mengunduh yt-dlp_linux sekali...",
    )
    installed = await asyncio.to_thread(
        youtube.ensure_ytdlp_binary, runtime.settings.base_dir
    )
    logger.info("/cyt yt-dlp binary bootstrap installed=%s", installed)


class _LiveStatus:
    """Edits a Telegram status message at most once per interval.

    yt-dlp emits dozens of progress samples per second; Telegram rate-limits
    edits (and each edit is an HTTP round-trip), so samples are coalesced and
    the newest text is flushed at ``interval`` seconds — or immediately when
    ``force`` is set (title change, phase change).

    ``progress_at`` records when a real progress sample last arrived so the
    idle ticker never overwrites a live percentage bar with a bare timer.
    """

    def __init__(self, context, status, interval: float = 1.5) -> None:
        self.context = context
        self.status = status
        self.interval = interval
        self._last_edit = 0.0
        self._last_text = ""
        self._pending: str | None = None
        self._task: asyncio.Task | None = None
        self._timer: asyncio.TimerHandle | None = None
        self.progress_at = 0.0
        # Progress callbacks arrive from the ``asyncio.to_thread`` worker, so
        # the flush must be scheduled thread-safely on the bot's loop.
        try:
            self._loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            self._loop = None

    def update(self, text: str, *, force: bool = False, progress: bool = False) -> None:
        """Queue ``text``; flush now when due, else schedule a trailing flush.

        Safe from the worker thread: the actual edit is scheduled on the loop.
        A sample that arrives inside the throttle window used to be dropped
        (the download loop emits everything in a burst, so only the first
        status ever landed and the message stayed at "0.0%"). Now the newest
        text is flushed when the window closes (trailing edge).
        ``progress=True`` marks a real download/upload sample (not the idle
        elapsed ticker), so the ticker knows the bar is up to date.
        """
        if progress:
            self.progress_at = time.monotonic()
        if text == self._last_text and not force:
            return
        self._pending = text
        loop = self._loop
        if loop is None:
            return
        now = time.monotonic()
        wait = 0.0 if force else (self.interval - (now - self._last_edit))
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is not loop:
            # Called from the thread pool: hand the work to the loop.
            try:
                loop.call_soon_threadsafe(lambda: self._schedule(wait))
            except RuntimeError:  # loop closed (bot shutting down)
                pass
            return
        self._schedule(wait)

    def _schedule(self, wait: float) -> None:
        """Flush now when ``wait <= 0``; otherwise arm one trailing timer."""
        if wait <= 0:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._task = asyncio.create_task(self._flush())
            return
        if self._timer is not None:
            # A trailing flush is already armed; it will read the newest text.
            return
        self._timer = self._loop.call_later(wait, self._fire_timer)

    def _fire_timer(self) -> None:
        self._timer = None
        self._task = asyncio.create_task(self._flush())

    async def _flush(self) -> None:
        text = self._pending
        if text is None:
            return
        self._pending = None
        if text == self._last_text:
            return
        self._last_text = text
        self._last_edit = time.monotonic()
        await _edit_status_text(self.context, self.status, text)

    def cancel(self) -> None:
        """Drop any pending timer/task so no edit lands after the message is gone."""
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
        self._pending = None

    async def flush(self, text: str | None = None) -> None:
        """Apply the final text right away (cancels a pending timer flush)."""
        if text is not None:
            self._pending = text
        self.cancel()
        if text is not None:
            self._pending = text
        await self._flush()


async def _tick_status(live: "_LiveStatus", started: float, label: str) -> None:
    """Keep an elapsed-time line moving while a slow phase has no samples.

    Only ticks while no real progress sample arrived recently: a timer-only
    text used to overwrite the download bar (percent/speed/ETA) every 5 s,
    which is why the chat showed "⏱ 10 dtk berjalan..." instead of progress.
    """
    from timerbot.infrastructure.integrations import youtube as _yt

    try:
        while True:
            await asyncio.sleep(5)
            if time.monotonic() - live.progress_at < 10:
                continue
            live.update(
                _yt.render_download_status(label, None, elapsed=time.monotonic() - started)
            )
    except asyncio.CancelledError:
        return


async def _edit_status_text(context, status, text: str) -> None:
    """Edit the status message; fall back to another edit call, never to a new message.

    A "message is not modified" error means the text is already on screen —
    that is success, not a failure. Treating it as one made the fallback send
    a *new* message with the stale pending text (0.0% right after 100%), and
    every edit failure produced an extra status bubble.
    """
    try:
        await status.edit_text(text)
        return
    except Exception as exc:
        if "not modified" in str(exc).lower():
            return
    try:
        await context.bot.edit_message_text(
            chat_id=status.chat.id, message_id=status.message_id, text=text
        )
    except Exception as exc:
        if "not modified" in str(exc).lower():
            return
        logger.debug("status edit failed: %s", exc)


async def _stored_cookies(runtime) -> str | None:
    """Absolute path of the stored cookies file, when it still exists."""
    try:
        path = await runtime.bot_config.get_youtube_cookies()
    except Exception:  # pragma: no cover - DB not ready in odd harnesses
        return None
    if not path:
        return None
    if not Path(path).is_file():
        logger.warning("/cyt: stored cookies path missing on disk: %s", path)
        return None
    return path


async def cyt(update: Update, context: ContextTypes.DEFAULT_TYPE, *,
              delete_source: bool = True) -> None:
    """``/cyt`` — download a YouTube video and show the metadata card.

    The card matches the reference layout: video with a metadata caption
    (title, channel, uploaded, duration, views, format, size), thumbnail, and
    an inline keyboard offering audio formats (MP3/AAC/FLAC/WAV/OPUS/OGG),
    video resolutions (144p-1080p) and a "Watch on YouTube" link.

    ``/cyt --cookies <url>`` or a reply to a cookies file stores that file as
    the bot's YouTube session (``youtube_cookies.txt`` in the project dir, path
    kept in the ``bot_config`` table). A new upload replaces the old file.
    """
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None:
        return
    if not await _legacy_command_allowed(update, context, "youtube"):
        return
    args = list(context.args or [])
    audio_format = _cyt_audio_format(args)
    max_height = _cyt_video_height(args)
    url = _first_url(message)
    if not url:
        url = next((item for item in _all_urls(message) if _is_youtube(item)), None)
    # Delete the triggering message first, then talk to the chat directly
    # (replying to a deleted message fails on Telegram).
    if delete_source:
        await _delete_source_message(message)

    async def _reply(text: str, **kwargs):
        if delete_source:
            # source message is gone: send to the chat without quoting it
            return await message.reply_text(text, do_quote=False, **kwargs)
        return await message.reply_text(text, **kwargs)

    if "--cookies" in args:
        stored = await _store_cookies(update, context, args, deleted=delete_source)
        if not stored:
            return
        # fall through: a YouTube link in the same command downloads right away
        if not any(_is_youtube(item) for item in _all_urls(message)):
            return
    if not url:
        await _reply(
            "**Pakai:**\n"
            "`/cyt <url youtube>` — unduh video\n"
            "`/cyt <url> --video 1080` — pilih resolusi (144-1080)\n"
            "`/cyt <url> --audio [mp3|aac|flac|wav|opus|ogg]` — unduh audio (default opus)\n"
            "`/cyt --cookies <url>` — simpan cookies\n"
            "`/cyt --cookies` (reply ke file cookies)",
            parse_mode="Markdown",
        )
        return
    if not _is_youtube(url):
        await _reply("link bukan YouTube — pakai `/cyt <url youtube>`", parse_mode="Markdown")
        return
    user_id = _user_id(update)
    lock_key = ("cmd", message.chat.id, user_id, url)
    lock = _yt_lock(lock_key)
    if lock.locked():
        await _reply("⏳ Masih mengunduh video ini, tunggu selesai...")
        return
    try:
        async with lock:
            await _cyt_dispatch(
                update, context, runtime, message, url, user_id, audio_format, max_height,
                source_deleted=delete_source,
            )
    finally:
        _drop_yt_lock(lock_key)


def _cyt_audio_format(args: list[str]) -> str | None:
    """``--audio`` flag: optional format argument, ``opus`` when omitted."""
    formats = ("mp3", "aac", "flac", "wav", "opus", "ogg")
    for index, arg in enumerate(args):
        if arg == "--audio":
            if index + 1 < len(args) and args[index + 1].lower() in formats:
                return args[index + 1].lower()
            return "opus"
        if arg.lower().startswith("--audio="):
            fmt = arg.split("=", 1)[1].lower()
            return fmt if fmt in formats else "opus"
    return None


async def _await_with_idle_timeout(awaitable, last_activity: list[float], timeout: float,
                                     poll: float = 2.0):
    """Await ``awaitable``; raise TimeoutError only after ``timeout`` s without activity.

    ``last_activity`` is a one-element list holding the monotonic timestamp of the
    last progress sample (updated by the yt-dlp progress hook from its worker
    thread). A download that keeps moving never times out, however long it runs.
    """
    task = asyncio.ensure_future(awaitable)
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=poll)
            if done:
                return task.result()
            if time.monotonic() - last_activity[0] > timeout:
                task.cancel()
                raise asyncio.TimeoutError
    finally:
        if not task.done():
            task.cancel()


def _cyt_video_height(args: list[str]) -> int | None:
    """``--video <height>`` flag (144-2160); ``None`` when absent or invalid."""
    for index, arg in enumerate(args):
        value = None
        if arg == "--video" and index + 1 < len(args):
            value = args[index + 1]
        elif arg.lower().startswith("--video="):
            value = arg.split("=", 1)[1]
        if value is None:
            continue
        try:
            height = int(value)
        except ValueError:
            return None
        return height if 144 <= height <= 2160 else None
    return None


async def _cyt_dispatch(update, context, runtime, message, url: str, user_id: int | None,
                        audio_format: str | None = None, max_height: int | None = None,
                        source_deleted: bool = False) -> None:
    """Run the qiospay attempt then fall back to yt-dlp for one /cyt call."""
    logger.info("/cyt start url=%s chat=%s user=%s", url, message.chat.id, user_id)
    settings = runtime.settings
    api_key = settings.youtube_api_key
    reply_to = None if source_deleted else message.message_id
    if api_key:
        api_url = f"https://qiospay.site/download/ytdl?apikey={api_key}&url={url}"
        try:
            hasil = (await runtime.integrations.legacy.client.get(api_url)).json()
            result = hasil.get("result")
            if result:
                if hasil.get("status"):
                    await context.bot.send_video(
                        chat_id=message.chat.id, video=result["video"],
                        caption=result.get("title"),
                        reply_to_message_id=reply_to,
                    )
                else:
                    await message.reply_text(f"{result}", do_quote=not source_deleted)
                return
        except Exception:
            # qiospay.site is NXDOMAIN since 2025: fall through to yt-dlp.
            logger.info("qiospay ytdl unavailable, falling back to yt-dlp")
    await _ytdlp_download(
        update, context, url, audio_format=audio_format, max_height=max_height,
        source_deleted=source_deleted,
    )


def _user_id(update: Update) -> int | None:
    user = getattr(update, "effective_user", None)
    return getattr(user, "id", None)


async def _ytdlp_download(update: Update, context: ContextTypes.DEFAULT_TYPE, url: str,
                          audio_format: str | None = None, max_height: int | None = None,
                          source_deleted: bool = False) -> None:
    """Download a YouTube video (or audio with ``--audio``) and send the card."""
    from timerbot.infrastructure.integrations import youtube

    message = update.effective_message
    user = update.effective_user
    if message is None:
        return
    label = audio_format.upper() if audio_format else (f"{max_height}p" if max_height else "video")
    status = await message.reply_text(
        f"⏳ Mengunduh {label.lower()}...", do_quote=not source_deleted
    )
    from timerbot.infrastructure.integrations import youtube_cookies

    if not await _ensure_runtime(context, status):
        return
    await _ensure_ytdlp(context, status)
    await _ensure_ffmpeg(context, status)
    if not youtube.available() and not youtube.ytdlp_binary():
        logger.warning("/cyt: yt-dlp is not installed")
        await _edit_status_text(
            context, status,
            "yt-dlp belum terpasang. Jalankan `/bash pip install yt-dlp` di server bot.",
        )
        return
    runtime = get_runtime(context)
    stored_cookies = await _stored_cookies(runtime)
    limit = youtube.upload_limit(runtime.settings.bot_api_url)
    logger.info(
        "/cyt runtime=%s cookies=%s yt_dlp=%s backend=%s limit=%d",
        youtube.js_runtime(), bool(stored_cookies), youtube.ytdlp_version(),
        "binary" if youtube.use_binary() else "python", limit,
    )
    with tempfile.TemporaryDirectory() as temp_dir:
        out_dir = Path(temp_dir)
        temp_cookies: Path | None = None
        if stored_cookies:
            # yt-dlp rewrites the file it is given: hand it a throwaway copy.
            temp_cookies = await asyncio.to_thread(
                youtube_cookies.read_for_use, Path(stored_cookies)
            )
        cookie_arg = str(temp_cookies) if temp_cookies else None
        live = _LiveStatus(context, status)
        started = time.monotonic()
        last_activity = [started]
        timeout_tick = asyncio.create_task(_tick_status(live, started, label))

        def _on_progress(sample) -> None:
            last_activity[0] = time.monotonic()
            live.update(
                youtube.render_download_status(
                    label, sample, title=info.title or sample.title,
                    elapsed=time.monotonic() - started,
                ),
                progress=not sample.status.startswith("stage:"),
            )

        try:
            info = await asyncio.wait_for(
                asyncio.to_thread(youtube.probe_sync, url, cookies=cookie_arg),
                timeout=YTDLP_PROBE_TIMEOUT_SECONDS,
            )
            last_activity[0] = time.monotonic()
            if info.title:
                live.update(
                    youtube.render_download_status(label, None, title=info.title),
                    force=True,
                )
            download = await _await_with_idle_timeout(
                asyncio.to_thread(
                    youtube.download_sync, url, out_dir=out_dir, cookies=cookie_arg,
                    max_filesize=limit,
                    max_height=max_height or youtube.DEFAULT_MAX_HEIGHT,
                    audio_only=bool(audio_format),
                    audio_format=audio_format or "opus",
                    on_progress=_on_progress,
                ),
                last_activity, YTDLP_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            logger.warning("/cyt stuck url=%s (no progress %.0fs)", url, YTDLP_TIMEOUT_SECONDS)
            await live.flush(
                f"❌ Timeout: tidak ada progress selama {int(YTDLP_TIMEOUT_SECONDS)} detik"
            )
            return
        except Exception as exc:  # yt-dlp/youtube must never raise, but guard anyway
            tb = traceback.format_exc()
            globals()["LAST_FAILURE_TRACEBACK"] = tb
            logger.warning("/cyt download raised url=%s: %s\n%s", url, exc, tb)
            await status.edit_text(
                f"❌ Gagal mengunduh: {type(exc).__name__}: {exc}\n\n"
                f"```\n{tb[-1200:].strip()}\n```"
            )
            return
        finally:
            timeout_tick.cancel()
            if temp_cookies is not None:
                temp_cookies.unlink(missing_ok=True)
        if not download.ok or download.path is None:
            tb = youtube.LAST_FAILURE_TRACEBACK
            logger.warning("/cyt download failed url=%s error=%s\n%s",
                           url, download.error, tb or "(no traceback)")
            text = f"❌ Gagal mengunduh: {download.error or 'unknown'}"
            if tb:
                text += f"\n\n```\n{tb[-1200:].strip()}\n```"
            await live.flush(text)
            return
        video_id = download.video_id or info.video_id
        watch = download.webpage_url or info.webpage_url or url
        thumbnail = None
        if video_id:
            thumbnail = await asyncio.to_thread(
                youtube.thumbnail_sync, url, out_dir, video_id=video_id,
                cookies=cookie_arg,
            )
        height = _resolution_height(download.resolution)
        caption = youtube.build_caption(
            title=download.title or info.title or strip_query(url),
            channel=download.channel or info.channel,
            upload_date=download.upload_date or info.upload_date,
            duration=download.duration or info.duration,
            view_count=download.view_count if download.view_count is not None else info.view_count,
            filesize=download.filesize,
            audio_only=bool(audio_format),
            audio_format=audio_format or "",
            height=None if audio_format else height,
        )
        caption_html = youtube.build_caption_html(
            title=download.title or info.title or strip_query(url),
            channel=download.channel or info.channel,
            upload_date=download.upload_date or info.upload_date,
            duration=download.duration or info.duration,
            view_count=download.view_count if download.view_count is not None else info.view_count,
            filesize=download.filesize,
            audio_only=bool(audio_format),
            audio_format=audio_format or "",
            height=None if audio_format else height,
            url=watch or url,
        )
        markup = youtube.build_keyboard(video_id, watch, user.id if user else None) if video_id else None
        upload_started = time.monotonic()
        await live.flush(
            youtube.render_upload_status(label, 0, download.filesize, title=download.title)
        )
        await _send_youtube_media(
            context, message, download.path, caption, markup, thumbnail,
            caption_html=caption_html,
            duration=download.duration, audio=bool(audio_format),
            title=download.title, performer=download.channel,
            tracker=live, label=label, reply=not source_deleted,
        )
        logger.info(
            "/cyt ok url=%s id=%s size=%s thumb=%s upload=%.1fs",
            url, video_id or "-", download.filesize, bool(thumbnail),
            time.monotonic() - upload_started,
        )
    live.cancel()
    try:
        await status.delete()
    except Exception:
        pass


def _resolution_height(resolution: str) -> int | None:
    """``854x480`` -> ``480``; ``None`` when the string has no height."""
    match = re.search(r"(\d{3,4})p?\b", str(resolution or ""))
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


class _UploadTracker:
    """File-like wrapper reporting how many bytes were read for the upload.

    PTB hands the handle to httpx, which reads it in 64 KiB chunks; wrapping
    ``read()`` gives a byte count for the live "📤 Mengunggah" status without
    relying on Bot API hooks (there are none).
    """

    def __init__(self, handle, total: int, on_sample) -> None:
        self._handle = handle
        self._total = total
        self._on_sample = on_sample
        self._sent = 0
        self._last_report = 0.0
        self.name = getattr(handle, "name", "")

    def read(self, size: int = -1):
        chunk = self._handle.read(size)
        if chunk:
            self._sent += len(chunk)
            now = time.monotonic()
            if now - self._last_report >= 0.5 or self._sent >= self._total:
                self._last_report = now
                try:
                    self._on_sample(self._sent, self._total)
                except Exception:
                    pass
        return chunk

    def __getattr__(self, name):
        return getattr(self._handle, name)


async def _send_youtube_media(
    context: ContextTypes.DEFAULT_TYPE,
    message,
    path: Path,
    caption: str,
    markup: dict | None,
    thumbnail: Path | None,
    *,
    caption_html: str | None = None,
    duration: int | None = None,
    audio: bool = False,
    title: str = "",
    performer: str = "",
    tracker: "_LiveStatus | None" = None,
    label: str = "",
    reply: bool = True,
) -> None:
    """Upload the downloaded file with the card (video or audio variant).

    ``tracker`` receives live "📤 Mengunggah" progress while the bytes stream.
    """
    from telegram import InputFile

    handle = await asyncio.to_thread(path.open, "rb")
    thumb_handle = await asyncio.to_thread(thumbnail.open, "rb") if thumbnail else None
    total = path.stat().st_size
    upload_wrapper = None
    if tracker is not None:
        def sample(sent: int, size: int, _title: str = title) -> None:
            from timerbot.infrastructure.integrations import youtube as _yt

            tracker.update(
                _yt.render_upload_status(label or "file", sent, size, title=_title),
                progress=True,
            )

        upload_wrapper = _UploadTracker(handle, total, sample)
    try:
        kwargs = {
            "chat_id": message.chat.id,
            "caption": caption,
            "parse_mode": "Markdown",
        }
        if reply:
            kwargs["reply_to_message_id"] = message.message_id
        if duration:
            kwargs["duration"] = int(duration)
        if markup:
            kwargs["reply_markup"] = _markup_object(markup)
        if thumb_handle is not None:
            kwargs["thumbnail"] = InputFile(thumb_handle, filename=thumbnail.name)
        if upload_wrapper is not None:
            # read_file_handle=False keeps PTB from reading the whole file into
            # memory on init, so httpx streams the wrapper chunk by chunk.
            kwargs["read_timeout"] = 300
            kwargs["write_timeout"] = 300
        kind = "audio" if audio else "video"
        rich_ok = False
        if caption_html:
            try:
                rich_ok, _detail = await send_rich_media(
                    context,
                    message.chat.id,
                    html=caption_html,
                    items=[
                        {
                            "kind": kind,
                            "path": path,
                            "filename": path.name,
                            **({"thumb_path": thumbnail} if thumbnail else {}),
                            **({"duration": duration} if duration else {}),
                        }
                    ],
                    reply_to_message_id=kwargs.get("reply_to_message_id"),
                    reply_markup=markup,
                )
            except Exception:
                logger.exception("rich youtube media failed")
        if not rich_ok and audio:
            kwargs["audio"] = InputFile(
                upload_wrapper or handle, filename=path.name,
                read_file_handle=upload_wrapper is None,
            )
            kwargs["title"] = title or path.stem
            if performer:
                kwargs["performer"] = performer
            await context.bot.send_audio(**kwargs)
        elif not rich_ok:
            kwargs["video"] = InputFile(
                upload_wrapper or handle, filename=path.name,
                read_file_handle=upload_wrapper is None,
            )
            kwargs["supports_streaming"] = True
            await context.bot.send_video(**kwargs)
    finally:
        await asyncio.to_thread(handle.close)
        if thumb_handle is not None:
            await asyncio.to_thread(thumb_handle.close)


def _markup_object(markup: dict):
    """Real ``InlineKeyboardMarkup`` for PTB (a JSON string is not typed)."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    rows = [
        [
            InlineKeyboardButton(
                text=button.get("text", ""),
                url=button.get("url"),
                callback_data=button.get("callback_data"),
            )
            for button in row
        ]
        for row in markup.get("inline_keyboard", [])
    ]
    return InlineKeyboardMarkup(rows)


#: Per-(chat, user) download locks for /cyt and its inline buttons.
#: An ``asyncio.Lock`` per key means a second tap awaits/drops instead of
#: starting a second concurrent download (an ``asyncio.Lock`` cannot be
#: released from another task, so the owner of the lock is the caller).
_YT_LOCKS: dict[tuple, asyncio.Lock] = {}


def _yt_lock(key: tuple) -> asyncio.Lock:
    """Return (creating if needed) the asyncio.Lock for ``key``.

    No await between the get and the set: the event loop is single-threaded,
    so a plain dict access is enough and no module-level guard lock (which
    would bind to the first event loop that contends on it) is needed.
    """
    lock = _YT_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _YT_LOCKS[key] = lock
    return lock


def _drop_yt_lock(key: tuple) -> None:
    """Remove an idle lock so the dict does not grow without bound."""
    lock = _YT_LOCKS.get(key)
    if lock is not None and not lock.locked():
        _YT_LOCKS.pop(key, None)


async def yt_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the ``yt|...`` inline buttons: fetch the chosen audio/video format.

    The keyboard belongs to the user who ran ``/cyt`` (``callback_data`` carries
    the owner id); another user gets an alert and nothing is downloaded. An
    ``asyncio.Lock`` per (chat, user, video) drops repeated taps while one
    download is running (``locked()`` → answer "masih mengunduh" and return).
    """
    from timerbot.infrastructure.integrations import youtube

    query = update.callback_query
    if query is None:
        return
    parsed = youtube.parse_callback(query.data or "")
    if parsed is None:
        await query.answer()
        return
    kind, video_id, value, owner = parsed
    from_user = getattr(query, "from_user", None)
    clicker_id = getattr(from_user, "id", None)
    if owner and str(clicker_id) != owner:
        await query.answer(
            "Tombol ini milik pemilik perintah /cyt. Jalankan /cyt sendiri.",
            show_alert=True,
        )
        return
    chat_id = getattr(getattr(query.message, "chat", None), "id", None)
    lock_key = (chat_id, clicker_id, video_id)
    lock = _yt_lock(lock_key)
    if lock.locked():
        await query.answer("Masih mengunduh, tunggu selesai...", show_alert=False)
        return
    # ``locked()`` + ``async with`` cannot be atomic on its own, but this
    # coroutine holds no await between the check and acquisition: acquiring an
    # unlocked asyncio.Lock does not suspend, so no other task can slip in.
    try:
        async with lock:
            await _yt_callback_body(update, context, query, kind, video_id, value)
    finally:
        _drop_yt_lock(lock_key)


async def _yt_callback_body(update, context, query, kind: str, video_id: str, value: str) -> None:
    """The actual download for a validated callback click."""
    from timerbot.infrastructure.integrations import youtube

    url = youtube.watch_url(video_id)
    label = value.upper() if kind == "audio" else f"{value}p"
    await query.answer(f"Mengunduh {label}...")
    message = query.message
    if message is None:
        return
    status = await context.bot.send_message(
        chat_id=message.chat.id, text=f"⏳ Mengunduh {label}...",
        reply_to_message_id=getattr(message, "message_id", None),
    )
    from timerbot.infrastructure.integrations import youtube_cookies

    # The pressed button disappears from the keyboard of the message that
    # carried it: the same format cannot be requested twice from that card.
    await _drop_button(context, message, query, youtube, kind, value)
    if not await _ensure_runtime(context, status):
        return
    await _ensure_ytdlp(context, status)
    await _ensure_ffmpeg(context, status)
    if not youtube.available() and not youtube.ytdlp_binary():
        await _edit_status_text(context, status, "yt-dlp belum terpasang")
        return
    runtime = get_runtime(context)
    stored_cookies = await _stored_cookies(runtime)
    limit = youtube.upload_limit(runtime.settings.bot_api_url)
    with tempfile.TemporaryDirectory() as temp_dir:
        out_dir = Path(temp_dir)
        temp_cookies: Path | None = None
        if stored_cookies:
            temp_cookies = await asyncio.to_thread(
                youtube_cookies.read_for_use, Path(stored_cookies)
            )
        cookie_arg = str(temp_cookies) if temp_cookies else None
        live = _LiveStatus(context, status)
        started = time.monotonic()
        last_activity = [started]
        timeout_tick = asyncio.create_task(_tick_status(live, started, label))

        def on_progress(sample) -> None:
            last_activity[0] = time.monotonic()
            live.update(
                youtube.render_download_status(
                    label, sample, title=sample.title or title_hint[0],
                    elapsed=time.monotonic() - started,
                ),
                progress=not sample.status.startswith("stage:"),
            )

        title_hint = [""]
        try:
            if kind == "audio":
                download = await _await_with_idle_timeout(
                    asyncio.to_thread(
                        youtube.download_sync, url, out_dir=out_dir,
                        audio_only=True, audio_format=value, cookies=cookie_arg,
                        max_filesize=limit, on_progress=on_progress,
                    ),
                    last_activity, YTDLP_TIMEOUT_SECONDS,
                )
            else:
                try:
                    height = int(value)
                except ValueError:
                    height = youtube.DEFAULT_MAX_HEIGHT
                download = await _await_with_idle_timeout(
                    asyncio.to_thread(
                        youtube.download_sync, url, out_dir=out_dir, max_height=height,
                        cookies=cookie_arg, max_filesize=limit, on_progress=on_progress,
                    ),
                    last_activity, YTDLP_TIMEOUT_SECONDS,
                )
            if not download.ok or download.path is None:
                tb = youtube.LAST_FAILURE_TRACEBACK
                text = f"❌ Gagal mengunduh {label}: {download.error or 'unknown'}"
                if tb:
                    text += f"\n\n```\n{tb[-1200:].strip()}\n```"
                await live.flush(text)
                return
            title_hint[0] = download.title or ""
            thumbnail = await asyncio.to_thread(
                youtube.thumbnail_sync, url, out_dir, video_id=video_id,
                cookies=cookie_arg,
            )
        except asyncio.TimeoutError:
            logger.warning("/cyt button stuck url=%s (no progress %.0fs)", url, YTDLP_TIMEOUT_SECONDS)
            await live.flush(
                f"❌ Timeout: tidak ada progress selama {int(YTDLP_TIMEOUT_SECONDS)} detik"
            )
            return
        finally:
            timeout_tick.cancel()
            if temp_cookies is not None:
                temp_cookies.unlink(missing_ok=True)
        caption = youtube.build_caption(
            title=download.title,
            channel=download.channel,
            upload_date=download.upload_date,
            duration=download.duration,
            view_count=download.view_count,
            filesize=download.filesize,
            audio_only=kind == "audio",
            audio_format=value,
            height=None if kind == "audio" else int(value),
        )
        # The keyboard on the new media message must not offer the button that
        # was just used either.
        markup = youtube.build_keyboard(
            video_id, download.webpage_url or url,
            getattr(getattr(query, "from_user", None), "id", None),
            exclude=f"{kind}|{value}",
        )
        upload_started = time.monotonic()
        await live.flush(
            youtube.render_upload_status(label, 0, download.filesize, title=download.title)
        )
        await _send_youtube_media(
            context, message, download.path, caption, markup, thumbnail,
            duration=download.duration, audio=kind == "audio",
            title=download.title, performer=download.channel,
            tracker=live, label=label,
        )
        logger.info(
            "/cyt button ok kind=%s value=%s size=%s upload=%.1fs",
            kind, value, download.filesize, time.monotonic() - upload_started,
        )
    live.cancel()
    try:
        await context.bot.delete_message(chat_id=status.chat.id, message_id=status.message_id)
    except Exception:
        pass


async def _drop_button(context, message, query, youtube, kind: str, value: str) -> None:
    """Remove the pressed ``kind|value`` button from the source message.

    Telegram has no "remove this button" call: the keyboard is rebuilt from
    ``callback_data`` left on the message and set again with
    ``edit_message_reply_markup``. Failures are ignored (message deleted,
    no permission, already edited).
    """
    try:
        markup = getattr(message, "reply_markup", None)
        rows = getattr(markup, "inline_keyboard", None) if markup is not None else None
        if not rows:
            return
        exclude = f"{kind}|{value}"
        new_rows = []
        for row in rows:
            new_row = []
            for button in row:
                data = getattr(button, "callback_data", None) or ""
                parts = data.split("|")
                if (
                    len(parts) >= 4 and parts[0] == "yt"
                    and f"{parts[1]}|{parts[3]}" == exclude
                ):
                    continue
                new_row.append(button)
            if new_row:
                new_rows.append(new_row)
        from telegram import InlineKeyboardMarkup

        await context.bot.edit_message_reply_markup(
            chat_id=message.chat.id, message_id=message.message_id,
            reply_markup=InlineKeyboardMarkup(new_rows) if new_rows else None,
        )
    except Exception as exc:
        logger.debug("drop button failed: %s", exc)


async def usmedia(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/usmedia <keyword>`` as a reply — update a stored media file id in place."""
    runtime = get_runtime(context)
    message = update.effective_message
    if message is None:
        return
    target = message.reply_to_message
    if target is None:
        await message.reply_text("reply ke media yang mau di update")
        return
    described = describe_media(target)
    if described is None:
        await message.reply_text(str(kamus("media_asing")))
        return
    media_value = described.file_id
    thumb_id, image_size = described.thumb_id, described.image_size
    keyword = " ".join(context.args or [])
    await runtime.services.media.update_by_keyword(keyword, media_value, thumb_id, image_size)
    await message.reply_text("media berhasil di simpan dengan keyword %s" % keyword)


async def umedia(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/umedia`` — resend archived media without ``image_size`` (legacy echo)."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    rows = await runtime.services.media.rows_without_image_size(runtime.settings.media_target_chat_id)
    for media_id, keyword, tipe in rows[:10]:
        try:
            await send_saved_media(context.bot, chat.id, str(tipe), str(media_id))
            await context.bot.send_message(chat.id, str(keyword))
        except Exception:
            logger.debug("umedia resend failed for %s", media_id)


async def itungin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/itungin`` as a reply to a photo — OCR the formula and solve it."""
    runtime = get_runtime(context)
    settings = runtime.settings
    message = update.effective_message
    if message is None:
        return
    reply = message.reply_to_message
    if reply is None or not reply.photo:
        await message.reply_text("cuma bisa baca gambar")
        return
    if not (settings.mathpix_app_id and settings.mathpix_app_key and settings.wolfram_app_id):
        await message.reply_text("API key MathPix/Wolfram belum diset")
        return
    try:
        file = await context.bot.get_file(reply.photo[-1].file_id)
        content = bytes(await file.download_as_bytearray())
        data_url = "data:image/jpeg;base64," + base64.b64encode(content).decode()
        client = runtime.integrations.legacy.client
        ocr = await client.post(
            "https://api.mathpix.com/v3/text",
            headers={
                "app_id": settings.mathpix_app_id,
                "app_key": settings.mathpix_app_key,
                "Content-Type": "application/json",
            },
            json={"src": data_url, "formats": ["text", "latex_styled"]},
        )
        ocr_payload = ocr.json()
        expression = ocr_payload.get("latex_styled") or ocr_payload.get("text")
        if not expression:
            await message.reply_text("males ah... rumus tidak kebaca")
            return
        await message.reply_text(expression)
        answer = await client.get(
            "https://api.wolframalpha.com/v1/result",
            params={"appid": settings.wolfram_app_id, "i": expression},
        )
        if answer.status_code == 200:
            await message.reply_text(answer.text)
        else:
            await message.reply_text("males ah...%s" % answer.status_code)
    except Exception as exc:
        await message.reply_text("males ah...%s" % exc)


__all__ = ["cm", "cyt", "itungin", "umedia", "usmedia"]
