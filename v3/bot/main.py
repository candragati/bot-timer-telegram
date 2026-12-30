"""Application factory and entry point (python-telegram-bot v22 async API)."""
from __future__ import annotations

import json
import logging
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import Application, ApplicationBuilder, ContextTypes, Defaults

from .config import Settings, load_settings
from .db import Database
from .handlers import register_handlers
from .jobs import register_jobs
from .logging_setup import setup_logging
from .runtime import RUNTIME_KEY, Runtime, build_runtime

logger = logging.getLogger(__name__)

DATABASE_KEY = "database"


async def post_init(application: Application) -> None:
    """Connect the database, then report a restart if ``/restart_pull`` asked for it."""
    runtime: Runtime = application.bot_data[RUNTIME_KEY]
    database: Database = application.bot_data[DATABASE_KEY]
    await database.connect()
    logger.info("Bot started; database at %s", runtime.settings.db_path)
    await notify_restart(application)


async def post_shutdown(application: Application) -> None:
    """Close the database connection cleanly."""
    database: Database | None = application.bot_data.get(DATABASE_KEY)
    if database is not None:
        await database.close()


async def notify_restart(application: Application) -> None:
    """Edit/send the message written by ``/restart_pull`` before ``os.execl``."""
    runtime: Runtime = application.bot_data[RUNTIME_KEY]
    restart_file = runtime.settings.restart_file
    if not restart_file.exists():
        return
    try:
        data = json.loads(restart_file.read_text(encoding="utf-8"))
        chat_id = data.get("cid")
        if chat_id:
            text = f"{data['msg']}\n? Bot berhasil direstart!"
            try:
                await application.bot.edit_message_text(
                    chat_id=chat_id, message_id=data["message_id"], text=text,
                    parse_mode="Markdown",
                )
            except Exception:
                await application.bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")
    except Exception:
        logger.exception("failed to send restart notification")
    finally:
        restart_file.unlink(missing_ok=True)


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
    runtime = runtime or build_runtime(settings, database)
    application = (
        ApplicationBuilder()
        .token(settings.token)
        .defaults(Defaults(tzinfo=ZoneInfo(settings.timezone)))
        .concurrent_updates(True)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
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
    application = build_application(settings)
    logger.info(
        "Starting bot in timezone %s (timer poll every 1s, %d handlers)",
        settings.timezone,
        sum(len(handlers) for handlers in application.handlers.values()),
    )
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
