"""PTB JobQueue jobs replacing the legacy threads.

* ``timer-poll``   – every second, delivers due ``daftar_timer`` rows
* ``timer-purge``  – daily at 03:00, deletes old ``done = 1`` timer rows
* ``corona-poll``  – every ``DETIK`` seconds, reports subscribed provinces
* ``daily-backup`` – daily at 18:00, sends the source + database archive
"""
from __future__ import annotations

import asyncio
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
PURGE_HOUR = 3
PURGE_MINUTE = 0


async def timer_poll_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Deliver every due timer concurrently; a failing row never stops the loop."""
    runtime: Runtime = get_runtime(context)
    now = datetime.datetime.now()
    rows = await runtime.services.timers.due(now)
    if not rows:
        return
    # Deliver in parallel: one slow Telegram send must not stretch the whole
    # poll past its 1 s interval (which made APScheduler log "skipped: maximum
    # number of running instances reached"). claim() keeps this double-send safe.
    results = await asyncio.gather(
        *(runtime.services.delivery.deliver(timer, now) for timer in rows),
        return_exceptions=True,
    )
    for timer, result in zip(rows, results):
        if isinstance(result, BaseException):
            # The row was already claimed (advanced) before sending; do not
            # advance it again, just log and continue with the next timer.
            logger.error(
                "Failed to deliver timer %s for chat %s",
                timer.waktu, timer.chat_id, exc_info=result,
            )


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


async def timer_purge_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Delete finished one-shot timers older than the retention window."""
    runtime: Runtime = get_runtime(context)
    try:
        removed = await runtime.services.timers.purge_done(
            datetime.datetime.now(), runtime.settings.timer_done_retention_days
        )
        if removed:
            logger.info("purged %d completed timer rows", removed)
    except Exception:
        logger.exception("timer purge failed")


def register_jobs(application: Application, settings: Settings) -> None:
    """Schedule every recurring job on the application's JobQueue."""
    job_queue = application.job_queue
    if job_queue is None:
        logger.warning("JobQueue is not available; timers/backups will not run automatically")
        return
    job_queue.run_repeating(
        timer_poll_job,
        interval=1,
        first=1,
        name="timer-poll",
        # claim() makes overlapping polls safe, so a slow batch is not skipped.
        job_kwargs={"max_instances": 3, "coalesce": True, "misfire_grace_time": 5},
    )
    zone = ZoneInfo(settings.timezone)
    job_queue.run_daily(
        timer_purge_job,
        time=datetime.time(PURGE_HOUR, PURGE_MINUTE, tzinfo=zone),
        name="timer-purge",
    )
    if settings.enable_corona_job:
        job_queue.run_repeating(
            corona_poll_job,
            interval=DETIK,
            first=DETIK,
            name="corona-poll",
            job_kwargs={"max_instances": 1, "coalesce": True, "misfire_grace_time": 30},
        )
    if settings.enable_backup_job:
        job_queue.run_daily(
            daily_backup,
            time=datetime.time(BACKUP_HOUR, BACKUP_MINUTE, tzinfo=zone),
            name="daily-backup",
        )
