"""Tests for the per-user message cooldown gate (handler group -1)."""
from __future__ import annotations

import pathlib
import tempfile
import unittest
from types import SimpleNamespace

from telegram.ext import ApplicationHandlerStop, MessageHandler

from timerbot.app import build_application
from timerbot.config import Settings, load_settings
from timerbot.infrastructure.telegram.cooldown import (
    MessageCooldown,
    make_message_cooldown_gate,
)
from tests.support import FakeUser, make_update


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


class MessageCooldownGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_burst_from_one_user_only_first_message_passes(self) -> None:
        clock = FakeClock()
        gate = make_message_cooldown_gate(MessageCooldown(3.0, clock=clock))
        user = FakeUser(user_id=555)
        first = make_update("/ping", user=user)
        second = make_update("/status", user=user)
        await gate(first, SimpleNamespace())
        with self.assertRaises(ApplicationHandlerStop):
            await gate(second, SimpleNamespace())
        clock.advance(3.0)
        await gate(second, SimpleNamespace())

    async def test_other_user_is_not_blocked(self) -> None:
        gate = make_message_cooldown_gate(
            MessageCooldown(3.0, clock=FakeClock())
        )
        await gate(make_update("/ping", user=FakeUser(user_id=1)), SimpleNamespace())
        await gate(make_update("/ping", user=FakeUser(user_id=2)), SimpleNamespace())

    async def test_channel_post_falls_back_to_sender_chat_key(self) -> None:
        gate = make_message_cooldown_gate(
            MessageCooldown(3.0, clock=FakeClock())
        )
        update = SimpleNamespace(
            effective_user=None,
            effective_message=SimpleNamespace(sender_chat=SimpleNamespace(id=-555)),
            effective_chat=SimpleNamespace(id=-100),
        )
        await gate(update, SimpleNamespace())
        with self.assertRaises(ApplicationHandlerStop):
            await gate(update, SimpleNamespace())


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


class MessageCooldownRegistrationTests(unittest.TestCase):
    def test_gate_is_registered_in_group_minus_one_first(self) -> None:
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
            gate_handlers = application.handlers[-1]
            self.assertEqual(len(gate_handlers), 1)
            self.assertIsInstance(gate_handlers[0], MessageHandler)
            cooldown = application.bot_data["message_cooldown"]
            self.assertIsInstance(cooldown, MessageCooldown)
            self.assertEqual(cooldown.window_seconds, 4.5)
            # group -1 must be the first group PTB iterates
            self.assertEqual(next(iter(application.handlers)), -1)


if __name__ == "__main__":
    unittest.main()
