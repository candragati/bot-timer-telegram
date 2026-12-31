"""Prayer-time use case: resolve a city and schedule today's reminders."""
from __future__ import annotations

import datetime
import re
from dataclasses import dataclass

from timerbot.application.timers import TimerService
from timerbot.domain.kamus import kamus
from timerbot.domain.ports import PrayerTimesProvider

#: City list documentation URL shown when a city is not found.
SHOLAT_CITIES_URL = "https://api.banghasan.com/sholat/format/json/kota"


@dataclass(frozen=True)
class PrayerOutcome:
    """Result of ``/set sholat <kota>``.

    ``status`` is one of ``already_set``, ``found``, ``similar`` or
    ``not_found``. ``lines`` holds the rendered schedule rows and ``similar``
    the case-insensitive partial matches when the city was not found.
    """

    status: str
    kota: str = ""
    city_id: str = ""
    tanggal: str = ""
    lines: tuple[str, ...] = ()
    similar: tuple[str, ...] = ()


class PrayerService:
    """Schedules sholat/tahajud reminders for the current day."""

    def __init__(self, provider: PrayerTimesProvider, timers: TimerService) -> None:
        self._provider = provider
        self._timers = timers

    async def schedule_today(
        self,
        *,
        chat_id: int,
        chat_type: str | None,
        user_id: int,
        user_name: str,
        query: str,
        now: datetime.datetime | None = None,
    ) -> PrayerOutcome:
        """Look up ``query`` and schedule every prayer still ahead today."""
        moment = now or datetime.datetime.now()
        tanggal = moment.strftime("%Y-%m-%d")
        jam = moment.strftime("%H:%M")
        hari = moment.strftime("%a")
        kota = query.upper()

        if await self._timers.has_prayer_schedule(kota, tanggal, chat_id):
            return PrayerOutcome(status="already_set", kota=kota, tanggal=tanggal)

        cities = await self._provider.cities()
        mirip: list[str] = []
        for city in cities:
            name = str(city["nama"])
            city_id = str(city["id"])
            if name == kota or city_id == kota:
                resolved = name if city_id == kota else kota
                lines = await self._schedule_city(
                    city_id=city_id,
                    kota=resolved,
                    tanggal=tanggal,
                    jam=jam,
                    hari=hari,
                    chat_id=chat_id,
                    chat_type=chat_type,
                    user_id=user_id,
                    user_name=user_name,
                )
                return PrayerOutcome(
                    status="found",
                    kota=resolved,
                    city_id=city_id,
                    tanggal=tanggal,
                    lines=tuple(lines),
                )
            if re.search(kota, name, re.IGNORECASE):
                mirip.append(name)
        if mirip:
            return PrayerOutcome(status="similar", kota=kota, tanggal=tanggal, similar=tuple(mirip))
        return PrayerOutcome(status="not_found", kota=kota, tanggal=tanggal)

    async def _schedule_city(
        self,
        *,
        city_id: str,
        kota: str,
        tanggal: str,
        jam: str,
        hari: str,
        chat_id: int,
        chat_type: str | None,
        user_id: int,
        user_name: str,
    ) -> list[str]:
        data = await self._provider.schedule(city_id, tanggal)
        t_terbit: datetime.datetime | None = None
        t_maghrib: datetime.datetime | None = None
        jadwal: list[str] = []
        for key, value in data.items():
            if key == "tanggal":
                continue
            waktu = f"{tanggal} {value}:00"
            keterangan = "waktu" if key in ("terbit", "imsak") else "sholat"
            if key == "terbit":
                t_terbit = datetime.datetime.strptime(value, "%H:%M")
            if key == "maghrib":
                t_maghrib = datetime.datetime.strptime(value, "%H:%M")
            nama_sholat = "jumat" if hari == "Fri" and key == "dzuhur" else key
            if jam < value:
                status = ""
                await self._timers.schedule_at(
                    waktu=waktu,
                    chat_id=chat_id,
                    chat_type=chat_type,
                    user_id=user_id,
                    user_name=user_name,
                    pesan=keterangan,
                    sholat=nama_sholat,
                    kota=kota,
                )
            else:
                status = kamus("sholat_lewat")
            jadwal.append(f"{value} {nama_sholat} {status}")
        if t_terbit is not None and t_maghrib is not None:
            tahajud = (t_terbit - ((t_maghrib - t_terbit) / 3)).strftime("%H:%M")
            if jam < tahajud:
                status = ""
                await self._timers.schedule_at(
                    waktu=f"{tanggal} {tahajud}:00",
                    chat_id=chat_id,
                    chat_type=chat_type,
                    user_id=user_id,
                    user_name=user_name,
                    pesan="sholat",
                    sholat="tahajud",
                    kota=kota,
                )
            else:
                status = kamus("sholat_lewat")
            jadwal.append(f"{tahajud} tahajud {status}")
        jadwal.sort()
        return jadwal
