"""Throttled live-editing status message for long-running admin commands.

``/bash`` streams command output while it runs. Telegram rate-limits edits
(about one message edit per second per chat, plus flood penalties for bursts),
so edits are throttled to ``interval`` seconds and skipped when the rendered
text did not change. Rich messages (Bot API 10.1 ``sendRichMessage`` /
``editMessageText.rich_message``) allow 32 768 characters, which is why the
live view uses them and falls back to a plain message only when the server
rejects rich messages.
"""
from __future__ import annotations

import logging
import time
from typing import Any

from timerbot.infrastructure.telegram.rich import (
    RICH_TEXT_LIMIT,
    edit_rich,
    send_rich_message,
)

logger = logging.getLogger(__name__)

#: Minimum seconds between two edits of the same message (flood protection).
DEFAULT_EDIT_INTERVAL = 3.0
#: Tail of the output kept in the live view (the newest lines win).
DEFAULT_VISIBLE_CHARS = 24000


def tail_text(text: str, limit: int = DEFAULT_VISIBLE_CHARS) -> str:
    """Keep the last ``limit`` characters (the newest output)."""
    if len(text) <= limit:
        return text
    return "… (dipotong)\n" + text[-limit:]


def code_block(text: str) -> str:
    """Wrap ``text`` in a Markdown code fence that cannot be closed early."""
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}\n{text}\n{fence}"


class LiveRichMessage:
    """A status message edited in place while a command runs.

    ``start`` sends the first render (rich, falling back to plain), ``update``
    edits it at most once per ``interval`` seconds, ``finish`` forces the final
    render. ``dropped`` counts updates suppressed by the throttle so tests can
    assert the flood protection works.
    """

    def __init__(
        self,
        context: Any,
        chat_id: int,
        *,
        reply_to: int | None = None,
        anchor: Any = None,
        interval: float = DEFAULT_EDIT_INTERVAL,
        use_rich: bool = True,
    ) -> None:
        self._context = context
        self.chat_id = chat_id
        self.reply_to = reply_to
        self.anchor = anchor
        self.interval = interval
        self.use_rich = use_rich
        self.message: Any = None
        self.message_id: int | None = None
        self.edits = 0
        self.dropped = 0
        self.failed = 0
        self.markdown = ""
        self._last_edit = 0.0
        self._last_sent = ""

    # -- sending ---------------------------------------------------------
    async def start(self, markdown: str) -> None:
        self.markdown = markdown
        if self.use_rich:
            ok, detail, message_id = await send_rich_message(
                self._context, self.chat_id, markdown=markdown
            )
            if ok and message_id is not None:
                self.message_id = message_id
                self._last_edit = time.monotonic()
                self._last_sent = markdown
                return
            logger.warning("live rich message rejected (%s); using plain message", detail)
            self.use_rich = False
        await self._plain_start(markdown)

    async def _plain_start(self, markdown: str) -> None:
        """Send the initial message as regular Telegram text.

        ``anchor`` (normally the user's command message, which also carries the
        command's ``reply_to_message_id``) gives the plain path the same
        reply-chain placement as the rich path.
        """
        if self.anchor is not None:
            sent = await self.anchor.reply_text(markdown)
        else:
            kwargs: dict[str, Any] = {"chat_id": self.chat_id, "text": markdown}
            if self.reply_to is not None:
                kwargs["reply_to_message_id"] = self.reply_to
            sent = await self._context.bot.send_message(**kwargs)
        self.message = sent
        self.message_id = getattr(sent, "message_id", None)
        self._last_edit = time.monotonic()
        self._last_sent = markdown

    # -- editing ---------------------------------------------------------
    async def update(self, markdown: str, *, force: bool = False) -> bool:
        """Edit the message, honouring the throttle unless ``force`` is set."""
        self.markdown = markdown
        now = time.monotonic()
        if not force and now - self._last_edit < self.interval:
            self.dropped += 1
            return False
        if markdown == self._last_sent:
            return False
        self._last_edit = now
        if self.use_rich and self.message_id is not None:
            ok, detail = await edit_rich(
                self._context, self.chat_id, self.message_id, markdown=markdown
            )
            if ok:
                self._last_sent = markdown
                self.edits += 1
                return True
            logger.warning("live rich edit failed (%s); retrying as plain text", detail)
            self.use_rich = False
        if self.message_id is None:
            return False
        try:
            await self._context.bot.edit_message_text(
                chat_id=self.chat_id, message_id=self.message_id, text=markdown
            )
        except Exception as exc:  # noqa: BLE001 - Telegram errors are not fatal here
            if "not modified" in str(exc).lower():
                self._last_sent = markdown
                return False
            self.failed += 1
            logger.warning("live plain edit failed: %s", exc)
            return False
        self._last_sent = markdown
        self.edits += 1
        return True

    async def finish(self, markdown: str) -> bool:
        """Force the final render (never throttled)."""
        return await self.update(markdown, force=True)

    async def delete(self) -> None:
        if self.message_id is None:
            return
        try:
            await self._context.bot.delete_message(
                chat_id=self.chat_id, message_id=self.message_id
            )
        except Exception:  # noqa: BLE001 - best effort cleanup
            pass


def clamp_rich(markdown: str, limit: int = RICH_TEXT_LIMIT) -> str:
    """Hard cap at the Bot API rich message limit (32 768 characters)."""
    if len(markdown) <= limit:
        return markdown
    return markdown[: limit - 20].rstrip() + "\n… (dipotong)"
