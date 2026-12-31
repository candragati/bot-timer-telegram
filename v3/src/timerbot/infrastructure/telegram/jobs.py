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

from timerbot.application.corona import DETIK
from timerbot.config import Settings
from timerbot.infrastructure.integrations.backup import send_backup
from timerbot.infrastructure.telegram.runtime import Runtime, get_runtime

logger = logging.getLogger(__name__)

BACKUP_HOUR = 18
BACKUP_MINUTE = 0


async def timer_poll_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Deliver every due timer; a failing row never stops the loop."""
    runtime: Runtime = get_runtime(context)
    now = datetime.datetime.now()
    rows = await runtime.services.timers.due(now)
    for timer in rows:
        try:
            await runtime.services.delivery.deliver(timer, now)
        except Exception:  # pragma: no cover - delivery failure should not stop the loop
            logger.exception("Failed to deliver timer %s for chat %s", timer.waktu, timer.chat_id)
            try:
                await runtime.services.timers.complete(timer, now)
            except Exception:
                logger.exception("Failed to finish timer %s", timer.id)


async def corona_poll_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Report corona subscriptions that are due."""
    runtime: Runtime = get_runtime(context)
    await runtime.services.corona.poll_subscriptions()


async def daily_backup(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send the backup archive to ``BOT_CHAT_ID``."""
    runtime: Runtime = get_runtime(context)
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
    job_queue.run_repeating(timer_poll_job, interval=1, first=1, name="timer-poll")
    if settings.enable_corona_job:
        job_queue.run_repeating(corona_poll_job, interval=DETIK, first=DETIK, name="corona-poll")
    if settings.enable_backup_job:
        zone = ZoneInfo(settings.timezone)
        job_queue.run_daily(
            daily_backup,
            time=datetime.time(BACKUP_HOUR, BACKUP_MINUTE, tzinfo=zone),
            name="daily-backup",
        )
