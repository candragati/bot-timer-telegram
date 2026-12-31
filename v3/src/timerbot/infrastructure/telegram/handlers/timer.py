"""Timer commands: ``/start``, ``/set``, ``/repeat``, ``/hitung``, ``/agenda``, ``/hapus``.

Handlers only parse Telegram arguments, call the application services and
render the returned domain objects. All persistence lives in
:mod:`timerbot.application.timers` / :mod:`timerbot.application.prayer`.
"""
from __future__ import annotations

import datetime
import logging

from telegram import Update
from telegram.ext import ContextTypes
from telegram.helpers import escape_markdown

from timerbot.application.prayer import SHOLAT_CITIES_URL
from timerbot.application.timers import MIN_REPEAT_SECONDS
from timerbot.domain.errors import (
    InvalidDelayError,
    InvalidRepeatIntervalError,
    InvalidRepeatMessageError,
    RepeatLimitError,
)
from timerbot.domain.kamus import kamus
from timerbot.domain.models import AgendaEntry
from timerbot.domain.timeparse import (
    InvalidUnitError,
    format_duration,
    format_timestamp,
    parse_interval,
    parse_schedule,
)
from timerbot.infrastructure.telegram.runtime import get_runtime
from timerbot.infrastructure.telegram.handlers.bantuan import help_jadwal_sholat

logger = logging.getLogger(__name__)

CONFIRM_WORDS = frozenset({"ya", "yes", "confirm"})


def _display_name(user) -> str:
    return user.first_name or user.username or str(user.id)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/start`` — greeting (the timer poller is always running as a job)."""
    message = update.effective_message
    if message is not None:
        await message.reply_text(kamus("cmd_start"))


async def set_timer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/set <durasi|HH:MM:SS|YYYY-MM-DD HH:MM:SS> <pesan>`` or ``/set sholat <kota>``."""
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    args = list(context.args or [])
    if not args:
        await message.reply_text(kamus("cmd_error"))
        return
    if args[0].upper() == "SHOLAT":
        kota = " ".join(args[1:]).upper()
        if not kota:
            await help_jadwal_sholat(update, context)
            return
        await jadwal_sholat(update, context, kota)
        return
    try:
        schedule = parse_schedule(args, datetime.datetime.now())
    except InvalidUnitError:
        await message.reply_text(kamus("cmd_salah"))
        return
    except ValueError:
        await message.reply_text(kamus("cmd_error"))
        return

    runtime = get_runtime(context)
    try:
        now = datetime.datetime.now()
        timer = await runtime.services.timers.schedule(
            chat_id=chat.id,
            chat_type=chat.type,
            user_id=user.id,
            user_name=_display_name(user),
            due_seconds=schedule.due_seconds,
            pesan=schedule.message,
            now=now,
        )
        await message.reply_text(kamus("jadwal_set") % (format_timestamp(now), timer.waktu))
    except InvalidDelayError:
        await message.reply_text(kamus("jadwal_lewat"))
    except Exception as exc:
        await message.reply_text("%s\n%s" % (kamus("mogok"), exc))


async def repeat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/repeat <durasi|HH:MM:SS> <pesan>`` — recurring timer until ``/hapus <id>``."""
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    args = list(context.args or [])
    if len(args) < 2:
        await message.reply_text(kamus("repeat_kosong"))
        return
    try:
        interval = parse_interval(args[0])
    except ValueError:
        await message.reply_text(kamus("cmd_salah"))
        return
    runtime = get_runtime(context)
    try:
        timer = await runtime.services.timers.schedule_repeat(
            chat_id=chat.id,
            chat_type=chat.type,
            user_id=user.id,
            user_name=_display_name(user),
            interval_seconds=interval,
            pesan=" ".join(args[1:]),
        )
        await message.reply_text(
            kamus("repeat_set")
            % (timer.id, timer.waktu, format_duration(timer.repeat_seconds), timer.id)
        )
    except InvalidRepeatIntervalError:
        await message.reply_text(kamus("repeat_terlalu_cepat") % MIN_REPEAT_SECONDS)
    except InvalidRepeatMessageError:
        await message.reply_text(kamus("repeat_kosong"))
    except RepeatLimitError as exc:
        await message.reply_text(kamus("repeat_limit") % exc.limit)
    except Exception as exc:
        await message.reply_text("%s\n%s" % (kamus("mogok"), exc))


async def hitung(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/hitung <detik> <pesan>`` — schedule a timer given raw seconds.

    The legacy bot registered the blocking poller thread itself for this
    command; this handler exposes the intended behaviour (same insertion as
    ``/set`` with an explicit second count).
    """
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    args = list(context.args or [])
    if not args:
        await message.reply_text(kamus("cmd_error"))
        return
    try:
        due = int(args[0])
    except ValueError:
        await message.reply_text(kamus("cmd_error"))
        return
    runtime = get_runtime(context)
    try:
        now = datetime.datetime.now()
        timer = await runtime.services.timers.schedule(
            chat_id=chat.id,
            chat_type=chat.type,
            user_id=user.id,
            user_name=_display_name(user),
            due_seconds=due,
            pesan=" ".join(args[1:]),
            now=now,
        )
        await message.reply_text(kamus("jadwal_set") % (format_timestamp(now), timer.waktu))
    except InvalidDelayError:
        await message.reply_text(kamus("jadwal_lewat"))
    except Exception as exc:
        await message.reply_text("%s\n%s" % (kamus("mogok"), exc))


def _agenda_line(entry: AgendaEntry) -> str:
    """Render one agenda row: id, due time, message, repeat tag and status."""
    timer = entry.timer
    body = timer.pesan
    if timer.sholat:
        body = " ".join(part for part in (timer.pesan, timer.sholat, timer.kota) if part)
    extras: list[str] = []
    if timer.is_repeating:
        extras.append("[%s]" % (kamus("repeat_label") % format_duration(timer.repeat_seconds)))
    if entry.overdue:
        extras.append(kamus("sholat_lewat"))
    return " ".join(part for part in [f"#{timer.id}", timer.waktu, body, *extras] if part)


async def agenda(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/agenda`` — list the caller's pending timers with ids in this chat."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    try:
        entries = await runtime.services.timers.agenda(chat.id, user.id)
        if not entries:
            await message.reply_text(kamus("jadwal_kosong"))
            return
        body = "".join(f"{_agenda_line(entry)} \n" for entry in entries)
        await message.reply_text(kamus("jadwal_list") % body)
    except Exception as exc:
        await message.reply_text("%s\n%s" % (kamus("mogok"), exc))


async def hapus(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/hapus <id>`` or ``/hapus all [ya]`` — cancel the caller's own timers."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    args = list(context.args or [])
    if not args:
        await message.reply_text(kamus("hapus_usage"))
        return
    try:
        if args[0].lower() == "all":
            if len(args) > 1 and args[1].lower() in CONFIRM_WORDS:
                deleted = await runtime.services.timers.cancel_all(chat.id, user.id)
                await message.reply_text(kamus("hapus_semua_ok") % deleted)
                return
            pending = await runtime.services.timers.pending_count(chat.id, user.id)
            if pending == 0:
                await message.reply_text(kamus("jadwal_kosong"))
            else:
                await message.reply_text(kamus("hapus_semua_konfirmasi") % pending)
            return
        if not str(args[0]).isdigit():
            await message.reply_text(kamus("hapus_id_invalid"))
            return
        timer_id = int(args[0])
        deleted = await runtime.services.timers.cancel(chat.id, user.id, timer_id)
        if deleted:
            await message.reply_text(kamus("hapus_ok") % timer_id)
        else:
            await message.reply_text(kamus("hapus_tidak_ketemu") % timer_id)
    except Exception as exc:
        await message.reply_text("%s\n%s" % (kamus("mogok"), exc))


async def jadwal_sholat(update: Update, context: ContextTypes.DEFAULT_TYPE, kota: str) -> None:
    """Fetch today's prayer times for ``kota`` and schedule reminders."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    try:
        outcome = await runtime.services.prayer.schedule_today(
            chat_id=chat.id,
            chat_type=chat.type,
            user_id=user.id,
            user_name=user.username or user.first_name or str(user.id),
            query=kota,
        )
        if outcome.status == "already_set":
            await message.reply_text(kamus("sholat_sudah_setting") % outcome.kota)
        elif outcome.status == "found":
            await message.reply_text(kamus("id_ketemu") % outcome.city_id)
            agenda_sholat = "".join(f"{line} \n" for line in outcome.lines)
            await message.reply_text(
                kamus("sholat_jadwal") % (outcome.kota, outcome.tanggal, agenda_sholat)
            )
        elif outcome.status == "similar":
            mirip = "\n- ".join(f"`{escape_markdown(name)}`" for name in outcome.similar)
            await message.reply_text(
                kamus("kota_ketemu_sebagian") % mirip, parse_mode="Markdown"
            )
        else:
            await message.reply_text(kamus("kota_tidak_ketemu") % SHOLAT_CITIES_URL)
    except Exception as exc:
        await message.reply_text("%s\n%s" % (kamus("mogok"), exc))
