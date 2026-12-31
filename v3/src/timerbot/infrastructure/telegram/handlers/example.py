"""Demo commands for newer Telegram Bot API features (Bot API 10.x, PTB 22.x).

Each command replies with a small self-contained example so a chat admin can
check which client features render correctly:

``/ex_rich_text``  bold/italic/code/pre/blockquote expandable + math + links
``/ex_button``     inline keyboard (callback + url) and a callback handler
``/ex_markup``     message entities sent without parse_mode
``/ex_poll``       native poll
``/ex_dice``       animated dice
``/ex_location``   map pin
"""
from __future__ import annotations

import logging

import httpx
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from timerbot.botapi import bot_api_base
from timerbot.infrastructure.telegram.decorators import requires_message
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)

#: Bot API 10.1 ``sendRichMessage`` demo payloads (InputRichMessage: exactly one
#: of ``html``, ``markdown`` or ``blocks``).
RICH_MARKDOWN = (
    "**Rich Markdown demo**\n\n"
    "| Fitur | Status |\n"
    "| :--- | :--- |\n"
    "| Tabel | ✅ |\n"
    "| Math | $E = mc^2$ |\n\n"
    "<details><summary>Detail</summary>Isi tersembunyi di dalam tray</details>"
)
RICH_HTML_RICH = (
    "<b>Rich HTML demo</b>\n"
    "<i>italic</i> · <code>code</code> · <tg-spoiler>spoiler</tg-spoiler>"
)

RICH_HTML = (
    "<b>Rich HTML demo</b>\n"
    "<i>italic</i> · <u>underline</u> · <s>strike</s> · <code>inline code</code>\n"
    "<a href=\"https://core.telegram.org/bots/api\">link</a> · <tg-spoiler>spoiler</tg-spoiler>\n"
    "<pre>preformatted block</pre>"
    "<blockquote>blockquote</blockquote>"
    "<blockquote expandable>expandable quote: tap to open the hidden part</blockquote>"
)


async def _send_rich(update: Update, context: ContextTypes.DEFAULT_TYPE, rich: dict) -> dict | None:
    """POST to Bot API 10.1 ``sendRichMessage`` (token from ``settings.token``).

    Returns the API result on success, ``None`` on failure (the caller shows a
    short error); the token never leaves the process in logs.
    """
    message = update.effective_message
    settings = get_runtime(context).settings
    url = f"{bot_api_base(settings.bot_api_url)}{settings.token}/sendRichMessage"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url, json={"chat_id": message.chat.id, "rich_message": rich}
            )
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("sendRichMessage failed: %s", exc)
        await message.reply_text("sendRichMessage gagal: %s" % exc)
        return None
    if not data.get("ok"):
        await message.reply_text("sendRichMessage ditolak: %s" % data.get("description"))
        return None
    return data.get("result")


@requires_message
async def rich_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/ex_rich_text`` — Bot API 10.1 ``sendRichMessage`` with Markdown."""
    await _send_rich(update, context, {"markdown": RICH_MARKDOWN})


@requires_message
async def rich_html(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/ex_rich_html`` — Bot API 10.1 ``sendRichMessage`` with HTML."""
    await _send_rich(update, context, {"html": RICH_HTML_RICH})


@requires_message
async def rich_html_legacy(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/ex_html`` — classic ``parse_mode=HTML`` message (works on older clients)."""
    message = update.effective_message
    await message.reply_text(RICH_HTML, parse_mode=ParseMode.HTML)


@requires_message
async def button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/ex_button`` — inline keyboard with callback and URL buttons."""
    message = update.effective_message
    keyboard = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("✅ Callback", callback_data="ex:ok")],
            [InlineKeyboardButton("❌ Callback with arg", callback_data="ex:arg:42")],
            [InlineKeyboardButton("🌐 Bot API docs", url="https://core.telegram.org/bots/api")],
        ]
    )
    await message.reply_text("Inline keyboard demo — tap a button:", reply_markup=keyboard)


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Answer ``/ex_button`` callback queries with a short toast + message."""
    query = update.callback_query
    if query is None:
        return
    data = query.data or ""
    if data == "ex:ok":
        await query.answer("Callback received ✅")
    elif data.startswith("ex:arg:"):
        await query.answer(f"Callback arg: {data.split(':', 2)[2]}")
    else:
        await query.answer()


@requires_message
async def markup(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/ex_markup`` — entities built without parse_mode (legacy Markdown)."""
    message = update.effective_message
    await message.reply_text(
        "*bold* _italic_ `code` ```pre``` [link](https://core.telegram.org/bots/api)",
        parse_mode=ParseMode.MARKDOWN,
    )


@requires_message
async def poll(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/ex_poll`` — native poll."""
    message = update.effective_message
    await context.bot.send_poll(
        chat_id=message.chat.id,
        question="Demo poll: fitur Telegram mana yang berfungsi?",
        options=["Rich HTML", "Inline button", "Poll", "Dice"],
        is_anonymous=False,
        allows_multiple_answers=True,
    )


@requires_message
async def dice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/ex_dice`` — animated dice."""
    message = update.effective_message
    await context.bot.send_dice(chat_id=message.chat.id, emoji="🎲")


@requires_message
async def location(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/ex_location`` — map pin."""
    message = update.effective_message
    await context.bot.send_location(chat_id=message.chat.id, latitude=-6.2088, longitude=106.8456)
