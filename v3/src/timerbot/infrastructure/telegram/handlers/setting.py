"""Chat settings: ``/setting en|asl|spam|nsfw|sosmed ...`` + interactive callback menu."""
from __future__ import annotations

import calendar
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from timerbot.domain.errors import ValidationError
from timerbot.infrastructure.telegram.decorators import admin_or_sudo, requires_message
from timerbot.infrastructure.telegram.messenger import ADMIN_STATUSES
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)

#: Feature switches shown in the callback menu.
PLATFORM_FIELDS = ("ig", "fb", "tiktok", "twitter", "threads", "capcut")
TOGGLE_FIELDS = ("sosmed", "youtube", "reddit", "asl", "spam", "nsfw") + PLATFORM_FIELDS


def _mark(active: bool) -> str:
    return "✅ " if active else ""


def _toggle_button(field: str, label: str, active: bool) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        _mark(active) + label,
        callback_data=f"set:{field}:{'OFF' if active else 'ON'}",
    )


async def build_menu(runtime, chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
    """Menu text + inline keyboard for the current chat settings."""
    service = runtime.services.settings
    flags = {field: await service.flag(chat_id, field) for field in TOGGLE_FIELDS}
    day = await service.english_day(chat_id)

    def on(field: str) -> bool:
        return flags.get(field) == "ON"

    asl = flags.get("asl")
    lines = [
        "**⚙️ Setting grup ini**",
        "",
        f"sosmed (master): {'ON' if on('sosmed') else 'OFF'}",
        " · ".join(f"{p}: {'ON' if on(p) else 'OFF'}" for p in ("ig", "fb", "tiktok")),
        " · ".join(f"{p}: {'ON' if on(p) else 'OFF'}" for p in ("twitter", "threads", "capcut")),
        f"youtube: {'ON' if on('youtube') else 'OFF'} · reddit: {'ON' if on('reddit') else 'OFF'}",
        f"asl: {asl or 'OFF'} · spam: {flags.get('spam') or 'OFF'} · nsfw: {flags.get('nsfw') or 'OFF'}",
        f"english day: {day or 'OFF'}",
        "",
        "tap tombol buat ubah; `/setting <fitur> <nilai>` tetap bisa",
    ]
    rows = [
        [_toggle_button("sosmed", "sosmed (master)", on("sosmed"))],
        [_toggle_button(p, p, on(p)) for p in ("ig", "fb", "tiktok")],
        [_toggle_button(p, p, on(p)) for p in ("twitter", "threads", "capcut")],
        [_toggle_button("youtube", "youtube", on("youtube")), _toggle_button("reddit", "reddit", on("reddit"))],
        [
            InlineKeyboardButton(_mark(asl == "ON") + "asl ON", callback_data="set:asl:ON"),
            InlineKeyboardButton(_mark(asl == "UMUR") + "UMUR", callback_data="set:asl:UMUR"),
            InlineKeyboardButton(_mark(asl in (None, "OFF")) + "asl OFF", callback_data="set:asl:OFF"),
        ],
        [
            InlineKeyboardButton(_mark(flags.get("spam") == "ON") + "spam ON", callback_data="set:spam:ON"),
            InlineKeyboardButton(_mark(flags.get("spam") in (None, "OFF")) + "spam OFF", callback_data="set:spam:OFF"),
            InlineKeyboardButton(_mark(flags.get("nsfw") == "ON") + "nsfw ON", callback_data="set:nsfw:ON"),
            InlineKeyboardButton(_mark(flags.get("nsfw") in (None, "OFF")) + "nsfw OFF", callback_data="set:nsfw:OFF"),
        ],
        [
            InlineKeyboardButton(_mark(day == abbr) + abbr, callback_data=f"set:en:{abbr}")
            for abbr in calendar.day_abbr[:4]
        ],
        [
            InlineKeyboardButton(_mark(day == abbr) + abbr, callback_data=f"set:en:{abbr}")
            for abbr in calendar.day_abbr[4:]
        ]
        + [InlineKeyboardButton(_mark(day is None) + "en OFF", callback_data="set:en:OFF")],
    ]
    return "\n".join(lines), InlineKeyboardMarkup(rows)


@admin_or_sudo
@requires_message
async def setting(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/setting [en|asl|spam|nsfw|sosmed] [value]`` — admins only.

    No arguments opens the interactive menu (inline keyboard); the textual
    form stays available for scripts.
    """
    runtime = get_runtime(context)
    message = update.effective_message
    chat = update.effective_chat
    args = list(context.args or [])
    if not args:
        text, markup = await build_menu(runtime, chat.id)
        await message.reply_text(text, reply_markup=markup, parse_mode="Markdown")
        return
    cmd = args[0].lower()
    if cmd == "en":
        if len(args) < 2:
            text, markup = await build_menu(runtime, chat.id)
            await message.reply_text(text, reply_markup=markup, parse_mode="Markdown")
            return
        if args[1].upper() in {"CLEAR", "OFF"}:
            await runtime.services.settings.clear_english_day(chat.id)
            await message.reply_text("sudah gak ada english day lagi. horee...")
            return
        try:
            day_name = await runtime.services.settings.set_english_day(
                chat.id, chat.type, args[1]
            )
            await message.reply_text(f"english day is set for {day_name}")
        except ValidationError as exc:
            await message.reply_text(str(exc))
        return
    if cmd in ("asl", "spam", "nsfw", "sosmed", "youtube", "reddit", *PLATFORM_FIELDS):
        if len(args) < 2:
            text, markup = await build_menu(runtime, chat.id)
            await message.reply_text(text, reply_markup=markup, parse_mode="Markdown")
            return
        try:
            await runtime.services.settings.set_flag(chat.id, chat.type, cmd, args[1])
        except ValidationError as exc:
            await message.reply_text(str(exc))
            return
        status_text = "aktif" if args[1].upper() != "OFF" else "non aktif"
        await message.reply_text(f"filter {cmd} {status_text}")
        return
    text, markup = await build_menu(runtime, chat.id)
    await message.reply_text(text, reply_markup=markup, parse_mode="Markdown")


async def setting_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle ``set:<field>:<value>`` button taps on the /setting menu."""
    query = update.callback_query
    if query is None:
        return
    runtime = get_runtime(context)
    chat = update.effective_chat
    user = update.effective_user
    if chat is None or user is None:
        await query.answer()
        return
    try:
        member = await chat.get_member(user.id)
        status = str(member.status)
    except Exception:
        logger.exception("setting_callback: could not resolve member status")
        status = ""
    is_admin = user.id in runtime.settings.sudo_ids or status in ADMIN_STATUSES
    if not is_admin:
        await query.answer("user biasa kayak kamu gak bisa suruh-suruh aku", show_alert=True)
        return
    parts = (query.data or "").split(":")
    if len(parts) != 3 or parts[0] != "set":
        await query.answer()
        return
    _, field, value = parts
    try:
        if field == "en":
            if value.upper() == "OFF":
                await runtime.services.settings.clear_english_day(chat.id)
            else:
                await runtime.services.settings.set_english_day(chat.id, chat.type, value)
        elif field in ("asl", "spam", "nsfw", "sosmed", "youtube", "reddit", *PLATFORM_FIELDS):
            await runtime.services.settings.set_flag(chat.id, chat.type, field, value)
        else:
            await query.answer("fitur tidak dikenal", show_alert=True)
            return
    except ValidationError as exc:
        await query.answer(str(exc), show_alert=True)
        return
    text, markup = await build_menu(runtime, chat.id)
    await query.answer("✅ tersimpan")
    try:
        await query.edit_message_text(text, reply_markup=markup, parse_mode="Markdown")
    except Exception:
        logger.debug("setting_callback: edit failed", exc_info=True)


async def resolve_username(bot, chat_id: int, user_id: object, user_name: object) -> str:
    """Return ``@username`` or an HTML mention linking to ``user_id``.

    Port of the legacy ``modul.setting.getUsername`` helper used by ``/qotd``.
    """
    alt = '<a href="tg://user?id=%s">@%s</a>' % (user_id, user_name)
    try:
        target_id = int(str(user_id))
    except (TypeError, ValueError):
        return alt
    candidates: list[tuple[int, int]] = []
    try:
        candidates.append((int(chat_id), target_id))
    except (TypeError, ValueError):
        pass
    candidates.append((target_id, target_id))
    for cid, uid in candidates:
        try:
            member = await bot.get_chat_member(cid, uid)
            username = getattr(member.user, "username", None)
            if username:
                return "@" + username
        except Exception:
            continue
    return alt
