"""Timer commands: ``/start``, ``/set``, ``/hitung``, ``/agenda`` and prayer times.

Timers are stored in the ``daftar_timer`` table and delivered by the repeating
:func:`poll_due_timers` job (registered in :mod:`bot.jobs`), mirroring the
legacy one-second polling thread — but as an ``async`` PTB JobQueue task.
"""
from __future__ import annotations

import datetime
import logging
import re

from telegram import Update
from telegram.ext import ContextTypes
from telegram.helpers import escape_markdown

from ..kamus import kamus as translate
from ..repositories.timers import TimerRow
from ..runtime import Runtime, get_runtime
from ..utils.timeparse import (
    InvalidUnitError,
    format_timestamp,
    parse_schedule,
)
from .bantuan import help_jadwal_sholat

logger = logging.getLogger(__name__)

BANHAMMER_STICKER = "CAADBQADSQ4AAs_rwQcgxkK2JzKWwhYE"
BAN_FAILED_STICKER = "CAACAgUAAxkBAAIVY18FFska2MmU5E4nPNco6m0RTRQhAALaAAM_5Bom20PZpUJeLM8aBA"
SHOLAT_CITIES_URL = "https://api.banghasan.com/sholat/format/json/kota"


def _kamus(key: str) -> str:
    return translate(key)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/start`` — greeting (the timer poller is always running as a job)."""
    message = update.effective_message
    if message is not None:
        await message.reply_text(_kamus("cmd_start"))


async def _create_timer(
    update: Update, context: ContextTypes.DEFAULT_TYPE, due_seconds: int, pesan: str
) -> None:
    """Insert a timer row ``due_seconds`` from now and confirm to the chat."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    if due_seconds <= 0:
        await message.reply_text(_kamus("jadwal_lewat"))
        return
    try:
        now = datetime.datetime.now()
        waktu = format_timestamp(now + datetime.timedelta(seconds=due_seconds))
        user_name = user.first_name or user.username or str(user.id)
        await runtime.repos.timers.schedule(
            waktu=waktu,
            chat_id=chat.id,
            chat_type=chat.type,
            user_id=user.id,
            user_name=user_name,
            pesan=pesan,
        )
        await message.reply_text(
            _kamus("jadwal_set") % (format_timestamp(now), waktu)
        )
    except Exception as exc:
        await message.reply_text("%s\n%s" % (_kamus("mogok"), exc))


async def set_timer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/set <durasi|HH:MM:SS|YYYY-MM-DD HH:MM:SS> <pesan>`` or ``/set sholat <kota>``."""
    message = update.effective_message
    if message is None:
        return
    args = list(context.args or [])
    if not args:
        await message.reply_text(_kamus("cmd_error"))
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
        await message.reply_text(_kamus("cmd_salah"))
        return
    except ValueError:
        await message.reply_text(_kamus("cmd_error"))
        return
    await _create_timer(update, context, schedule.due_seconds, schedule.message)


async def hitung(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/hitung <detik> <pesan>`` — schedule a timer given raw seconds.

    The legacy bot registered the blocking poller thread itself for this
    command; this handler exposes the intended behaviour (same insertion as
    ``/set`` with an explicit second count).
    """
    message = update.effective_message
    if message is None:
        return
    args = list(context.args or [])
    if not args:
        await message.reply_text(_kamus("cmd_error"))
        return
    try:
        due = int(args[0])
    except ValueError:
        await message.reply_text(_kamus("cmd_error"))
        return
    await _create_timer(update, context, due, " ".join(args[1:]))


async def agenda(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/agenda`` — list the caller's pending timers in this chat."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    try:
        rows = await runtime.repos.timers.pending_for_user(chat.id, user.id)
        if not rows:
            await message.reply_text(_kamus("jadwal_kosong"))
            return
        now_text = format_timestamp(datetime.datetime.now())
        lines: list[str] = []
        for waktu, pesan, sholat, kota in rows:
            if now_text > str(waktu):
                status = _kamus("sholat_lewat")
                await runtime.repos.timers.mark_done_for_user(str(waktu), chat.id, user.id)
            else:
                status = ""
            lines.append(f"{waktu} {pesan} {sholat} {kota} {status}")
        lines.sort()
        agenda_text = "".join(f"{line} \n" for line in lines)
        await message.reply_text(_kamus("jadwal_list") % agenda_text)
    except Exception as exc:
        await message.reply_text("%s\n%s" % (_kamus("mogok"), exc))


async def jadwal_sholat(update: Update, context: ContextTypes.DEFAULT_TYPE, kota: str) -> None:
    """Fetch today's prayer times for ``kota`` and schedule reminders."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    try:
        now = datetime.datetime.now()
        tanggal = now.strftime("%Y-%m-%d")
        jam = now.strftime("%H:%M")
        hari = now.strftime("%a")
        if await runtime.repos.timers.has_sholat_schedule(kota, tanggal, chat.id):
            await message.reply_text(_kamus("sholat_sudah_setting") % kota)
            return
        cities = await runtime.sholat.cities()
        mirip: list[str] = []
        for city in cities:
            if city["nama"] == kota or city["id"] == kota:
                if city["id"] == kota:
                    kota = city["nama"]
                await message.reply_text(_kamus("id_ketemu") % city["id"])
                data = await runtime.sholat.schedule(city["id"], tanggal)
                t_terbit: datetime.datetime | None = None
                t_maghrib: datetime.datetime | None = None
                jadwal: list[str] = []
                for key, value in data.items():
                    if key == "tanggal":
                        continue
                    waktu = f"{tanggal} {value}:00"
                    keterangan = "waktu" if key in ("terbit", "imsak") else "sholat"
                    if key == "terbit":
                        t_terbit = datetime.datetime.strptime(value, "%H:%M")
                    if key == "maghrib":
                        t_maghrib = datetime.datetime.strptime(value, "%H:%M")
                    if hari == "Fri" and key == "dzuhur":
                        nama_sholat = "jumat"
                    else:
                        nama_sholat = key
                    if jam < value:
                        status = ""
                        await runtime.repos.timers.schedule(
                            waktu=waktu,
                            chat_id=chat.id,
                            chat_type=chat.type,
                            user_id=user.id,
                            user_name=user.username or user.first_name or str(user.id),
                            pesan=keterangan,
                            sholat=nama_sholat,
                            kota=kota,
                        )
                    else:
                        status = _kamus("sholat_lewat")
                    jadwal.append(f"{value} {nama_sholat} {status}")
                if t_terbit is not None and t_maghrib is not None:
                    tahajud = (t_terbit - ((t_maghrib - t_terbit) / 3)).strftime("%H:%M")
                    if jam < tahajud:
                        status = ""
                        await runtime.repos.timers.schedule(
                            waktu=f"{tanggal} {tahajud}:00",
                            chat_id=chat.id,
                            chat_type=chat.type,
                            user_id=user.id,
                            user_name=user.username or user.first_name or str(user.id),
                            pesan="sholat",
                            sholat="tahajud",
                            kota=kota,
                        )
                    else:
                        status = _kamus("sholat_lewat")
                    jadwal.append(f"{tahajud} tahajud {status}")
                jadwal.sort()
                agenda_sholat = "".join(f"{line} \n" for line in jadwal)
                await message.reply_text(_kamus("sholat_jadwal") % (kota, tanggal, agenda_sholat))
                break
            if re.search(kota, city["nama"], re.IGNORECASE):
                mirip.append(f"`{escape_markdown(city['nama'])}`")
        else:
            if mirip:
                pesan = _kamus("kota_ketemu_sebagian") % "\n- ".join(mirip)
            else:
                pesan = _kamus("kota_tidak_ketemu") % SHOLAT_CITIES_URL
            await message.reply_text(pesan, parse_mode="Markdown")
    except Exception as exc:
        await message.reply_text("%s\n%s" % (_kamus("mogok"), exc))


async def deliver_timer(bot, runtime: Runtime, row: TimerRow, now: datetime.datetime) -> None:
    """Deliver one due timer row (prayer reminder, ban, or plain message)."""
    hari = now.strftime("%a")
    if len(row.sholat) > 1:
        if row.pesan == "sholat":
            kata = "\n\n%s" % _kamus("sholat_footnote")
        else:
            kata = ""
        if hari == "Sun":
            sholat_waktu = "time" if row.pesan == "waktu" else "prayer"
            sholat_name = "sunrise" if row.sholat == "terbit" else row.sholat
            pesan = _kamus("sholat_teks") % (sholat_name, sholat_waktu, row.kota, row.user_name, kata)
        else:
            pesan = _kamus("sholat_teks") % (row.pesan, row.sholat, row.kota, row.user_name, kata)
    elif row.pesan.split() and row.pesan.split()[0] == "banned":
        try:
            user_id = row.pesan.split()[1]
            await bot.send_sticker(row.chat_id, BANHAMMER_STICKER)
            await bot.ban_chat_member(row.chat_id, int(user_id))
            pesan = "banned [%s](tg://user?id=%s)" % (row.user_name, user_id)
        except Exception:
            pesan = "ane gagal %s - [%s](tg://user?id=%s)" % (row.pesan, row.user_name, row.user_id)
            await bot.send_sticker(row.chat_id, BAN_FAILED_STICKER)
            await runtime.repos.members.reset_verification(row.chat_id, row.user_id)
    else:
        pesan = "%s - [%s](tg://user?id=%s)" % (row.pesan, row.user_name, row.user_id)
    try:
        await bot.send_message(row.chat_id, pesan, parse_mode="Markdown")
    except Exception:
        await bot.send_message(row.chat_id, pesan)
    await runtime.repos.timers.mark_done(row.waktu, row.chat_id)


async def poll_due_timers(context: ContextTypes.DEFAULT_TYPE) -> None:
    """JobQueue callback: fire every due ``daftar_timer`` row (runs every second)."""
    runtime = get_runtime(context)
    now = datetime.datetime.now()
    rows = await runtime.repos.timers.due_timers(format_timestamp(now))
    for row in rows:
        try:
            await deliver_timer(context.bot, runtime, row, now)
        except Exception:  # pragma: no cover - delivery failure should not stop the loop
            logger.exception("Failed to deliver timer %s for chat %s", row.waktu, row.chat_id)
            try:
                await runtime.repos.timers.mark_done(row.waktu, row.chat_id)
            except Exception:
                logger.exception("Failed to mark timer done")
