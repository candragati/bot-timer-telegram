"""PTB JobQueue jobs replacing the legacy threads.

* ``timer-poll``   – every second, delivers due ``daftar_timer`` rows
* ``corona-poll``  – every ``DETIK`` seconds, reports subscribed provinces
* ``daily-backup`` – daily at 18:00, sends the source + database archive
"""
from __future__ import annotations

import datetime
import logging
from zoneinfo import ZoneInfo

from telegram.ext import Application, ContextTypes

from .config import Settings
from .handlers.kawal_corona import DETIK, poll_corona_subscriptions
from .handlers.timer import poll_due_timers
from .runtime import get_runtime
from .services.backup import send_backup

logger = logging.getLogger(__name__)

BACKUP_HOUR = 18
BACKUP_MINUTE = 0


async def daily_backup(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send the backup archive to ``BOT_CHAT_ID``."""
    runtime = get_runtime(context)
    try:
        await send_backup(context.bot, runtime.settings)
    except Exception:
        logger.exception("daily backup failed")


def register_jobs(application: Application, settings: Settings) -> None:
    """Schedule every recurring job on the application's JobQueue."""
    job_queue = application.job_queue
    if job_queue is None:
        logger.warning("JobQueue is not available; timers/backups will not run automatically")
        return
    job_queue.run_repeating(poll_due_timers, interval=1, first=1, name="timer-poll")
    if settings.enable_corona_job:
        job_queue.run_repeating(
            poll_corona_subscriptions, interval=DETIK, first=DETIK, name="corona-poll"
        )
    if settings.enable_backup_job:
        zone = ZoneInfo(settings.timezone)
        job_queue.run_daily(
            daily_backup,
            time=datetime.time(BACKUP_HOUR, BACKUP_MINUTE, tzinfo=zone),
            name="daily-backup",
        )
