"""KawalCorona commands ``/cor`` / ``/corstat`` and the subscription poller.

Ported from ``modul/kawalCorona.py`` and ``bot_timer.timer_corona``. The
legacy poller was dead code (never called from the timer loop); here it runs
as a PTB JobQueue job (see :mod:`bot.jobs`).
"""
from __future__ import annotations

import datetime
import logging
import re
from pathlib import Path

from telegram import Update
from telegram.ext import ContextTypes

from ..runtime import Runtime, get_runtime
from ..utils.timeparse import format_timestamp

logger = logging.getLogger(__name__)

DETIK = 300  # seconds between corona subscription reports


def _safe_prefix(base_dir: Path, provinsi: str, chat_id: int) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", provinsi)
    return base_dir / f"{safe}{chat_id}"


async def fetch_province_stats(runtime: Runtime, provinsi: str) -> tuple[int, list[str], str, str, str]:
    """Look up ``provinsi`` in the KawalCorona API.

    Returns ``(kode, tampil, positif, sembuh, meninggal)`` like the legacy
    ``stat_corona`` helper.
    """
    tampil: list[str] = []
    positif = sembuh = meninggal = "0"
    data = await runtime.corona.provinces()
    names = [str(item.get("Provinsi", "")).lower() for item in data]
    try:
        names.index(provinsi.lower())
        for item in data:
            prov = item.get("Provinsi", "")
            if provinsi.lower() in str(prov).lower():
                positif = str(item["Kasus_Posi"])
                sembuh = str(item["Kasus_Semb"])
                meninggal = str(item["Kasus_Meni"])
                tampil.append(
                    "``` Provinsi\t: %s\n Positif\t\t: %s\n Sembuh\t\t\t: %s\n Meninggal: %s```"
                    % (prov, positif, sembuh, meninggal)
                )
        kode = 1
    except Exception:
        tampil.append("Provinsi %s tidak ketemu" % provinsi)
        kode = 0
    return kode, tampil, positif, sembuh, meninggal


async def stat_corona(runtime: Runtime, provinsi: str, chat_id: int | None = None) -> tuple[int, list[str], str, str, str]:
    """Fetch stats and optionally update the subscription snapshot."""
    kode, tampil, positif, sembuh, meninggal = await fetch_province_stats(runtime, provinsi)
    if kode == 1 and chat_id is not None:
        now = datetime.datetime.now()
        berikut = format_timestamp(now + datetime.timedelta(seconds=DETIK))
        await runtime.repos.corona.update_snapshot(
            chat_id=chat_id,
            area=provinsi,
            waktu=format_timestamp(now),
            positif=positif,
            sembuh=sembuh,
            meninggal=meninggal,
            waktu_berikutnya=berikut,
        )
    return kode, tampil, positif, sembuh, meninggal


async def send_history_chart(
    bot, runtime: Runtime, chat_id: int, provinsi: str, caption: str | None = None
) -> bool:
    """Render and send the history PNG; returns ``False`` when no data exists."""
    history = await runtime.repos.corona.history(chat_id, provinsi)
    if not history:
        if caption is None:
            await bot.send_message(
                chat_id, "Saya mau aja nampilin data, tapi datanya justru yang gak ada."
            )
        return False
    prefix = _safe_prefix(runtime.settings.base_dir, provinsi, chat_id)
    png_path = await runtime.corona.render_chart_async(
        prefix=prefix, title=provinsi, history=history
    )
    if caption is None:
        _kode, tampil, *_ = await fetch_province_stats(runtime, provinsi)
        caption = tampil[0] if tampil else ""
    try:
        with png_path.open("rb") as handle:
            await bot.send_photo(chat_id=chat_id, photo=handle, caption=caption, parse_mode="Markdown")
    finally:
        png_path.unlink(missing_ok=True)
    return True


async def cor(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/cor <provinsi>|sub <provinsi>|unsub <provinsi>``."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    args = list(context.args or [])
    if not args:
        await message.reply_text("Silahkan tulis nama provinsinya")
        return
    tampil: list[str] = []
    try:
        if args[0].lower() == "sub":
            provinsi = " ".join(args[1:])
            kode, lines, positif, sembuh, meninggal = await fetch_province_stats(runtime, provinsi)
            tampil.extend(lines)
            if kode == 1:
                now = datetime.datetime.now()
                now_text = format_timestamp(now)
                berikut = format_timestamp(now + datetime.timedelta(seconds=DETIK))
                row = await runtime.repos.corona.get_sub(chat.id, provinsi)
                if row is None:
                    await runtime.repos.corona.add_sub(
                        waktu=now_text, chat_id=chat.id, chat_type=chat.type, area=provinsi,
                        positif=positif, sembuh=sembuh, meninggal=meninggal,
                        waktu_berikutnya=berikut,
                    )
                    tampil.append("Jumlah pasien korona area %s akan di laporkan berkala" % provinsi)
                elif int(row[1] or 0) == 0:
                    await runtime.repos.corona.reactivate_sub(
                        chat_id=chat.id, area=provinsi, waktu=now_text, positif=positif,
                        sembuh=sembuh, meninggal=meninggal, waktu_berikutnya=berikut,
                    )
                    tampil.append("Jumlah pasien korona area %s akan di laporkan berkala" % provinsi)
                else:
                    tampil.append("Disini sudah berlangganan statistik corona area %s" % provinsi)
        elif args[0].lower() == "unsub":
            provinsi = " ".join(args[1:])
            kode, lines, *_ = await fetch_province_stats(runtime, provinsi)
            tampil.extend(lines)
            if kode == 1:
                row = await runtime.repos.corona.get_sub(chat.id, provinsi)
                if row is not None and int(row[1] or 0) == 1:
                    await runtime.repos.corona.deactivate_sub(chat.id, provinsi)
                    tampil.append(
                        "Anda tidak lagi menerima laporan jumlah pasien korona area %s disini" % provinsi
                    )
        else:
            provinsi = " ".join(args)
            _kode, lines, *_ = await fetch_province_stats(runtime, provinsi)
            tampil.extend(lines)
        await message.reply_text(
            "".join("%s \n" % line for line in tampil), parse_mode="Markdown"
        )
    except Exception as exc:
        logger.exception("cor command failed")
        await message.reply_text("%s" % exc)


async def corstat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/corstat <provinsi>`` — send the recorded history chart."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    args = list(context.args or [])
    provinsi = " ".join(args)
    try:
        await send_history_chart(context.bot, runtime, chat.id, provinsi)
    except Exception:
        logger.exception("corstat failed")
        await message.reply_text("gagal membuat grafik")


async def poll_corona_subscriptions(context: ContextTypes.DEFAULT_TYPE) -> None:
    """JobQueue callback: report subscribed provinces every ``DETIK`` seconds."""
    runtime = get_runtime(context)
    bot = context.bot
    now = datetime.datetime.now()
    waktu = format_timestamp(now)
    try:
        subscriptions = await runtime.repos.corona.active_subs()
    except Exception:
        logger.exception("could not read corona subscriptions")
        return
    for row in subscriptions:
        waktu_lama, area, chat_id, positif_lama, sembuh_lama, meninggal_lama, cek_date = row
        try:
            if str(cek_date) > waktu:
                continue
            old_positif = int(positif_lama or 0)
            old_sembuh = int(sembuh_lama or 0)
            old_meninggal = int(meninggal_lama or 0)
            target_chat = int(chat_id)
            kode, lines, positif, sembuh, meninggal = await fetch_province_stats(runtime, str(area))
            if kode != 1:
                continue
            berikut = format_timestamp(now + datetime.timedelta(seconds=DETIK))
            await runtime.repos.corona.update_snapshot(
                chat_id=target_chat, area=str(area), waktu=waktu, positif=positif,
                sembuh=sembuh, meninggal=meninggal, waktu_berikutnya=berikut,
            )
            new_positif, new_sembuh, new_meninggal = int(positif), int(sembuh), int(meninggal)
            total_lama = old_positif + old_sembuh + old_meninggal
            total_baru = new_positif + new_sembuh + new_meninggal

            def selisih(new: int, old: int) -> str:
                return "+%s" % (new - old) if new - old > 0 else "-%s" % (old - new)

            tampil = list(lines)
            tampil.append(
                "``` Data sebelumnya %s\n Positif\t\t: %s\t\t%s\n Sembuh\t\t\t: %s\t\t%s\n "
                "Meninggal: %s\t\t%s```"
                % (
                    waktu_lama,
                    old_positif, selisih(new_positif, old_positif),
                    old_sembuh, selisih(new_sembuh, old_sembuh),
                    old_meninggal, selisih(new_meninggal, old_meninggal),
                )
            )
            if total_lama != total_baru:
                text = "".join("%s \n" % line for line in tampil)
                sent = await send_history_chart(bot, runtime, target_chat, str(area), caption=text)
                if not sent:
                    await bot.send_message(target_chat, text, parse_mode="Markdown")
                await runtime.repos.corona.add_history(
                    waktu, target_chat, str(area), positif, sembuh, meninggal
                )
        except Exception:
            logger.exception("corona poll failed for chat %s area %s", chat_id, area)
