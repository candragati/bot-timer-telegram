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

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from timerbot.infrastructure.telegram.decorators import requires_message

RICH_HTML = (
    "<b>Rich HTML demo</b>\n"
    "<i>italic</i> · <u>underline</u> · <s>strike</s> · <code>inline code</code>\n"
    "<a href=\"https://core.telegram.org/bots/api\">link</a> · <tg-spoiler>spoiler</tg-spoiler>\n"
    "<pre>preformatted block</pre>"
    "<blockquote>blockquote</blockquote>"
    "<blockquote expandable>expandable quote: tap to open the hidden part</blockquote>"
)


@requires_message
async def rich_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/ex_rich_text`` — HTML formatting supported by Bot API 10.x."""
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
