"""KawalCorona use cases: province stats, subscriptions and history charts."""
from __future__ import annotations

import datetime
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import httpx

from timerbot.domain.ports import (
    CoronaRepositoryPort,
    CoronaStatsProvider,
    MessengerPort,
)
from timerbot.domain.timeparse import format_timestamp

logger = logging.getLogger(__name__)

#: Seconds between corona subscription reports.
DETIK = 300


def safe_prefix(base_dir: Path, provinsi: str, chat_id: int) -> Path:
    """Filesystem-safe chart path prefix for a province/chat pair."""
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", provinsi)
    return base_dir / f"{safe}{chat_id}"


@dataclass(frozen=True)
class ProvinceStats:
    """Rendered stats for one province."""

    found: bool
    lines: tuple[str, ...]
    positif: str = "0"
    sembuh: str = "0"
    meninggal: str = "0"


class CoronaStatsService:
    """COVID statistics lookup, subscription management and polling."""

    def __init__(
        self,
        repo: CoronaRepositoryPort,
        provider: CoronaStatsProvider,
        messenger: MessengerPort,
        base_dir: Path,
    ) -> None:
        self._repo = repo
        self._provider = provider
        self._messenger = messenger
        self._base_dir = base_dir

    async def province_stats(self, provinsi: str) -> ProvinceStats:
        """Look up ``provinsi`` in the KawalCorona API (case-insensitive)."""
        tampil: list[str] = []
        positif = sembuh = meninggal = "0"
        data = await self._provider.provinces()
        names = [str(item.get("Provinsi", "")).lower() for item in data]
        try:
            names.index(provinsi.lower())
            for item in data:
                prov = item.get("Provinsi", "")
                if provinsi.lower() in str(prov).lower():
                    positif = str(item["Kasus_Posi"])
                    sembuh = str(item["Kasus_Semb"])
                    meninggal = str(item["Kasus_Meni"])
                    tampil.append(
                        "``` Provinsi\t: %s\n Positif\t\t: %s\n Sembuh\t\t\t: %s\n Meninggal: %s```"
                        % (prov, positif, sembuh, meninggal)
                    )
            found = True
        except (ValueError, KeyError, TypeError):
            tampil.append("Provinsi %s tidak ketemu" % provinsi)
            found = False
        return ProvinceStats(
            found=found, lines=tuple(tampil), positif=positif, sembuh=sembuh, meninggal=meninggal
        )

    async def command(
        self,
        *,
        chat_id: int,
        chat_type: str,
        args: list[str],
        now: datetime.datetime | None = None,
    ) -> list[str]:
        """Handle ``/cor <provinsi>|sub <provinsi>|unsub <provinsi>``; returns lines."""
        moment = now or datetime.datetime.now()
        tampil: list[str] = []
        subcommand = args[0].lower()
        if subcommand == "sub":
            provinsi = " ".join(args[1:])
            stats = await self.province_stats(provinsi)
            tampil.extend(stats.lines)
            if stats.found:
                now_text = format_timestamp(moment)
                berikut = format_timestamp(moment + datetime.timedelta(seconds=DETIK))
                row = await self._repo.get_sub(chat_id, provinsi)
                if row is None:
                    await self._repo.add_sub(
                        waktu=now_text, chat_id=chat_id, chat_type=chat_type, area=provinsi,
                        positif=stats.positif, sembuh=stats.sembuh, meninggal=stats.meninggal,
                        waktu_berikutnya=berikut,
                    )
                    tampil.append(
                        "Jumlah pasien korona area %s akan di laporkan berkala" % provinsi
                    )
                elif int(row[1] or 0) == 0:
                    await self._repo.reactivate_sub(
                        chat_id=chat_id, area=provinsi, waktu=now_text, positif=stats.positif,
                        sembuh=stats.sembuh, meninggal=stats.meninggal, waktu_berikutnya=berikut,
                    )
                    tampil.append(
                        "Jumlah pasien korona area %s akan di laporkan berkala" % provinsi
                    )
                else:
                    tampil.append(
                        "Disini sudah berlangganan statistik corona area %s" % provinsi
                    )
        elif subcommand == "unsub":
            provinsi = " ".join(args[1:])
            stats = await self.province_stats(provinsi)
            tampil.extend(stats.lines)
            if stats.found:
                row = await self._repo.get_sub(chat_id, provinsi)
                if row is not None and int(row[1] or 0) == 1:
                    await self._repo.deactivate_sub(chat_id, provinsi)
                    tampil.append(
                        "Anda tidak lagi menerima laporan jumlah pasien korona area %s disini"
                        % provinsi
                    )
        else:
            provinsi = " ".join(args)
            stats = await self.province_stats(provinsi)
            tampil.extend(stats.lines)
        return tampil

    async def send_history_chart(
        self, chat_id: int, provinsi: str, caption: str | None = None
    ) -> bool:
        """Render and send the history PNG; ``False`` when no history exists."""
        history = await self._repo.history(chat_id, provinsi)
        if not history:
            if caption is None:
                await self._messenger.send_message(
                    chat_id, "Saya mau aja nampilin data, tapi datanya justru yang gak ada."
                )
            return False
        prefix = safe_prefix(self._base_dir, provinsi, chat_id)
        png_path = await self._provider.render_chart_async(
            prefix=prefix, title=provinsi, history=history
        )
        try:
            if caption is None:
                stats = await self.province_stats(provinsi)
                caption = stats.lines[0] if stats.lines else ""
            await self._messenger.send_photo(
                chat_id, png_path, caption=caption, parse_mode="Markdown"
            )
        finally:
            png_path.unlink(missing_ok=True)
        return True

    async def poll_subscriptions(self, now: datetime.datetime | None = None) -> None:
        """Report subscribed provinces whose next check time has arrived."""
        moment = now or datetime.datetime.now()
        waktu = format_timestamp(moment)
        try:
            subscriptions = await self._repo.active_subs()
        except Exception:
            logger.exception("could not read corona subscriptions")
            return
        for row in subscriptions:
            waktu_lama, area, chat_id, positif_lama, sembuh_lama, meninggal_lama, cek_date = row
            try:
                if str(cek_date) > waktu:
                    continue
                old_positif = int(positif_lama or 0)
                old_sembuh = int(sembuh_lama or 0)
                old_meninggal = int(meninggal_lama or 0)
                target_chat = int(chat_id)
                stats = await self.province_stats(str(area))
                if not stats.found:
                    continue
                berikut = format_timestamp(moment + datetime.timedelta(seconds=DETIK))
                await self._repo.update_snapshot(
                    chat_id=target_chat, area=str(area), waktu=waktu, positif=stats.positif,
                    sembuh=stats.sembuh, meninggal=stats.meninggal, waktu_berikutnya=berikut,
                )
                new_positif = int(stats.positif)
                new_sembuh = int(stats.sembuh)
                new_meninggal = int(stats.meninggal)
                total_lama = old_positif + old_sembuh + old_meninggal
                total_baru = new_positif + new_sembuh + new_meninggal
                tampil = list(stats.lines)
                tampil.append(
                    "``` Data sebelumnya %s\n Positif\t\t: %s\t\t%s\n Sembuh\t\t\t: %s\t\t%s\n "
                    "Meninggal: %s\t\t%s```"
                    % (
                        waktu_lama,
                        old_positif, _selisih(new_positif, old_positif),
                        old_sembuh, _selisih(new_sembuh, old_sembuh),
                        old_meninggal, _selisih(new_meninggal, old_meninggal),
                    )
                )
                if total_lama != total_baru:
                    text = "".join("%s \n" % line for line in tampil)
                    sent = await self.send_history_chart(target_chat, str(area), caption=text)
                    if not sent:
                        await self._messenger.send_message(
                            target_chat, text, parse_mode="Markdown"
                        )
                    await self._repo.add_history(
                        waktu, target_chat, str(area), stats.positif, stats.sembuh,
                        stats.meninggal,
                    )
            except Exception as exc:
                # The upstream KawalCorona API is dead: a DNS/connect failure is
                # expected, so log it once per poll as a warning instead of a
                # full traceback (which used to spam the log every 5 minutes).
                if isinstance(exc, (httpx.HTTPError, OSError)):
                    logger.warning(
                        "corona poll skipped for chat %s area %s: %s", chat_id, area, exc
                    )
                else:
                    logger.exception("corona poll failed for chat %s area %s", chat_id, area)


def _selisih(new: int, old: int) -> str:
    return "+%s" % (new - old) if new - old > 0 else "-%s" % (old - new)
