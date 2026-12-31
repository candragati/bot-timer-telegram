"""English-day enforcement use case (message handler group 2)."""
from __future__ import annotations

import datetime
import logging
import random

from timerbot.application.settings import SettingsService
from timerbot.domain.ports import (
    BlacklistRepositoryPort,
    LanguageDetectorPort,
    MessengerPort,
)
from timerbot.domain.text import clean_text_for_detection

logger = logging.getLogger(__name__)

TEXTS = (
    "Please use only English in Sunday.",
    "Its seems you didnt read the rules",
    "Dont forget to use English today",
    "Please read our rules!",
    "Just one day to use english",
    "Should i kick your ass?",
    "If you join this group, you must follow our rules",
    "Use english, and i will stop reply your chat again",
    "Hmm.... you dont speak english. Its sunday!",
    "Pak, pake english pak",
    "Speak english mblo",
)


def english_day_window(message_date: datetime.datetime) -> tuple[str, str]:
    """Return ``(YYYY-MM-DD, weekday_abbr)`` in WIB (UTC+7) for message time."""
    local = message_date + datetime.timedelta(hours=7)
    return local.strftime("%Y-%m-%d"), local.strftime("%a")


class EnglishDayService:
    """Warns, then mutes members who do not speak English on the English day."""

    def __init__(
        self,
        settings: SettingsService,
        blacklist: BlacklistRepositoryPort,
        language: LanguageDetectorPort,
        messenger: MessengerPort,
    ) -> None:
        self._settings = settings
        self._blacklist = blacklist
        self._language = language
        self._messenger = messenger

    async def process(
        self,
        *,
        chat_id: int,
        chat_type: str,
        user_id: int,
        user_name: str,
        text: str | None,
        message_date: datetime.datetime,
        message_id: int,
    ) -> None:
        """Apply the English-day rules to one message (sends its own replies)."""
        try:
            english_day = await self._settings.english_day(chat_id)
            if not english_day or text is None:
                return
            tanggal, hari = english_day_window(message_date)
            cleaned = clean_text_for_detection(text)
            if not cleaned.strip():
                return
            try:
                language = await self._language.detect(cleaned)
            except Exception:
                logger.debug("language detection failed", exc_info=True)
                return
            if not language or hari != english_day or language == "en":
                return

            entry = await self._blacklist.get_entry(chat_id, user_id, tanggal)
            if entry is None:
                await self._blacklist.add_entry(chat_id, chat_type, user_id, user_name, tanggal)
                await self._messenger.send_message(
                    chat_id, random.choice(TEXTS), reply_to_message_id=message_id
                )
                return
            mute_count = entry[1]
            if mute_count < 3:
                await self._blacklist.increment_mute(chat_id, user_id, tanggal)
                sisa = 2 - mute_count
                is_admin = bool(await self._messenger.is_admin(chat_id, user_id))
                if sisa == 0:
                    if is_admin:
                        text_out = "Your next-non-english chat will be deleted."
                    else:
                        text_out = (
                            "Your next-non-english chat will make you muted to this group "
                            "for 24 hours."
                        )
                else:
                    text_out = "You have %s remaining" % sisa
                await self._messenger.send_message(
                    chat_id, text_out, reply_to_message_id=message_id
                )
                return
            if mute_count != 3:
                return
            if await self._messenger.is_admin(chat_id, user_id):
                try:
                    await self._messenger.delete_message(chat_id, message_id)
                except Exception:
                    await self._messenger.send_message(
                        chat_id, "Gak bisa di delete nih", reply_to_message_id=message_id
                    )
                return
            mute_until = datetime.datetime.now() + datetime.timedelta(hours=24)
            tanggal_mute = mute_until.strftime("%Y-%m-%d %H:%M:%S")
            await self._blacklist.set_mute_until(tanggal_mute, chat_id, user_id, tanggal)
            await self._messenger.restrict_member(chat_id, user_id, mute_until)
            await self._messenger.send_message(
                chat_id,
                "Restricted until {}!".format(tanggal_mute),
                reply_to_message_id=message_id,
            )
        except Exception:
            logger.exception("english-day enforcement failed")
