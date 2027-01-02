"""Reputation certificate image (PNG) rendered for ``/sertifikat``.

Pure Pillow drawing (no external assets): cream card, double gold border, title,
member name, tier label, gold/dark stars for good/bad reputation, date and a
"lintas grup · N grup" footer. Emoji are deliberately avoided in the image
(default Pillow fonts have no colour emoji glyphs); the caption carries them.
"""
from __future__ import annotations

import io
import math


def _font(size: int):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _star(draw, cx: float, cy: float, radius: float, fill: str) -> None:
    points = []
    for index in range(10):
        angle = -math.pi / 2 + index * math.pi / 5
        r = radius if index % 2 == 0 else radius * 0.42
        points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    draw.polygon(points, fill=fill)


def render_certificate(
    name: str,
    good: int,
    bad: int,
    tier: str,
    groups: int,
    date_str: str,
) -> bytes:
    """Render the certificate and return PNG bytes."""
    from PIL import Image, ImageDraw

    width, height = 960, 680
    image = Image.new("RGB", (width, height), "#f7f1df")
    draw = ImageDraw.Draw(image)

    gold = "#a67c00"
    dark = "#2b2b2b"
    ink = "#7a1f1f"

    draw.rectangle([16, 16, width - 16, height - 16], outline=gold, width=6)
    draw.rectangle([34, 34, width - 34, height - 34], outline="#c8a63a", width=2)

    title_font = _font(54)
    sub_font = _font(24)
    name_font = _font(56)
    tier_font = _font(30)
    small_font = _font(20)
    count_font = _font(24)

    def center(text: str, y: float, font, fill: str = dark) -> None:
        text_width = draw.textlength(text, font=font)
        draw.text(((width - text_width) / 2, y), text, font=font, fill=fill)

    center("SERTIFIKAT", 76, title_font, gold)
    center("REPUTASI MEMBER", 146, sub_font, gold)
    center("Diberikan kepada", 222, sub_font)
    center(name[:30], 258, name_font)
    draw.line([(width / 2 - 270, 342), (width / 2 + 270, 342)], fill="#c8a63a", width=2)
    center(tier.upper(), 366, tier_font, ink)

    # good reputation stars (gold) — capped at 10, then "xN"
    shown_good = min(max(good, 0), 10)
    shown_bad = min(max(bad, 0), 10)
    star_r = 15
    spacing = 40
    for row_index, (count, shown, fill, color) in enumerate(
        ((good, shown_good, "#d4a017", dark), (bad, shown_bad, "#4a4a4a", "#4a4a4a"))
    ):
        y = 448 + row_index * 58
        label = f"+{count}" if row_index == 0 else f"-{count}"
        label_width = draw.textlength(label, font=count_font)
        stars_width = shown * spacing
        start_x = (width - (stars_width + 10 + label_width)) / 2
        for index in range(shown):
            _star(draw, start_x + index * spacing + spacing / 2, y, star_r, fill)
        draw.text((start_x + stars_width + 10, y - 16), label, font=count_font, fill=color)

    center(f"{date_str} · lintas grup · {groups} grup", 574, small_font, "#6b6b6b")
    center("SrabatSrobot", 604, small_font, gold)

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
