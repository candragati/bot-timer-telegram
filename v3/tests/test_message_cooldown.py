"""Tests for the per-user message gate: cooldown + FIFO queue."""
from __future__ import annotations

import asyncio
import pathlib
import tempfile
import unittest

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    MessageHandler,
    filters,
)

from timerbot.app import build_application
from timerbot.config import Settings, load_settings
from timerbot.infrastructure.telegram.cooldown import (
    GATE_KEY,
    MessageCooldown,
    MessageGate,
    QueueApplication,
)


class FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class MessageCooldownUnitTests(unittest.TestCase):
    def test_disabled_window_allows_everything(self) -> None:
        cooldown = MessageCooldown(0, clock=FakeClock())
        self.assertTrue(cooldown.allow(1))
        self.assertTrue(cooldown.allow(1))

    def test_second_message_inside_window_is_dropped(self) -> None:
        clock = FakeClock()
        cooldown = MessageCooldown(3.0, clock=clock)
        self.assertTrue(cooldown.allow(7))
        self.assertFalse(cooldown.allow(7))
        clock.advance(2.9)
        self.assertFalse(cooldown.allow(7))
        clock.advance(0.2)
        self.assertTrue(cooldown.allow(7))
        self.assertFalse(cooldown.allow(7))

    def test_cooldown_is_per_user(self) -> None:
        cooldown = MessageCooldown(3.0, clock=FakeClock())
        self.assertTrue(cooldown.allow(1))
        self.assertTrue(cooldown.allow(2))
        self.assertFalse(cooldown.allow(1))
        self.assertFalse(cooldown.allow(2))


def message_update(app, update_id: int, text: str, user_id: int = 5) -> Update:
    return Update.de_json(
        {
            "update_id": update_id,
            "message": {
                "message_id": update_id,
                "date": 0,
                "chat": {"id": -100, "type": "supergroup"},
                "from": {"id": user_id, "is_bot": False, "first_name": "a"},
                "text": text,
            },
        },
        app.bot,
    )


def callback_update(app, update_id: int, data: str = "x", user_id: int = 5) -> Update:
    return Update.de_json(
        {
            "update_id": update_id,
            "callback_query": {
                "id": str(update_id),
                "from": {"id": user_id, "is_bot": False, "first_name": "a"},
                "chat_instance": "ci",
                "data": data,
                "message": {
                    "message_id": 100 + update_id,
                    "date": 0,
                    "chat": {"id": -100, "type": "supergroup"},
                    "from": {"id": 9, "is_bot": True, "first_name": "bot"},
                    "text": "menu",
                },
            },
        },
        app.bot,
    )


def build_queue_app(window: float, *, clock=None) -> QueueApplication:
    app = (
        ApplicationBuilder()
        .token("123:TEST")
        .application_class(QueueApplication)
        .build()
    )
    cooldown = MessageCooldown(window, clock=clock) if clock else MessageCooldown(window)
    app.bot_data[GATE_KEY] = MessageGate(cooldown)
    app._initialized = True
    return app


class MessageGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_burst_of_same_command_serves_only_first_message(self) -> None:
        app = build_queue_app(3.0)
        seen: list[str] = []

        async def record(update, context):
            seen.append(update.effective_message.text)

        app.add_handler(MessageHandler(filters.ALL, record))
        await app.process_update(message_update(app, 1, "/ping one"))
        await app.process_update(message_update(app, 2, "/ping two"))
        await app.process_update(message_update(app, 3, "/ping three", user_id=6))
        self.assertEqual(seen, ["/ping one", "/ping three"])

    async def test_different_commands_from_same_user_are_independent(self) -> None:
        app = build_queue_app(3.0)
        seen: list[str] = []

        async def record(update, context):
            seen.append(update.effective_message.text)

        app.add_handler(MessageHandler(filters.ALL, record))
        await app.process_update(message_update(app, 1, "/ping"))
        await app.process_update(message_update(app, 2, "/status"))
        await app.process_update(message_update(app, 3, "/ping again"))
        self.assertEqual(seen, ["/ping", "/status"])

    async def test_command_mention_suffix_shares_the_same_bucket(self) -> None:
        app = build_queue_app(3.0)
        seen: list[str] = []

        async def record(update, context):
            seen.append(update.effective_message.text)

        app.add_handler(MessageHandler(filters.ALL, record))
        await app.process_update(message_update(app, 1, "/ping@testbot one"))
        await app.process_update(message_update(app, 2, "/ping two"))
        self.assertEqual(seen, ["/ping@testbot one"])

    async def test_message_after_cooldown_queues_until_previous_update_finishes(self) -> None:
        app = build_queue_app(0.05)
        events: list[str] = []

        async def handler(update, context):
            text = update.effective_message.text
            events.append("start:" + text)
            if text == "/slow first":
                await asyncio.sleep(0.25)
            events.append("end:" + text)

        app.add_handler(MessageHandler(filters.ALL, handler))
        slow = asyncio.create_task(
            app.process_update(message_update(app, 1, "/slow first"))
        )
        await asyncio.sleep(0.08)  # cooldown elapsed, slow still running
        quick = asyncio.create_task(
            app.process_update(message_update(app, 2, "/slow second"))
        )
        await asyncio.sleep(0.05)
        self.assertEqual(events, ["start:/slow first"])  # queued, not started yet
        await slow
        await quick
        self.assertEqual(
            events,
            [
                "start:/slow first",
                "end:/slow first",
                "start:/slow second",
                "end:/slow second",
            ],
        )

    async def test_different_command_runs_while_slow_command_is_busy(self) -> None:
        app = build_queue_app(3.0)
        events: list[str] = []
        release = asyncio.Event()

        async def handler(update, context):
            text = update.effective_message.text
            events.append("start:" + text)
            if text == "/slow":
                await release.wait()
            events.append("end:" + text)

        app.add_handler(MessageHandler(filters.ALL, handler))
        slow = asyncio.create_task(app.process_update(message_update(app, 1, "/slow")))
        await asyncio.sleep(0.01)
        await app.process_update(message_update(app, 2, "/status"))
        self.assertEqual(events, ["start:/slow", "start:/status", "end:/status"])
        release.set()
        await slow
        self.assertEqual(
            events, ["start:/slow", "start:/status", "end:/status", "end:/slow"]
        )

    async def test_other_user_runs_while_first_user_is_busy(self) -> None:
        app = build_queue_app(0.05)
        events: list[str] = []
        release = asyncio.Event()

        async def handler(update, context):
            text = update.effective_message.text
            events.append("start:" + text)
            if text == "/slow one":
                await release.wait()
            events.append("end:" + text)

        app.add_handler(MessageHandler(filters.ALL, handler))
        slow = asyncio.create_task(
            app.process_update(message_update(app, 1, "/slow one", user_id=1))
        )
        await asyncio.sleep(0.01)
        await app.process_update(message_update(app, 2, "/slow two", user_id=2))
        self.assertEqual(events, ["start:/slow one", "start:/slow two", "end:/slow two"])
        release.set()
        await slow
        self.assertEqual(
            events,
            ["start:/slow one", "start:/slow two", "end:/slow two", "end:/slow one"],
        )

    async def test_queue_is_capped_per_user_and_command(self) -> None:
        app = build_queue_app(0.0)  # cooldown off: only the queue cap applies
        events: list[str] = []
        release = asyncio.Event()

        async def handler(update, context):
            text = update.effective_message.text
            events.append("start:" + text)
            if text == "/slow 0":
                await release.wait()
            events.append("end:" + text)

        app.add_handler(MessageHandler(filters.ALL, handler))
        first = asyncio.create_task(
            app.process_update(message_update(app, 1, "/slow 0"))
        )
        await asyncio.sleep(0.01)
        queued = [
            asyncio.create_task(
                app.process_update(message_update(app, i, f"/slow {i - 1}"))
            )
            for i in range(2, 8)  # 6 more: 4 fit (running + 4 = MAX_PENDING 5)
        ]
        await asyncio.sleep(0.01)
        self.assertEqual(events, ["start:/slow 0"])
        release.set()
        await asyncio.gather(first, *queued)
        starts = [event for event in events if event.startswith("start:")]
        self.assertEqual(
            starts,
            [
                "start:/slow 0",
                "start:/slow 1",
                "start:/slow 2",
                "start:/slow 3",
                "start:/slow 4",
            ],
        )
        self.assertEqual(events[-1], "end:/slow 4")

    async def test_callback_queries_bypass_the_gate(self) -> None:
        app = build_queue_app(60.0)
        seen: list[str] = []

        async def on_callback(update, context):
            seen.append(update.callback_query.data)

        app.add_handler(CallbackQueryHandler(on_callback, pattern=r"^x"))
        await app.process_update(callback_update(app, 1))
        await app.process_update(callback_update(app, 2))
        self.assertEqual(seen, ["x", "x"])

    async def test_callback_runs_even_after_recent_message_from_same_user(self) -> None:
        app = build_queue_app(60.0)
        seen: list[str] = []

        async def on_message(update, context):
            seen.append("msg:" + update.effective_message.text)

        async def on_callback(update, context):
            seen.append("cb:" + update.callback_query.data)

        app.add_handler(MessageHandler(filters.ALL, on_message))
        app.add_handler(CallbackQueryHandler(on_callback, pattern=r"^x"))
        await app.process_update(message_update(app, 1, "/ping"))
        await app.process_update(callback_update(app, 2))
        await app.process_update(callback_update(app, 3))
        self.assertEqual(seen, ["msg:/ping", "cb:x", "cb:x"])


class MessageCooldownConfigTests(unittest.TestCase):
    def _settings(self, **env: str) -> Settings:
        return load_settings(
            {"TOKEN": "1:T", **env}, env_file=pathlib.Path("/nonexistent")
        )

    def test_default_is_three_seconds(self) -> None:
        self.assertEqual(self._settings().message_cooldown_seconds, 3.0)

    def test_env_override(self) -> None:
        self.assertEqual(
            self._settings(MESSAGE_COOLDOWN_SECONDS="5").message_cooldown_seconds, 5.0
        )

    def test_zero_disables(self) -> None:
        self.assertEqual(
            self._settings(MESSAGE_COOLDOWN_SECONDS="0").message_cooldown_seconds, 0.0
        )

    def test_negative_and_invalid_values(self) -> None:
        self.assertEqual(
            self._settings(MESSAGE_COOLDOWN_SECONDS="-2").message_cooldown_seconds, 0.0
        )
        self.assertEqual(
            self._settings(MESSAGE_COOLDOWN_SECONDS="abc").message_cooldown_seconds, 3.0
        )


class MessageGateRegistrationTests(unittest.TestCase):
    def test_application_is_queue_application_with_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            settings = Settings(
                token="123:TEST",
                base_dir=base,
                db_path=base / "database",
                log_dir=base / "logs",
                gambar_dir=base / "gambar",
                static_dir=base / "static",
                message_cooldown_seconds=4.5,
            )
            application = build_application(settings)
            self.assertIsInstance(application, QueueApplication)
            gate = application.bot_data[GATE_KEY]
            self.assertIsInstance(gate, MessageGate)
            self.assertEqual(gate.cooldown.window_seconds, 4.5)
            # the gate is not a handler group: groups start at 0 again
            self.assertEqual(next(iter(application.handlers)), 0)


if __name__ == "__main__":
    unittest.main()
