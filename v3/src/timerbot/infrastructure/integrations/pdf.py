"""ReportLab PDF generation for ``/tulis`` (rekam) and media catalogues.

Ported from the legacy ``modul/buatPdf.py`` and ``modul/buatPdfMedia.py``.
The layout code is intentionally kept close to the original; rendering runs
inside ``asyncio.to_thread`` because ReportLab is synchronous.
"""
from __future__ import annotations

import asyncio
import html
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from dateutil.parser import parse as parse_datetime
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm, mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    Image,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from timerbot.config import Settings
from timerbot.domain.errors import PdfError
from timerbot.domain.ports import MediaRepositoryPort, RekamRepositoryPort

logger = logging.getLogger(__name__)

__all__ = ["PdfService", "PdfError"]


_REGISTERED_FONTS: set[str] = set()


def _register_fonts(font_dir: Path) -> dict[str, str]:
    """Register the Candara fonts if available, otherwise fall back to Helvetica."""
    mapping = {
        "regular": ("Candara", "arial_0.ttf", "Helvetica"),
        "bold": ("CandaraBold", "arialbd_0.ttf", "Helvetica-Bold"),
        "italic": ("CandaraItalic", "ariali_0.ttf", "Helvetica-Oblique"),
    }
    names: dict[str, str] = {}
    for key, (name, filename, fallback) in mapping.items():
        font_path = font_dir / filename
        if font_path.is_file():
            if name not in _REGISTERED_FONTS:
                try:
                    pdfmetrics.registerFont(TTFont(name, str(font_path)))
                    _REGISTERED_FONTS.add(name)
                except Exception as exc:  # pragma: no cover - bad font file
                    logger.warning("Could not register font %s: %s", font_path, exc)
                    names[key] = fallback
                    continue
            names[key] = name
        else:
            names[key] = fallback
    return names


class PageNumCanvas(canvas.Canvas):
    """Canvas that stamps ``Page X of Y`` on every page."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        canvas.Canvas.__init__(self, *args, **kwargs)
        self.pages: list[dict[str, Any]] = []

    def showPage(self) -> None:  # noqa: N802 - ReportLab API
        self.pages.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        page_count = len(self.pages)
        for page in self.pages:
            self.__dict__.update(page)
            self.draw_page_number(page_count)
            canvas.Canvas.showPage(self)
        canvas.Canvas.save(self)

    def draw_page_number(self, page_count: int) -> None:
        page = "Page %s of %s" % (self._pageNumber, page_count)
        self.setFont("Helvetica", 9)
        self.drawRightString(195 * mm, 10 * mm, page)


def _build_styles(fonts: dict[str, str]) -> Any:
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Center", alignment=TA_CENTER))
    styles.add(ParagraphStyle(name="Right", alignment=TA_RIGHT))
    styles.add(ParagraphStyle(name="Left", alignment=TA_LEFT))
    styles.add(
        ParagraphStyle(name="Line_Data", fontName=fonts["regular"], alignment=TA_LEFT,
                       fontSize=10, leading=10)
    )
    styles.add(
        ParagraphStyle(name="Line_Data_Large", fontName=fonts["bold"], alignment=TA_LEFT,
                       fontSize=11, leading=12)
    )
    styles.add(
        ParagraphStyle(name="Line_Label", fontName=fonts["regular"], fontSize=11, leading=13,
                       alignment=TA_LEFT)
    )
    styles.add(
        ParagraphStyle(name="judul", fontName=fonts["bold"], fontSize=16, alignment=TA_CENTER,
                       leading=20)
    )
    styles.add(
        ParagraphStyle(name="username", fontName=fonts["bold"], fontSize=11, alignment=TA_LEFT,
                       leading=7)
    )
    styles.add(
        ParagraphStyle(name="reply", fontName=fonts["italic"], fontSize=10, alignment=TA_LEFT,
                       leading=10)
    )
    return styles


def _reshape_message(text: Any) -> Any:
    """Apply emoji demojize + Arabic reshaping when those optional libs exist."""
    try:
        import emoji
        from arabic_reshaper import ArabicReshaper
        from bidi.algorithm import get_display

        reshaper = ArabicReshaper(configuration={"delete_harakat": False, "support_ligatures": False})
        return get_display(reshaper.reshape(emoji.demojize(str(text))))
    except Exception:
        return text


def _parse_time(value: Any, format_hint: str) -> str:
    """Best-effort time formatting used in the legacy PDF body."""
    text = str(value)
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").strftime(format_hint)
    except ValueError:
        try:
            return parse_datetime(text).strftime(format_hint)
        except Exception:
            return text


@dataclass(frozen=True)
class _RekamHeader:
    nomor: Any
    waktu: str
    judul: str
    author: str
    chat_title: str


class PdfService:
    """Creates the two PDF documents the bot offers."""

    def __init__(
        self,
        rekam: RekamRepositoryPort,
        media: MediaRepositoryPort,
        settings: Settings,
    ) -> None:
        self._rekam = rekam
        self._media = media
        self._settings = settings

    # ------------------------------------------------------------ rekam PDF
    async def build_rekam_pdf(self, chat_id: int) -> Path:
        """Render the ``/tulis`` document for the active recording session."""
        source = await self._rekam.pdf_source(chat_id)
        if source is None:
            raise PdfError("tidak ada sesi rekam yang aktif")
        nomor = source[0]
        rows = await self._rekam.log_rows(nomor, chat_id)
        # Pre-fetch replied-to messages so the synchronous renderer needs no DB.
        replies: dict[str, tuple | None] = {}
        for row in rows:
            reply_to = row[5]
            if reply_to not in (None, 0, "0", ""):
                key = str(reply_to)
                if key not in replies:
                    replies[key] = await self._rekam.log_by_message(nomor, chat_id, reply_to)
        header = _RekamHeader(
            nomor=nomor,
            waktu=str(source[1]),
            judul=str(source[2]),
            author=source[3],
            chat_title=str(source[4]) if source[4] is not None else "",
        )
        output = self._settings.base_dir / f"{abs(int(chat_id))}{nomor}.pdf"
        await asyncio.to_thread(
            self._render_rekam, output, int(chat_id), header, rows, replies
        )
        return output

    def _render_rekam(
        self,
        output: Path,
        chat_id: int,
        header: _RekamHeader,
        rows: Sequence[tuple],
        replies: dict[str, tuple | None],
    ) -> None:
        fonts = _register_fonts(self._settings.base_dir)
        styles = _build_styles(fonts)
        gambar_dir = self._settings.gambar_dir

        judul = "(untitled)" if str(header.judul) in ("0", "None") else header.judul
        author_raw = header.author
        author = "all member" if author_raw is None else f"@{author_raw}"
        waktu_header = str(header.waktu)
        try:
            waktu_header = datetime.strptime(waktu_header, "%Y-%m-%d").strftime("%d %b %Y")
        except ValueError:
            pass

        doc = SimpleDocTemplate(
            str(output),
            rightMargin=0.5 * cm,
            leftMargin=0.5 * cm,
            topMargin=0.5 * cm,
            bottomMargin=1.5 * cm,
        )
        story: list[Any] = []

        data1 = [
            [
                Paragraph(header.chat_title, styles["Line_Data_Large"]),
                Paragraph("Tanggal", styles["Line_Data_Large"]),
                Paragraph(waktu_header, styles["Line_Data_Large"]),
            ],
            [
                Paragraph("kulgram ke %s" % header.nomor, styles["Line_Data_Large"]),
                Paragraph("Author", styles["Line_Data_Large"]),
                Paragraph("%s" % author, styles["Line_Data_Large"]),
            ],
        ]
        t1 = Table(data1, colWidths=("70%", "10%", "20%"))
        t1.setStyle(
            TableStyle(
                [
                    ("INNERGRID", (0, 0), (0, 1), 0.25, colors.black),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        story.append(t1)
        story.append(Spacer(0.1 * cm, 0.5 * cm))
        story.append(Paragraph("<b>%s</b>" % judul, styles["judul"]))
        story.append(Spacer(0.1 * cm, 0.8 * cm))

        data_list_width = ("8%", "8%", "84%")
        for row in rows:
            (
                waktu_raw,
                nama,
                message_chat_raw,
                message_media,
                _message_id,
                reply_to,
                username,
                forward_username,
                _forward_name,
                image_size,
            ) = row
            waktu = _parse_time(waktu_raw, "%H:%M:%S")
            username_str = str(username)
            try:
                width, height = (int(part) for part in str(image_size).split("x"))
            except Exception:
                width, height = 0, 0
            if width > 400:
                aspect = height / float(width)
                width = 200
                height = width * aspect

            # Quoted (replied-to) message excerpt
            if reply_to not in (None, "0", 0, ""):
                reply = replies.get(str(reply_to))
                if reply is not None:
                    reply_time = _parse_time(reply[0], "%H:%M:%S")
                    try:
                        reply_text = reply[2].decode("utf-8") if isinstance(reply[2], bytes) else reply[2]
                    except Exception:
                        reply_text = reply[2]
                    data_reply = [
                        [
                            Paragraph("", styles["Line_Label"]),
                            Paragraph(
                                "<font size = 8 color = grey>%s</font>" % reply_time,
                                styles["reply"],
                            ),
                            Paragraph(
                                "%s <font color= grey>%s</font>"
                                % (reply[1], str(reply_text).replace("\\n", "<br/>")),
                                styles["reply"],
                            ),
                        ]
                    ]
                    t_reply = Table(data_reply, colWidths=data_list_width)
                    t_reply.hAlign = "LEFT"
                    t_reply.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
                    story.append(t_reply)

            avatar_path = gambar_dir / username_str
            avatar_tag = (
                '<img src = "%s" width = 32 height = 32 valign = "top"></img>' % avatar_path
                if avatar_path.is_file()
                else ""
            )
            if forward_username is None:
                author_cell = Paragraph(html.escape(str(nama)), styles["username"])
            else:
                author_cell = Paragraph(
                    "Forwarded from %s" % html.escape(str(forward_username)), styles["username"]
                )
            data_head = [
                [
                    Paragraph(avatar_tag, styles["Line_Data"]),
                    Paragraph("<font size = 8 color = grey>%s</font>" % waktu, styles["Line_Data"]),
                    author_cell,
                ]
            ]
            t_head = Table(data_head, colWidths=data_list_width)
            t_head.hAlign = "LEFT"
            t_head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story.append(t_head)

            message_chat = _reshape_message(message_chat_raw)
            media_str = str(message_media) if message_media is not None else ""
            media_path = gambar_dir / media_str
            if media_str == "" or not media_path.is_file():
                pict: Any = Paragraph("", styles["Line_Data"])
            else:
                try:
                    pict = Image(str(media_path), width=width, height=height)
                except Exception:
                    pict = Paragraph("", styles["Line_Data"])

            caption: Any
            if message_chat is None:
                caption = Paragraph("", styles["Line_Data"])
            elif len(str(message_chat).splitlines()) > 59:
                lines = len("".join(str(message_chat).splitlines()[:60]))
                caption0 = str(message_chat)[:lines] + "...(Teks dipotong ke baris berikutnya)"
                caption = "(sambungan)..." + str(message_chat)[lines:]
                data_split = [
                    [Paragraph("", styles["Line_Label"]), pict, Paragraph("", styles["Line_Label"])],
                    [Paragraph("", styles["Line_Label"]), caption0, Paragraph("", styles["Line_Data"])],
                ]
                t_split = Table(data_split, colWidths=data_list_width)
                t_split.setStyle(
                    TableStyle(
                        [
                            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                            ("SPAN", (1, 0), (2, 0)),
                            ("SPAN", (1, 1), (2, 1)),
                        ]
                    )
                )
                t_split.hAlign = "LEFT"
                story.append(t_split)
            else:
                caption = Preformatted(str(message_chat), styles["Line_Label"], maxLineLength=96)

            data_body = [
                [Paragraph("", styles["Line_Label"]), pict, Paragraph("", styles["Line_Label"])],
                [Paragraph("", styles["Line_Label"]), caption, Paragraph("", styles["Line_Data"])],
            ]
            t_body = Table(data_body, colWidths=data_list_width)
            t_body.setStyle(
                TableStyle(
                    [
                        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                        ("SPAN", (1, 0), (2, 0)),
                        ("SPAN", (1, 1), (2, 1)),
                    ]
                )
            )
            t_body.hAlign = "LEFT"
            story.append(t_body)
            story.append(Spacer(0.1 * cm, 1 * cm))

        doc.build(story, canvasmaker=PageNumCanvas)

    # ------------------------------------------------------------ media PDF
    async def build_media_pdf(self, chat_id: int) -> Path:
        """Render the catalogue of saved media for ``chat_id``."""
        rows = await self._media.listing(chat_id)
        output = self._settings.base_dir / f"media{abs(int(chat_id))}.pdf"
        await asyncio.to_thread(self._render_media, output, rows)
        return output

    def _render_media(self, output: Path, rows: Sequence[tuple]) -> None:
        fonts = _register_fonts(self._settings.base_dir)
        styles = _build_styles(fonts)
        gambar_dir = self._settings.gambar_dir

        doc = SimpleDocTemplate(
            str(output),
            rightMargin=0.5 * cm,
            leftMargin=0.5 * cm,
            topMargin=0.5 * cm,
            bottomMargin=1.5 * cm,
        )
        story: list[Any] = []
        data1 = [
            [
                Paragraph("Export media", styles["Line_Data_Large"]),
                Paragraph("", styles["Line_Data_Large"]),
                Paragraph("", styles["Line_Data_Large"]),
            ],
            [
                Paragraph("", styles["Line_Data_Large"]),
                Paragraph("", styles["Line_Data_Large"]),
                Paragraph("", styles["Line_Data_Large"]),
            ],
        ]
        t1 = Table(data1, colWidths=("70%", "10%", "20%"))
        t1.setStyle(
            TableStyle(
                [
                    ("INNERGRID", (0, 0), (0, 1), 0.25, colors.black),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        story.append(t1)
        story.append(Spacer(0.1 * cm, 0.5 * cm))

        for row in rows:
            _nomor, waktu, media_tipe, media_keyword, thumb_id, image_size = row
            try:
                width, height = (int(part) for part in str(image_size).split("x"))
            except Exception:
                width, height = 0, 0
            if width > 200:
                aspect = height / float(width)
                width = 100
                height = width * aspect
            media_path = gambar_dir / str(thumb_id)
            if width == 0 and height == 0:
                pict: Any = Paragraph("preview tidak tersedia", styles["Line_Label"])
            elif media_path.is_file():
                try:
                    pict = Image(str(media_path), width=width, height=height)
                except Exception:
                    pict = Paragraph("preview tidak tersedia", styles["Line_Label"])
            else:
                pict = Paragraph("preview tidak tersedia", styles["Line_Label"])

            caption_text = "%s\n%s\n%s " % (media_tipe, media_keyword, waktu)
            caption = Preformatted(caption_text, styles["Line_Label"], maxLineLength=96)
            data_row = [[caption, pict, "", ""]]
            table = Table(data_row, colWidths=("25%", "10%", None, "1%"))
            table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
            table.hAlign = "LEFT"
            story.append(table)
            story.append(Spacer(0.1 * cm, 1 * cm))

        doc.build(story, canvasmaker=PageNumCanvas)
