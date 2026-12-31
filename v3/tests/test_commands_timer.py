"""Handler-level tests for ``/set``, ``/repeat``, ``/agenda`` and ``/hapus``.

Uses lightweight fakes for Telegram objects so the full path
(handler -> application service -> SQLite repository -> kamus -> reply text)
is exercised without network access.
"""
from __future__ import annotations

import datetime
import unittest
from types import SimpleNamespace

from timerbot.application.timers import MIN_REPEAT_SECONDS
from timerbot.config import Settings
from timerbot.domain.kamus import kamus
from timerbot.domain.timeparse import format_duration
from timerbot.infrastructure.database import Database
from timerbot.infrastructure.telegram.handlers import timer as timer_handler
from timerbot.infrastructure.telegram.runtime import build_runtime


class FakeChat:
    def __init__(self, chat_id: int = -100, chat_type: str = "supergroup") -> None:
        self.id = chat_id
        self.type = chat_type
        self.title = "Grup Test"

    async def get_member(self, user_id: int):
        return SimpleNamespace(status="administrator")


class FakeUser:
    def __init__(self, user_id: int = 42, name: str = "budi") -> None:
        self.id = user_id
        self.first_name = name
        self.username = name


class FakeMessage:
    def __init__(self, text: str, chat: FakeChat, user: FakeUser) -> None:
        self.text = text
        self.chat = chat
        self.from_user = user
        self.message_id = 1
        self.reply_to_message = None
        self.replies: list[str] = []

    async def reply_text(self, text: str, **kwargs):
        self.replies.append(text)
        return FakeMessage(text, self.chat, self.from_user)


class FakeBot:
    def __init__(self) -> None:
        self.messages: list[tuple] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.messages.append((chat_id, text, kwargs))

    async def send_sticker(self, chat_id, sticker, **kwargs):
        pass

    async def ban_chat_member(self, chat_id, user_id, **kwargs):
        pass

    async def delete_message(self, chat_id, message_id):
        pass


class TimerCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = Database(":memory:")
        await self.db.connect()
        settings = Settings(token="123:TEST", db_path=":memory:")
        self.runtime = build_runtime(settings, self.db, bot=FakeBot())
        self.chat = FakeChat()

    async def asyncTearDown(self) -> None:
        await self.db.close()

    def _update(self, text: str, user_id: int = 42) -> SimpleNamespace:
        user = FakeUser(user_id)
        message = FakeMessage(text, self.chat, user)
        return SimpleNamespace(
            effective_message=message, effective_chat=self.chat, effective_user=user
        )

    def _context(self, args: list[str]) -> SimpleNamespace:
        return SimpleNamespace(
            args=args,
            bot=FakeBot(),
            application=SimpleNamespace(bot_data={"runtime": self.runtime}),
        )

    async def _pending(self, user_id: int = 42):
        entries = await self.runtime.services.timers.agenda(-100, user_id)
        return [entry.timer for entry in entries]

    async def test_set_schedules_timer(self) -> None:
        update = self._update("/set 5m halo semua")
        await timer_handler.set_timer(update, self._context(["5m", "halo", "semua"]))
        timer = (await self._pending())[0]
        self.assertEqual(timer.pesan, "halo semua")
        self.assertFalse(timer.is_repeating)
        self.assertIn(timer.waktu, update.effective_message.replies[0])

    async def test_repeat_schedules_recurring_timer(self) -> None:
        update = self._update("/repeat 2m minum obat")
        await timer_handler.repeat(update, self._context(["2m", "minum", "obat"]))
        timer = (await self._pending())[0]
        self.assertEqual(timer.repeat_seconds, 120)
        self.assertEqual(timer.pesan, "minum obat")
        expected = kamus("repeat_set") % (
            timer.id, timer.waktu, format_duration(120), timer.id
        )
        self.assertEqual(update.effective_message.replies[-1], expected)
        self.assertIn("#%s" % timer.id, expected)

    async def test_repeat_interval_guards(self) -> None:
        update = self._update("/repeat 1s x")
        await timer_handler.repeat(update, self._context(["1s", "x"]))
        self.assertEqual(
            update.effective_message.replies[-1],
            kamus("repeat_terlalu_cepat") % MIN_REPEAT_SECONDS,
        )
        update = self._update("/repeat 2m")
        await timer_handler.repeat(update, self._context(["2m"]))
        self.assertEqual(update.effective_message.replies[-1], kamus("repeat_kosong"))
        self.assertEqual(await self._pending(), [])

    async def test_repeat_limit_message(self) -> None:
        for index in range(10):
            await self.runtime.services.timers.schedule_repeat(
                chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi",
                interval_seconds=60, pesan=f"r{index}",
            )
        update = self._update("/repeat 2m extra")
        await timer_handler.repeat(update, self._context(["2m", "extra"]))
        self.assertEqual(update.effective_message.replies[-1], kamus("repeat_limit") % 10)

    async def test_agenda_lists_ids_and_repeat_marker(self) -> None:
        await self.runtime.services.timers.schedule(
            chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi",
            due_seconds=600, pesan="sekali",
        )
        repeating = await self.runtime.services.timers.schedule_repeat(
            chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi",
            interval_seconds=120, pesan="ulang",
        )
        update = self._update("/agenda")
        await timer_handler.agenda(update, self._context([]))
        reply = update.effective_message.replies[-1]
        self.assertIn("#1", reply)
        self.assertIn("#%s" % repeating.id, reply)
        self.assertIn("sekali", reply)
        self.assertIn("ulang", reply)
        self.assertIn("2m", reply)
        self.assertIn(kamus("repeat_label") % "2m", reply)

    async def test_agenda_empty(self) -> None:
        update = self._update("/agenda")
        await timer_handler.agenda(update, self._context([]))
        self.assertEqual(update.effective_message.replies[-1], kamus("jadwal_kosong"))

    async def test_hapus_deletes_own_timer_only(self) -> None:
        await self.runtime.services.timers.schedule(
            chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi",
            due_seconds=600, pesan="halo",
        )
        other = self._update("/hapus 1", user_id=7)
        await timer_handler.hapus(other, self._context(["1"]))
        self.assertEqual(
            other.effective_message.replies[-1], kamus("hapus_tidak_ketemu") % 1
        )
        self.assertEqual(len(await self._pending()), 1)

        owner = self._update("/hapus 1")
        await timer_handler.hapus(owner, self._context(["1"]))
        self.assertEqual(owner.effective_message.replies[-1], kamus("hapus_ok") % 1)
        self.assertEqual(await self._pending(), [])

    async def test_hapus_usage_errors(self) -> None:
        update = self._update("/hapus")
        await timer_handler.hapus(update, self._context([]))
        self.assertEqual(update.effective_message.replies[-1], kamus("hapus_usage"))
        update = self._update("/hapus abc")
        await timer_handler.hapus(update, self._context(["abc"]))
        self.assertEqual(update.effective_message.replies[-1], kamus("hapus_id_invalid"))

    async def test_hapus_all_requires_confirmation(self) -> None:
        for index in range(2):
            await self.runtime.services.timers.schedule(
                chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi",
                due_seconds=600, pesan=f"t{index}",
            )
        update = self._update("/hapus all")
        await timer_handler.hapus(update, self._context(["all"]))
        self.assertEqual(
            update.effective_message.replies[-1], kamus("hapus_semua_konfirmasi") % 2
        )
        self.assertEqual(len(await self._pending()), 2)

        confirm = self._update("/hapus all ya")
        await timer_handler.hapus(confirm, self._context(["all", "ya"]))
        self.assertEqual(confirm.effective_message.replies[-1], kamus("hapus_semua_ok") % 2)
        self.assertEqual(await self._pending(), [])

    async def test_hapus_stops_repeating_timer(self) -> None:
        repeating = await self.runtime.services.timers.schedule_repeat(
            chat_id=-100, chat_type="supergroup", user_id=42, user_name="budi",
            interval_seconds=60, pesan="ulang",
        )
        update = self._update("/hapus %s" % repeating.id)
        await timer_handler.hapus(update, self._context([str(repeating.id)]))
        self.assertEqual(
            update.effective_message.replies[-1], kamus("hapus_ok") % repeating.id
        )
        later = datetime.datetime.now() + datetime.timedelta(hours=1)
        self.assertEqual(await self.runtime.services.timers.due(later), [])


if __name__ == "__main__":
    unittest.main()
