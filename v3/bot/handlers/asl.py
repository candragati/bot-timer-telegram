"""New-member ASL (Age/Sex/Location) verification: ``asl``, ``check_age``, ``lupaUmur``, ``setUmur``.

Ported from ``modul/asl.py``. The legacy global ``del_msg`` list and
``time.sleep(5)`` were replaced with per-update background delete tasks.
"""
from __future__ import annotations

import asyncio
import datetime
import logging
import random
import re

import httpx
from telegram import Update
from telegram.ext import ContextTypes

from ..runtime import get_runtime
from ..utils.timeparse import format_timestamp

logger = logging.getLogger(__name__)

AUTO_DELETE_DELAY = 5.0
ICETEA_URL = "https://telegram-bot.teainside.org/api.php"


async def _auto_delete(bot, chat_id: int, message_ids: list[int], delay: float = AUTO_DELETE_DELAY) -> None:
    """Delete the prompt/user messages after a short delay (legacy 5s sleep)."""
    await asyncio.sleep(delay)
    for message_id in message_ids:
        try:
            await bot.delete_message(chat_id, message_id)
        except Exception:
            continue


def _stored_age_matches(record: tuple, age: str) -> bool:
    """Check the claimed age against ``(age_at_join, join_date)`` history."""
    try:
        stored_age = int(record[0])
        born = datetime.datetime.strptime(str(record[1]), "%Y-%m-%d")
        today = datetime.date.today()
        usia = (today.year - born.year) + stored_age
        return usia == int(age)
    except (TypeError, ValueError):
        return False


def describe_age(usia: int) -> list[str]:
    """Return the clue sentences ``/lupaUmur`` can answer with."""
    umur = list(str(usia))
    if len(umur) == 1:
        umur = list("0" + str(usia))
    if 17 <= usia <= 25:
        kategori = "remaja aktif"
    elif 26 <= usia <= 35:
        kategori = "dewasa awal"
    elif 36 <= usia <= 45:
        kategori = "dewasa akhir"
    elif 46 <= usia <= 55:
        kategori = "lansia awal"
    else:
        kategori = "apa ya?"
    if 17 <= usia <= 25:
        generasi = "Gen Z"
    elif 26 <= usia <= 40:
        generasi = "kaum milenial"
    elif 41 <= usia <= 55:
        generasi = "Gen X"
    elif 56 <= usia <= 76:
        generasi = "Baby Boomers"
    else:
        generasi = "apa ya?"
    return [
        "cluenya adalah : angka pertama %s, angka terakhir %s" % (umur[0], umur[1]),
        "anda pernah ngaku kalo umurnya %s tahun" % usia,
        "umur %s termasuk kategori %s" % (usia, kategori),
        "umur %s masuk generasi %s" % (usia, generasi),
        "umur anda %s tahun, meskipun diragukan kebenarannya" % usia,
    ]


async def _bridge_icetea(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: str, message_id: int) -> None:
    """Notify the IceTea bridge that the member answered (best effort)."""
    key = get_runtime(context).settings.icetea_key
    if not key:
        return
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.get(
                ICETEA_URL,
                params={
                    "action": "asl_msg",
                    "key": key,
                    "chat_id": chat_id,
                    "user_id": user_id,
                    "msg_id": message_id,
                },
            )
    except Exception:
        logger.debug("IceTea bridge call failed", exc_info=True)


async def age_cocok(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Mark the member verified, cancel their ban timer and welcome them."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    user_id = str(user.id)
    age = re.sub(r"\D", "", message.text or "")
    await runtime.repos.members.mark_verified(chat.id, user_id, age)
    await runtime.repos.timers.delete_for_member(chat.id, user_id, "banned %s" % user_id)
    await _bridge_icetea(context, chat.id, user_id, message.message_id)
    reply = await message.reply_text("Welcome to the group!")
    asyncio.create_task(_auto_delete(context.bot, chat.id, [message.message_id, reply.message_id]))


async def asl(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Status handler: greet new members and start the 10-minute ASL timer."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None or not message.new_chat_members:
        return
    chat_id = chat.id
    chat_type = chat.type
    waktu = format_timestamp(datetime.datetime.now() + datetime.timedelta(seconds=600))
    to_delete: list[int] = [message.message_id]

    for member in message.new_chat_members:
        user_id = member.id
        if runtime.settings.bot_id is not None and user_id == runtime.settings.bot_id:
            continue
        user_name = member.username or member.first_name or str(user_id)
        if await runtime.repos.members.is_verified(chat_id, user_id):
            reply = await message.reply_text("Verified account. Welcome back %s" % user_name)
            to_delete.append(reply.message_id)
            continue
        mode = await runtime.repos.settings.get_flag(chat_id, "asl")
        if mode not in ("ON", "UMUR"):
            continue
        await runtime.repos.timers.schedule(
            waktu=waktu,
            chat_id=chat_id,
            chat_type=chat_type,
            user_id=user_id,
            user_name=user_name,
            pesan="banned %s" % user_id,
        )
        await runtime.repos.members.add_pending(
            chat_id, chat_type, user_id, user_name, datetime.date.today().isoformat()
        )
        if mode == "ON":
            teks = "Hei %s! \nASL plz, Or you will be banned in 10 minutes." % user_name
        else:
            teks = (
                "Hallo %s! \nUntuk menghindari spammer, silahkan sebut nama, umur dan lokasi nya ya "
                "sebelum 10 menit." % user_name
            )
        reply = await message.reply_text(teks)
        to_delete.append(reply.message_id)

    if to_delete:
        asyncio.create_task(_auto_delete(context.bot, chat_id, to_delete))


async def check_age(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Group 5 text handler — parse the ASL answer of a pending new member."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    chat_id = chat.id
    user_id = str(user.id)
    mode = await runtime.repos.settings.get_flag(chat_id, "asl")
    if mode not in ("ON", "UMUR"):
        return
    if not await runtime.repos.members.has_pending(chat_id, user_id):
        return

    text = message.text or ""
    to_delete: list[int] = []

    async def reply_and_track(teks: str) -> None:
        sent = await message.reply_text(teks)
        to_delete.append(sent.message_id)

    try:
        if len(text) > 50:
            await reply_and_track("teks kepanjangan, coba yg agak pendekan")
        else:
            age = re.sub(r"\D", "", text)
            if age == "":
                open_timer = await runtime.repos.timers.open_timer(chat_id, user_id)
                if open_timer is not None:
                    waktu, _done = open_timer
                    now_text = format_timestamp(datetime.datetime.now())
                    if now_text > waktu:
                        berikut = format_timestamp(datetime.datetime.now() + datetime.timedelta(seconds=600))
                        await runtime.repos.timers.reschedule_open_timers(chat_id, user_id, berikut)
                        if mode == "ON":
                            await reply_and_track("ASL plz, Or you will be banned in 10 minutes.")
                        else:
                            await reply_and_track("Tulis nama, umur dan lokasi ya sebelum 10 menit")
                    else:
                        if mode == "ON":
                            await reply_and_track("ASL PLS!")
                        else:
                            await reply_and_track("Nama, Umur dan lokasinya oy!")
            elif len(age) > 2:
                await reply_and_track("You must answer correctly")
            elif mode == "ON":
                if int(age) >= 60:
                    await reply_and_track("Too old")
                elif int(age) >= 17:
                    history = await runtime.repos.members.history(user_id)
                    if not history or _stored_age_matches(history[0], age):
                        await age_cocok(update, context)
                    else:
                        await reply_and_track("Salah sebut umur, umur anda disini tetap dihitung mundur")
                else:
                    await reply_and_track("You are not allowed to join the group")
            else:  # UMUR
                history = await runtime.repos.members.history(user_id)
                if not history or _stored_age_matches(history[0], age):
                    await age_cocok(update, context)
                else:
                    await reply_and_track("Salah sebut umur, umur anda disini tetap dihitung mundur")
    finally:
        if to_delete:
            to_delete.append(message.message_id)
            asyncio.create_task(_auto_delete(context.bot, chat_id, to_delete))


async def lupaUmur(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/lupaUmur`` — remind the caller of the age they previously claimed."""
    runtime = get_runtime(context)
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    record = await runtime.repos.members.record(user.id)
    if record is None:
        await message.reply_text("saya belum dikasih tau umurnya berapa")
        return
    try:
        stored_age = int(record[0])
        born = datetime.datetime.strptime(str(record[1]), "%Y-%m-%d")
        usia = (datetime.date.today().year - born.year) + stored_age
    except (TypeError, ValueError):
        await message.reply_text("saya belum dikasih tau umurnya berapa")
        return
    await message.reply_text(random.choice(describe_age(usia)))


async def setUmur(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/setUmur <umur>`` — manually set the caller's recorded age."""
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    parts = (message.text or "").split(None, 1)
    if len(parts) != 2:
        await message.reply_text("ketik /setUmur <umur anda sekarang>")
        return
    try:
        umur = re.sub(r"\D", "", parts[1])
        if umur == "":
            await message.reply_text("sebutin umur dalam bentuk angka")
        elif len(umur) >= 3:
            await message.reply_text("umurnya ngaco")
        elif len(umur) < 2:
            await message.reply_text("terlalu dini kamu dek")
        else:
            await runtime.repos.members.set_age_manual(
                chat.id,
                chat.type,
                user.id,
                user.username or user.first_name,
                umur,
                datetime.date.today().isoformat(),
            )
            await message.reply_text("umur anda sudah saya catet untuk dilaporin sewaktu2.")
    except Exception as exc:
        await message.reply_text(str(exc))
