"""Composition root: build the PTB application and run long polling."""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import importlib.metadata
import json
import logging
import os
import platform
from dataclasses import replace
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import Application, ApplicationBuilder, ContextTypes, Defaults
from telegram.request import HTTPXRequest
from telegram.helpers import escape_markdown

from timerbot import __version__
from timerbot.botapi import (
    OFFICIAL_BOT_API,
    bot_api_base,
    install_official_fallback,
    pick_bot_api,
)
from timerbot.config import Settings, load_settings
from timerbot.infrastructure.database import Database
from timerbot.infrastructure.telegram.handlers import register_handlers
from timerbot.infrastructure.telegram.jobs import register_jobs
from timerbot.infrastructure.telegram.runtime import RUNTIME_KEY, Runtime, build_runtime
from timerbot.logging_setup import setup_logging

logger = logging.getLogger(__name__)

DATABASE_KEY = "database"


def _build_requests() -> tuple[HTTPXRequest, HTTPXRequest]:
    """Tuned PTB HTTP requests: big pool, sane timeouts, HTTP/2 when h2 is installed.

    Defaults (pool 8, 5 s read/write) throttled bursts and made remote-URL media
    sends time out; these values let the 256 concurrent-update workers flow.
    """
    try:
        import h2  # noqa: F401  (httpx needs it for http2)

        http_version = "2.0"
    except Exception:
        http_version = "1.1"
    request = HTTPXRequest(
        connection_pool_size=128,
        read_timeout=30.0,
        write_timeout=60.0,
        media_write_timeout=120.0,
        connect_timeout=10.0,
        pool_timeout=5.0,
        http_version=http_version,
        httpx_kwargs={"verify": False},
    )
    get_updates_request = HTTPXRequest(
        connection_pool_size=8,
        read_timeout=40.0,
        write_timeout=20.0,
        connect_timeout=10.0,
        pool_timeout=5.0,
        http_version=http_version,
        httpx_kwargs={"verify": False},
    )
    return request, get_updates_request


def build_tzinfo(name: str):
    """Return a tzinfo for ``name`` usable by PTB's JobQueue.

    APScheduler < 3.11 rejects ``zoneinfo.ZoneInfo`` ("Only timezones from the
    pytz library are supported"), while >= 3.11 accepts both. Pinned
    ``apscheduler==3.11.4`` is the primary path; if an older APScheduler is
    present and ``pytz`` is installed we use ``pytz.timezone`` so the bot still
    starts instead of crashing on startup.
    """
    try:
        parts = importlib.metadata.version("apscheduler").split(".")
        major, minor = int(parts[0]), int(parts[1])
    except Exception:  # pragma: no cover - metadata missing
        major, minor = (3, 11)
    if (major, minor) < (3, 11):
        try:
            import pytz  # type: ignore

            return pytz.timezone(name)
        except Exception:
            pass
    return ZoneInfo(name)


async def post_init(application: Application) -> None:
    """Connect the database, then report a restart if ``/restart_pull`` asked for it."""
    runtime: Runtime = application.bot_data[RUNTIME_KEY]
    await runtime.database.connect()
    logger.info("Bot started; database at %s", runtime.settings.db_path)
    await notify_restart(application)
    await start_github_webhook(application)


async def start_github_webhook(application: Application) -> None:
    """Serve GitHub push webhooks on ``GITHUB_WEBHOOK_PORT`` (optional).

    Notifications are sent with this bot's own token to
    ``GITHUB_NOTIFY_CHAT_ID`` (or ``BOT_CHAT_ID``).
    """
    runtime: Runtime = application.bot_data[RUNTIME_KEY]
    settings = runtime.settings
    if not settings.github_webhook_secret or not settings.github_webhook_port:
        return
    chat_id = settings.github_notify_chat_id or settings.bot_chat_id
    if chat_id is None:
        logger.warning(
            "GITHUB_WEBHOOK_PORT is set but GITHUB_NOTIFY_CHAT_ID/BOT_CHAT_ID is missing; "
            "GitHub webhook disabled"
        )
        return

    from timerbot.infrastructure.integrations.github_webhook import create_webhook_app

    async def notify(text: str) -> None:
        await application.bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML")

    webhook_app = create_webhook_app(settings.github_webhook_secret, notify)
    application.bot_data["github_webhook_task"] = asyncio.create_task(
        webhook_app.run_task(host="0.0.0.0", port=settings.github_webhook_port)
    )
    logger.info("GitHub webhook listening on port %s", settings.github_webhook_port)


async def post_shutdown(application: Application) -> None:
    """Close integration clients and the database connection cleanly."""
    task = application.bot_data.pop("github_webhook_task", None)
    if task is not None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    runtime: Runtime | None = application.bot_data.get(RUNTIME_KEY)
    if runtime is not None:
        await runtime.aclose()


async def notify_restart(application: Application) -> None:
    """Report a restart back to the chat that asked for it.

    The payload written by ``/restart`` / ``/restart_pull`` carries
    ``cid``/``message_id``/``msg`` plus optional restart context (branch,
    reason, commit). This runs from ``post_init`` once the bot is actually
    online again, so the edited message is the proof the restart succeeded.
    """
    runtime: Runtime = application.bot_data[RUNTIME_KEY]
    restart_file = runtime.settings.restart_file
    exists = await asyncio.to_thread(restart_file.exists)
    if not exists:
        return
    try:
        raw = await asyncio.to_thread(restart_file.read_text, encoding="utf-8")
        data = json.loads(raw)
        chat_id = data.get("cid")
        if chat_id:
            text = _restart_report(data)
            await _deliver_restart_report(application, chat_id, data.get("message_id"), text)
    except Exception:
        logger.exception("failed to send restart notification")
    finally:
        await asyncio.to_thread(restart_file.unlink, missing_ok=True)


async def _deliver_restart_report(
    application: Application, chat_id: int, message_id: int | None, text: str
) -> bool:
    """Edit the status message with the report; never lose it to a parse error.

    ``parse_mode="Markdown"`` turns a single unescaped ``_`` (``/restart_pull``)
    into "Can't find end of the entity" — Telegram rejects the whole message.
    Try the formatted edit, then the same edit as plain text, then a plain
    ``send_message`` so the user still learns the bot is back.
    """
    bot = application.bot
    if message_id is not None:
        try:
            await bot.edit_message_text(
                chat_id=chat_id, message_id=message_id, text=text, parse_mode="Markdown"
            )
            return True
        except Exception as exc:
            logger.warning("restart report Markdown edit failed: %s", exc)
            try:
                await bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text)
                return True
            except Exception as plain_exc:
                logger.warning("restart report plain edit failed: %s", plain_exc)
    try:
        await bot.send_message(chat_id=chat_id, text=text)
        return True
    except Exception as exc:
        logger.error("restart report could not be delivered: %s", exc)
        return False


def _restart_report(data: dict) -> str:
    """Compose the post-restart report sent once the bot is back online."""
    base = str(data.get("msg") or "").strip()
    up = _uptime_text(data.get("requested_at"))
    version = data.get("version") or __version__
    py = data.get("python") or platform.python_version()
    pid = data.get("pid") or os.getpid()
    reason = data.get("reason")
    lines = [base] if base else []
    lines.append("✅ Bot berhasil direstart dan sudah online kembali.")
    detail = [
        f"🕒 Online: {up}" if up else None,
        f"🌿 Branch: `{data['branch']}`" if data.get("branch") else None,
        f"📦 Commit: `{data['commit']}`" if data.get("commit") else None,
        f"🔄 Alasan: {escape_markdown(str(reason))}" if reason else None,
        f"🐍 Python {py} · bot v{version} · pid {pid}",
    ]
    detail = [line for line in detail if line]
    if detail:
        lines.append("\n".join(detail))
    return "\n\n".join(lines)


def _uptime_text(requested_at: object) -> str:
    """Human-readable time since the restart was requested (``None`` if unknown)."""
    if not isinstance(requested_at, (int, float)):
        return ""
    seconds = max(0, int(datetime.datetime.now().timestamp() - float(requested_at)))
    if seconds < 60:
        return f"{seconds} detik setelah permintaan restart"
    minutes, rest = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} menit {rest} detik setelah permintaan restart"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} jam {minutes} menit setelah permintaan restart"


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log unhandled handler exceptions (legacy ``bot_timer.error``)."""
    logger.error("Update %s caused error %s", update, context.error, exc_info=context.error)


def build_application(
    settings: Settings,
    *,
    database: Database | None = None,
    runtime: Runtime | None = None,
) -> Application:
    """Build the PTB ``Application`` without any network calls.

    The database is connected in :func:`post_init` when polling starts, so
    this function is safe to call in tests.
    """
    settings.ensure_directories()
    database = database or Database(settings.db_path)
    # BOT_API_URL (local Bot API server on the same host) is the primary endpoint
    # when configured: localhost hop without TCP/TLS handshakes + a persistent
    # MTProto connection to the DC (measured ~185 ms vs ~230 ms warm / ~500 ms
    # cold handshake on api.telegram.org). Unset -> official endpoint.
    base_url = bot_api_base(settings.bot_api_url)
    request, get_updates_request = _build_requests()
    builder = (
        ApplicationBuilder()
        .token(settings.token)
        .request(request)
        .get_updates_request(get_updates_request)
        .defaults(Defaults(tzinfo=build_tzinfo(settings.timezone)))
        .concurrent_updates(True)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
    )
    if base_url != OFFICIAL_BOT_API:
        builder = builder.base_url(base_url).base_file_url(base_url)
    application = builder.build()
    if base_url != OFFICIAL_BOT_API:
        # local Bot API is primary: if it goes down, replay on api.telegram.org
        install_official_fallback(application.bot, OFFICIAL_BOT_API)
    runtime = runtime or build_runtime(settings, database, application.bot)
    application.bot_data[RUNTIME_KEY] = runtime
    application.bot_data[DATABASE_KEY] = database
    register_handlers(application, settings)
    register_jobs(application, settings)
    application.add_error_handler(error_handler)
    return application


def main() -> None:
    """Load settings, configure logging and start long polling."""
    settings = load_settings()
    setup_logging(settings)
    # Use the local Bot API when it answers getMe, otherwise the official one.
    chosen = pick_bot_api(settings)
    settings = replace(settings, bot_api_url=None if chosen == OFFICIAL_BOT_API else chosen)
    application = build_application(settings)
    logger.info(
        "Starting bot in timezone %s (timer poll every 1s, %d handlers)",
        settings.timezone,
        sum(len(handlers) for handlers in application.handlers.values()),
    )
    application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=settings.drop_pending_updates,
    )


if __name__ == "__main__":
    main()
