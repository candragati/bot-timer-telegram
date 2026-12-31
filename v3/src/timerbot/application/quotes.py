"""Quote-of-the-day use cases (``/qotd`` family)."""
from __future__ import annotations

import asyncio
import datetime
import io

from timerbot.domain.models import QuoteRecord
from timerbot.domain.ports import QuoteRepositoryPort

DEQUOTE_MESSAGES = (
    "Quote tidak dapat ditongolkan karena berpotensi merusak akhlak",
    "kata-kata quote ini berisi konten radikal",
    "Quote ini dilarang muncul",
    "Silahkan pilih id quote yang lain aja",
    "Tidak boleh dilihat oleh umat",
    "Rakyat perlu quote segar supaya bisa bahagia",
    "User pembuat quote ini dalam pantauan",
    "sang pembuat quote perlu edukasi akhlak",
    "Quote ini diblokir",
    "Isi quote di hide. Kalo penasaran, itu urusan anda",
    "Mulutmu harimau mu. Jinakkan supaya tidak menyakiti orang",
)


class QuoteService:
    """Saving, showing, hiding, exporting and ranking quotes."""

    def __init__(self, quotes: QuoteRepositoryPort) -> None:
        self._quotes = quotes

    async def save(
        self,
        *,
        chat_id: int,
        chat_type: str,
        waktu: str,
        user_id: int,
        user_name: str | None,
        quote: str,
    ) -> tuple[str, int | None]:
        """Store a quote; returns ``("duplicate", id)`` or ``("saved", id)``."""
        existing = await self._quotes.find_by_quote(chat_id, quote)
        if existing is not None:
            return "duplicate", existing
        nomor = await self._quotes.count(chat_id) + 1
        await self._quotes.add(
            nomor=nomor,
            waktu=waktu,
            chat_id=chat_id,
            chat_type=chat_type,
            user_id=user_id,
            user_name=user_name,
            quote=quote,
        )
        return "saved", nomor

    async def view(self, chat_id: int, quote_id: str) -> QuoteRecord | None:
        """Fetch a quote and count the hit; ``None`` when the id is unknown."""
        row = await self._quotes.get(chat_id, quote_id)
        if row is None:
            return None
        quote, user_id, nomor, user_name, hapus = row
        await self._quotes.increment_hit(chat_id, nomor)
        return QuoteRecord(
            quote=str(quote),
            user_id=int(user_id) if user_id is not None else 0,
            nomor=int(nomor),
            user_name=str(user_name) if user_name is not None else "",
            hidden=int(hapus or 0) == 1,
        )

    async def random_id(self, chat_id: int) -> int | None:
        return await self._quotes.random_nomor(chat_id)

    async def count(self, chat_id: int) -> int:
        return await self._quotes.count(chat_id)

    async def hide(self, chat_id: int, quote_id: str) -> None:
        await self._quotes.hide(chat_id, quote_id)

    async def stats(self, chat_id: int, argument: str | None) -> str:
        """Render ``/sqotd`` output for a member, a username or global tops."""
        if not argument:
            rows = await self._quotes.top_by_hits(chat_id, 5)
            teks = "TOP Quote by hit"
            tampil = "".join("x%s %s:%s\n" % (row[2], row[3], row[1]) for row in rows)
        elif str(argument) == "member":
            rows = await self._quotes.top_members(chat_id, 5)
            teks = "Member yang quotable"
            tampil = "".join("%sx %s\n" % (row[0], row[2]) for row in rows)
        else:
            user_name = str(argument).replace("@", "")
            rows = await self._quotes.top_by_user(chat_id, user_name, 5)
            if not rows:
                teks = ""
                tampil = "Silahkan mensyen member disini"
            else:
                teks = "TOP Quote dari %s" % user_name
                tampil = "".join("x%s %s:%s\n" % (row[2], row[3], row[1]) for row in rows)
        return "%s\n\n%s" % (teks, tampil)

    async def all_rows(self, chat_id: int) -> list[tuple]:
        return await self._quotes.all_rows(chat_id)

    async def export_xlsx(self, chat_id: int) -> bytes:
        """Build the ``/xqotd`` workbook off the event loop."""
        rows = await self._quotes.all_rows(chat_id)
        return await asyncio.to_thread(build_qotd_workbook, rows)


def build_qotd_workbook(rows: list[tuple]) -> bytes:
    """Create the ``Export.xlsx`` workbook content for ``/xqotd``."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    headers = ("ID", "WAKTU", "USERNAME", "QUOTE")
    sekarang = datetime.datetime.now()
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "Export QOTD"
    _try_style(sheet["A1"], "Title")
    sheet["A2"] = "Periode %s" % sekarang.strftime("%Y-%m-%d")
    _try_style(sheet["A2"], "Headline 4")
    for col in range(len(headers)):
        cell = sheet.cell(column=col + 1, row=3, value=headers[col])
        _try_style(cell, "Accent4")
        cell.alignment = Alignment(horizontal="center")
        cell.font = Font(size=8, color="FFFFFF")
    sheet.column_dimensions["A"].width = 5
    sheet.column_dimensions["B"].width = 20
    sheet.column_dimensions["C"].width = 30
    sheet.column_dimensions["D"].width = 50
    for index, row in enumerate(rows):
        for col in range(4):
            sheet.cell(column=col + 1, row=index + 4, value=row[col] if col < len(row) else None)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _try_style(cell, style_name: str) -> None:
    try:
        cell.style = style_name
    except Exception:  # style missing in some openpyxl versions
        pass
