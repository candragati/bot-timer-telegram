"""Shared offline test harness: fake Telegram objects + in-memory runtime.

Handlers run against the real Runtime (SQLite in :memory:, real services and
repositories) with the network integrations replaced by async stubs, so a
handler -> service -> repository -> reply path is exercised without Telegram or
HTTP access.
"""
from __future__ import annotations

import datetime
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from timerbot.config import Settings
from timerbot.infrastructure.database import Database
from timerbot.infrastructure.telegram.runtime import Runtime, build_runtime


class FakeChat:
    def __init__(self, chat_id: int = -100, chat_type: str = "supergroup") -> None:
        self.id = chat_id
        self.type = chat_type
        self.title = "Grup Test"

    async def get_member(self, user_id: int):
        return SimpleNamespace(status="administrator", user=SimpleNamespace(id=user_id))


class FakeUser:
    def __init__(self, user_id: int = 42, name: str = "budi") -> None:
        self.id = user_id
        self.first_name = name
        self.username = name
        self.last_name = None
        self.language_code = "id"
        self.is_bot = False
        self.full_name = name

    def __str__(self) -> str:
        return self.username or self.first_name


class FakeMessage:
    """Minimal telegram.Message stand-in that records every reply."""

    def __init__(
        self,
        text: str | None,
        chat: FakeChat,
        user: FakeUser,
        *,
        message_id: int = 1,
        via_bot: Any = None,
        **extra: Any,
    ) -> None:
        self.text = text
        self.caption = extra.pop("caption", None)
        self.chat = chat
        self.from_user = user
        self.sender_chat = extra.pop("sender_chat", None)
        self.via_bot = via_bot
        self.message_id = message_id
        self.date = datetime.datetime.now(datetime.timezone.utc)
        self.reply_to_message: FakeMessage | None = extra.pop("reply_to_message", None)
        self.new_chat_members = extra.pop("new_chat_members", None)
        self.deleted = False
        # Telegram message media attributes (None unless overridden)
        for attr in (
            "photo", "video", "audio", "voice", "document", "sticker", "animation",
            "video_note", "contact", "location", "entities", "caption_entities",
            "forward_origin", "forward_from", "forward_from_chat", "forward_sender_name",
            "forward_date", "poll", "dice",
        ):
            setattr(self, attr, extra.pop(attr, None))
        self.edits: list[str] = []
        self.replies: list[str] = []
        self.reply_kwargs: list[dict[str, Any]] = []
        self.documents: list[tuple] = []
        self.stickers: list[tuple] = []
        self.replies_to: list[Any] = []
        for key, value in extra.items():
            setattr(self, key, value)

    def _record(self, text: str, kwargs: dict[str, Any], **meta: Any) -> "FakeMessage":
        self.replies.append(text)
        self.reply_kwargs.append(kwargs)
        sent = FakeMessage(text, self.chat, self.from_user, **meta)
        self.replies_to.append(sent)
        return sent

    async def reply_text(self, text: str, **kwargs: Any):
        return self._record(text, kwargs)

    async def reply_html(self, text: str, **kwargs: Any):
        return self._record(text, {**kwargs, "parse_mode": "HTML"})

    async def reply_document(self, document: Any, **kwargs: Any):
        self.documents.append((document, kwargs))
        return self._record(f"[document]{kwargs.get('caption', '')}", kwargs)

    async def reply_sticker(self, sticker: Any, **kwargs: Any):
        self.stickers.append((sticker, kwargs))
        return self._record("[sticker]", kwargs)

    async def reply_photo(self, photo: Any, **kwargs: Any):
        return self._record(f"[photo]{kwargs.get('caption', '')}", kwargs)

    async def edit_text(self, text: str, **kwargs: Any):
        self.edits.append(text)
        self.text = text
        return self

    async def delete(self, **kwargs: Any):
        self.deleted = True
        return True

    async def pin(self, **kwargs: Any):
        return True

    def parse_entities(self, types: Any = None) -> dict:
        """Mention/reply entities: none by default (override in tests)."""
        return {}

    @property
    def reply(self) -> Any:
        return self.reply_to_message


class FakeBot:
    """Records outbound Telegram calls; returns plausible fake objects."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []
        self.messages: list[Any] = []
        self.id = 999

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        async def call(*args: Any, **kwargs: Any):
            self.calls.append((name, args, kwargs))
            if name in {"send_message", "edit_message_text"}:
                msg = FakeMessage(str(args[1] if len(args) > 1 else kwargs.get("text", "")),
                                  FakeChat(), FakeUser(), message_id=len(self.calls))
                self.messages.append(msg)
                return msg
            if name == "get_me":
                return SimpleNamespace(id=self.id, username="test_bot", first_name="Test")
            if name == "get_chat_member":
                return SimpleNamespace(
                    status="administrator", user=SimpleNamespace(id=kwargs.get("user_id", 0))
                )
            if name == "get_chat":
                return FakeChat()
            if name == "get_file":
                async def _download(destination, *a, **k):
                    Path(destination).write_bytes(b"jpeg-bytes")

                async def _download_bytes():
                    return bytearray(b"jpeg-bytes")

                return SimpleNamespace(
                    file_path="dummy/file.jpg",
                    download_to_drive=_download,
                    download_as_bytearray=_download_bytes,
                )
            if name == "get_user_profile_photos":
                return SimpleNamespace(photos=[], total_count=0)
            if name == "send_media_group":
                return []
            return True

        return call


class FakeContext:
    def __init__(self, runtime: Runtime, bot: FakeBot, args: list[str] | None = None) -> None:
        self.application = SimpleNamespace(bot_data={"runtime": runtime})
        self.bot = bot
        self.args = list(args or [])
        self.chat_data: dict[str, Any] = {}
        self.user_data: dict[str, Any] = {}
        self.bot_data: dict[str, Any] = {}
        self.error = None
        self.job = None


def make_update(
    text: str | None = "",
    *,
    chat: FakeChat | None = None,
    user: FakeUser | None = None,
    message: FakeMessage | None = None,
    **message_kwargs: Any,
) -> SimpleNamespace:
    if message is not None:
        chat = chat or message.chat
        user = user or message.from_user
    chat = chat or FakeChat()
    user = user or FakeUser()
    message = message or FakeMessage(text, chat, user, **message_kwargs)
    return SimpleNamespace(
        effective_message=message,
        effective_chat=chat,
        effective_user=user,
        message=message,
        callback_query=None,
    )


class BotHarness:
    """In-memory runtime with stubbed integration clients."""

    def __init__(self) -> None:
        self.db = Database(":memory:")
        self.bot = FakeBot()
        self.sudo_id = 999001
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.settings = Settings(
            token="123:TEST",
            db_path=":memory:",
            sudo_ids=frozenset({self.sudo_id}),
            base_dir=base,
            log_dir=base / "logs",
            gambar_dir=base / "gambar",
            static_dir=base / "static",
        )
        self.runtime: Runtime | None = None
        self.chat = FakeChat()
        self.user = FakeUser()

    async def start(self) -> "BotHarness":
        await self.db.connect()
        self.runtime = build_runtime(self.settings, self.db, bot=self.bot)
        self._stub_network()
        return self

    def _stub_network(self) -> None:
        runtime = self.runtime
        assert runtime is not None
        integ = runtime.integrations        # rich media captions are opt-in in tests: default to "not sent" so the
        # legacy send_media_group/send_video assertions keep working
        from timerbot.infrastructure.telegram.handlers import legacy as legacy_module
        legacy_module.send_rich_media = AsyncMock(return_value=(False, "stubbed"))

        integ.sholat.cities = AsyncMock(return_value=[{"id": "1301", "nama": "KOTA JAKARTA"}])
        integ.sholat.schedule = AsyncMock(
            return_value={
                "subuh": "04:30", "terbit": "06:00", "dzuhur": "12:00",
                "ashar": "15:10", "maghrib": "18:00", "isya": "19:10",
            }
        )
        integ.corona.provinces = AsyncMock(
            return_value=[
                {"Provinsi": "Jawa Barat", "Kasus_Posi": 10, "Kasus_Semb": 5, "Kasus_Meni": 1}
            ]
        )
        integ.corona.render_chart_async = AsyncMock(return_value=b"png")
        integ.news.fetch_entries = AsyncMock(
            return_value=[{"title": "Berita satu", "link": "https://example.com/1"}]
        )
        integ.language.detect = AsyncMock(return_value=None)
        integ.icetea.notify_asl = AsyncMock(return_value=None)
        integ.nsfw.analyse = AsyncMock(return_value=(0.1, "safe"))
        integ.nsfw.aclose = AsyncMock(return_value=None)
        integ.sholat.aclose = AsyncMock(return_value=None)
        integ.corona.aclose = AsyncMock(return_value=None)
        integ.language.aclose = AsyncMock(return_value=None)
        integ.news.aclose = AsyncMock(return_value=None)
        integ.icetea.aclose = AsyncMock(return_value=None)
        integ.legacy.aclose = AsyncMock(return_value=None)

    async def stop(self) -> None:
        if self.runtime is not None:
            await self.runtime.aclose()
        self._tmp.cleanup()

    def context(self, args: list[str] | None = None) -> FakeContext:
        assert self.runtime is not None
        return FakeContext(self.runtime, self.bot, args)

    def invoke(self, text: str = "", args: list[str] | None = None, **kwargs: Any):
        update = make_update(text, chat=self.chat, user=self.user, **kwargs)
        return update, self.context(args)
