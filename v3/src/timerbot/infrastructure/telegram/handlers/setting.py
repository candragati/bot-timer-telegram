"""Chat settings: ``/setting en|asl|spam|nsfw|sosmed ...`` + interactive callback menu."""
from __future__ import annotations

import calendar
import logging
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from timerbot.domain.errors import ValidationError
from timerbot.infrastructure.telegram.decorators import admin_or_sudo, requires_message
from timerbot.infrastructure.telegram.messenger import ADMIN_STATUSES
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)

#: Feature switches shown in the callback menu.
PLATFORM_FIELDS = ("ig", "fb", "tiktok", "twitter", "threads")
TOGGLE_FIELDS = ("youtube", "reddit", "asl", "spam", "nsfw") + PLATFORM_FIELDS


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
    flags = await service.all_flags(chat_id)
    day = flags.get("english_day")

    def on(field: str) -> bool:
        return flags.get(field) == "ON"

    asl = flags.get("asl")

    def state(active: bool, label: str = "ON") -> str:
        return f"✅ {label}" if active else "❌ OFF"

    lines = ["**⚙️ Setting grup ini**", "", "**📥 Auto-download**"]
    for field in ("ig", "fb", "tiktok", "twitter", "threads", "youtube", "reddit"):
        lines.append(f"• {field}: {state(on(field))}")
    lines += [
        "",
        "**🛡 Filter**",
        f"• asl: {state(asl in ('ON', 'UMUR'), asl or 'ON')}",
        f"• spam: {state(on('spam'))}",
        f"• nsfw: {state(on('nsfw'))}",
        "",
        f"**📅 English day:** {state(bool(day), day or 'ON')}",
        "",
        "Tekan tombol di bawah untuk ubah.",
    ]
    day_buttons = [
        InlineKeyboardButton(
            _mark(day == abbr) + abbr,
            callback_data=f"set:en:{'OFF' if day == abbr else abbr}",
        )
        for abbr in calendar.day_abbr
    ]
    rows = [
        [_toggle_button(p, p, on(p)) for p in ("ig", "fb", "tiktok")],
        [_toggle_button(p, p, on(p)) for p in ("twitter", "threads")],
        [_toggle_button("youtube", "youtube", on("youtube")), _toggle_button("reddit", "reddit", on("reddit"))],
        [
            InlineKeyboardButton(
                _mark(asl == "ON") + "asl",
                callback_data="set:asl:OFF" if asl == "ON" else "set:asl:ON",
            ),
            InlineKeyboardButton(
                _mark(asl == "UMUR") + "umur",
                callback_data="set:asl:OFF" if asl == "UMUR" else "set:asl:UMUR",
            ),
        ],
        [_toggle_button("spam", "spam", on("spam")), _toggle_button("nsfw", "nsfw", on("nsfw"))],
        day_buttons[:4],
        day_buttons[4:],
        [InlineKeyboardButton("✖️ close", callback_data="set:close")],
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
    if chat.type == "private":
        await message.reply_text(
            "⚠️ /setting cuma bisa dipakai di grup — settingnya per grup, bukan DM."
        )
        return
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
    if cmd in ("asl", "spam", "nsfw", "youtube", "reddit", *PLATFORM_FIELDS):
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


_ADMIN_CACHE_TTL = 60.0
_admin_cache: dict[tuple[int, int], tuple[bool, float]] = {}


async def _is_admin(chat, user, runtime) -> bool:
    """Admin/sudo check; sudo is instant, other members cached for 60 s."""
    if user.id in runtime.settings.sudo_ids:
        return True
    key = (int(chat.id), int(user.id))
    now = time.monotonic()
    cached = _admin_cache.get(key)
    if cached is not None and cached[1] > now:
        return cached[0]
    try:
        member = await chat.get_member(user.id)
        ok = str(member.status) in ADMIN_STATUSES
    except Exception:
        logger.exception("setting_callback: could not resolve member status")
        return False
    _admin_cache[key] = (ok, now + _ADMIN_CACHE_TTL)
    if len(_admin_cache) > 1024:
        _admin_cache.clear()
    return ok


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
    if chat.type == "private":
        await query.answer("setting cuma bisa dipakai di grup", show_alert=True)
        return
    data = query.data or ""
    if data == "set:close":
        if not await _is_admin(chat, user, runtime):
            await query.answer("user biasa kayak kamu gak bisa suruh-suruh aku", show_alert=True)
            return
        await query.answer("ditutup")
        try:
            text, _ = await build_menu(runtime, chat.id)
            text = text.replace("\n\nTekan tombol di bawah untuk ubah.", "")
            await query.edit_message_text(text, parse_mode="Markdown", reply_markup=None)
        except Exception:
            logger.debug("setting_callback: close edit failed", exc_info=True)
        return
    parts = data.split(":")
    if len(parts) != 3 or parts[0] != "set":
        await query.answer()
        return
    _, field, value = parts
    if field != "en" and field not in TOGGLE_FIELDS:
        await query.answer("fitur tidak dikenal", show_alert=True)
        return
    if not await _is_admin(chat, user, runtime):
        await query.answer("user biasa kayak kamu gak bisa suruh-suruh aku", show_alert=True)
        return
    # Answer before touching the database / rebuilding the menu so Telegram
    # stops the button spinner immediately.
    await query.answer("✅ tersimpan")
    try:
        if field == "en":
            if value.upper() == "OFF":
                await runtime.services.settings.clear_english_day(chat.id)
            else:
                await runtime.services.settings.set_english_day(chat.id, chat.type, value)
        else:
            await runtime.services.settings.set_flag(chat.id, chat.type, field, value)
    except ValidationError as exc:
        logger.warning("setting_callback: invalid %s=%s: %s", field, value, exc)
        return
    text, markup = await build_menu(runtime, chat.id)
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
