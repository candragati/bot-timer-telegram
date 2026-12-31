"""ASL membership verification use cases (new members, age answers, /setUmur)."""
from __future__ import annotations

import datetime
import random
import re
from dataclasses import dataclass

from timerbot.application.settings import SettingsService
from timerbot.application.timers import TimerService
from timerbot.domain.asl import age_matches_history, current_age, describe_age
from timerbot.domain.ports import MemberRepositoryPort

#: Seconds a new member has to answer the ASL prompt before being banned.
ASL_WINDOW_SECONDS = 600


@dataclass(frozen=True)
class NewMemberAction:
    """What the handler should say/do for one joining member."""

    kind: str  # "verified" | "prompt" | "ignored"
    text: str = ""


@dataclass(frozen=True)
class AgeAnswer:
    """Outcome of a member's text answer to the ASL prompt."""

    handled: bool = False
    replies: tuple[str, ...] = ()
    verified: bool = False


class MembershipService:
    """Ports the age-verification rules of ``modul/asl.py``."""

    def __init__(
        self,
        members: MemberRepositoryPort,
        settings: SettingsService,
        timers: TimerService,
    ) -> None:
        self._members = members
        self._settings = settings
        self._timers = timers

    async def on_join(
        self, *, chat_id: int, chat_type: str, user_id: int, user_name: str
    ) -> NewMemberAction:
        """Greet previously verified members, otherwise arm the ASL countdown."""
        if await self._members.is_verified(chat_id, user_id):
            return NewMemberAction(
                kind="verified", text="Verified account. Welcome back %s" % user_name
            )
        mode = await self._settings.flag(chat_id, "asl")
        if mode not in ("ON", "UMUR"):
            return NewMemberAction(kind="ignored")
        await self._timers.schedule_at(
            waktu=_timestamp_after(ASL_WINDOW_SECONDS),
            chat_id=chat_id,
            chat_type=chat_type,
            user_id=user_id,
            user_name=user_name,
            pesan="banned %s" % user_id,
        )
        await self._members.add_pending(
            chat_id, chat_type, user_id, user_name, datetime.date.today().isoformat()
        )
        if mode == "ON":
            text = "Hei %s! \nASL plz, Or you will be banned in 10 minutes." % user_name
        else:
            text = (
                "Hallo %s! \nUntuk menghindari spammer, silahkan sebut nama, umur dan lokasi nya ya "
                "sebelum 10 menit." % user_name
            )
        return NewMemberAction(kind="prompt", text=text)

    async def evaluate_answer(
        self,
        *,
        chat_id: int,
        user_id: int,
        text: str,
        now: datetime.datetime | None = None,
    ) -> AgeAnswer:
        """Judge a pending member's text answer; returns replies to send."""
        mode = await self._settings.flag(chat_id, "asl")
        if mode not in ("ON", "UMUR"):
            return AgeAnswer()
        if not await self._members.has_pending(chat_id, user_id):
            return AgeAnswer()

        moment = now or datetime.datetime.now()
        replies: list[str] = []
        if len(text) > 50:
            return AgeAnswer(handled=True, replies=("teks kepanjangan, coba yg agak pendekan",))

        age = re.sub(r"\D", "", text)
        if age == "":
            open_timer = await self._timers.open_timer(chat_id, user_id)
            if open_timer is not None:
                waktu, _done = open_timer
                if _format(moment) > waktu:
                    berikut = _timestamp_after(ASL_WINDOW_SECONDS, moment)
                    await self._timers.reschedule_open_timers(chat_id, user_id, berikut)
                    if mode == "ON":
                        replies.append("ASL plz, Or you will be banned in 10 minutes.")
                    else:
                        replies.append("Tulis nama, umur dan lokasi ya sebelum 10 menit")
                else:
                    replies.append("ASL PLS!" if mode == "ON" else "Nama, Umur dan lokasinya oy!")
            return AgeAnswer(handled=True, replies=tuple(replies))

        if len(age) > 2:
            return AgeAnswer(handled=True, replies=("You must answer correctly",))

        if mode == "ON":
            if int(age) >= 60:
                return AgeAnswer(handled=True, replies=("Too old",))
            if int(age) < 17:
                return AgeAnswer(
                    handled=True, replies=("You are not allowed to join the group",)
                )
        history = await self._members.history(user_id)
        if not history or age_matches_history(history[0], age):
            await self.verify(chat_id, user_id, age)
            return AgeAnswer(handled=True, verified=True)
        return AgeAnswer(
            handled=True,
            replies=("Salah sebut umur, umur anda disini tetap dihitung mundur",),
        )

    async def verify(self, chat_id: int, user_id: int, age: str) -> None:
        """Mark the member verified and cancel their pending ban timer."""
        await self._members.mark_verified(chat_id, user_id, age)
        await self._timers.cancel_ban_timer(chat_id, user_id)

    async def forget_age(self, user_id: int) -> str:
        """``/lupaUmur``: one random clue about the recorded age."""
        record = await self._members.record(user_id)
        if record is None:
            return "saya belum dikasih tau umurnya berapa"
        usia = current_age(record)
        if usia is None:
            return "saya belum dikasih tau umurnya berapa"
        return random.choice(describe_age(usia))

    async def set_age(
        self, *, chat_id: int, chat_type: str, user_id: int, user_name: str, raw_age: str
    ) -> str:
        """``/setUmur <umur>``: store a manually declared age."""
        age = re.sub(r"\D", "", raw_age)
        if age == "":
            return "sebutin umur dalam bentuk angka"
        if len(age) >= 3:
            return "umurnya ngaco"
        if len(age) < 2:
            return "terlalu dini kamu dek"
        await self._members.set_age_manual(
            chat_id, chat_type, user_id, user_name, age, datetime.date.today().isoformat()
        )
        return "umur anda sudah saya catet untuk dilaporin sewaktu2."


def _format(moment: datetime.datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def _timestamp_after(seconds: int, now: datetime.datetime | None = None) -> str:
    moment = now or datetime.datetime.now()
    return _format(moment + datetime.timedelta(seconds=seconds))
