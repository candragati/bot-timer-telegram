"""Reputation certificate image (PNG) rendered for ``/sertifikat``.

Primary renderer: ``scripts/certificate_render.js`` (Node + ``@napi-rs/canvas``
/ Skia). Skia shapes complex scripts and falls back per glyph across the
registered Noto fonts (Latin, Javanese, Arabic, colour emoji) plus system
fontconfig fonts, so a member name with emoji / regional scripts renders
instead of tofu boxes. Fonts are downloaded once into ``<base_dir>/storage/fonts``.

Fallback (node or the npm package missing): pure-Pillow card.
"""
from __future__ import annotations

import datetime
import io
import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

logger = logging.getLogger(__name__)

# (filename, urls to try in order) — all Noto, OFL licensed.
FONT_SPECS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "NotoSans-Regular.ttf",
        ("https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSans/hinted/ttf/NotoSans-Regular.ttf",),
    ),
    (
        "NotoSans-Bold.ttf",
        ("https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSans/hinted/ttf/NotoSans-Bold.ttf",),
    ),
    (
        "NotoSansJavanese-Regular.ttf",
        ("https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSansJavanese/hinted/ttf/NotoSansJavanese-Regular.ttf",),
    ),
    (
        "NotoSansArabic-Regular.ttf",
        ("https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSansArabic/hinted/ttf/NotoSansArabic-Regular.ttf",),
    ),
    (
        "NotoSansArabic-Bold.ttf",
        ("https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSansArabic/hinted/ttf/NotoSansArabic-Bold.ttf",),
    ),
    (
        "NotoEmoji-Regular.ttf",
        (
            "https://fonts.gstatic.com/s/notoemoji/v65/bMrnmSyK7YY-MEu6aWjPDs-ar6uWaGWuob-r0jwv.ttf",
        ),
    ),
    (
        "NotoColorEmoji.ttf",
        (
            "https://fonts.gstatic.com/s/notocoloremoji/v30/Yq6P-KqIXTD0t4D9z1ESnKM3-HpFab5s79iz64w.ttf",
            "https://github.com/googlefonts/noto-emoji/raw/main/fonts/NotoColorEmoji.ttf",
        ),
    ),
)


def fonts_dir(base_dir: str | Path | None = None) -> Path:
    base = Path(base_dir) if base_dir else Path.cwd()
    return base / "storage" / "fonts"


def ensure_fonts(base_dir: str | Path | None = None) -> list[str]:
    """Download the Noto font bundle once; returns the paths that exist."""
    target = fonts_dir(base_dir)
    target.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    for filename, urls in FONT_SPECS:
        path = target / filename
        if not path.exists() or path.stat().st_size == 0:
            for url in urls:
                for attempt in (1, 2):
                    try:
                        req = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
                        with urllib.request.urlopen(req, timeout=300) as resp:
                            data = resp.read()
                        if data:
                            tmp = path.with_suffix(path.suffix + ".part")
                            tmp.write_bytes(data)
                            tmp.replace(path)
                            break
                    except Exception as exc:  # network hiccup -> retry / next mirror
                        logger.warning(
                            "certificate font %s download failed (attempt %s): %s",
                            filename, attempt, exc,
                        )
                if path.exists() and path.stat().st_size > 0:
                    break
        if path.exists() and path.stat().st_size > 0:
            paths.append(str(path))
    return paths


def _scripts_dir() -> Path:
    # certificate.py -> infrastructure -> timerbot -> src -> v3
    return Path(__file__).resolve().parents[3]


def node_deps_ready() -> bool:
    """True when ``v3/node_modules/@napi-rs/canvas`` is installed."""
    return (_scripts_dir() / "node_modules" / "@napi-rs" / "canvas").is_dir()


def ensure_node_deps(*, timeout: float = 300.0) -> bool:
    """Install ``@napi-rs/canvas`` once at startup when it is missing.

    No-op when node/npm or package.json are absent; failures are logged and
    the certificate keeps using the Pillow fallback.
    """
    if node_deps_ready():
        return True
    npm = _find_npm()
    if not npm:
        logger.info("certificate: npm not found; staying on Pillow fallback")
        return False
    v3 = _scripts_dir()
    if not (v3 / "package.json").exists():
        return False
    env = dict(os.environ)
    npm_dir = str(Path(npm).parent)
    node = _find_node()
    if node:
        npm_dir = f"{npm_dir}{os.pathsep}{Path(node).parent}"
    env["PATH"] = f"{npm_dir}{os.pathsep}{env.get('PATH', '')}"
    logger.info("certificate: installing @napi-rs/canvas (npm install --omit=dev) with %s", npm)
    try:
        proc = subprocess.run(
            [npm, "install", "--omit=dev", "--no-audit", "--no-fund"],
            cwd=str(v3),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except Exception as exc:
        logger.warning("certificate: npm install failed: %s", exc)
        return False
    if proc.returncode != 0:
        logger.warning(
            "certificate: npm install exit=%s stderr=%s",
            proc.returncode,
            (proc.stderr or "")[-400:],
        )
        return False
    ready = node_deps_ready()
    logger.info("certificate: node deps installed (ready=%s)", ready)
    return ready


def _candidate_bins(name: str) -> list[str]:
    """PATH lookup plus common install locations (nvm, ~/.local/bin, /usr/local)."""
    found: list[str] = []
    direct = shutil.which(name)
    if direct:
        found.append(direct)
    home = Path.home()
    candidates = [
        home / ".local" / "bin" / name,
        Path("/usr/local/bin") / name,
        Path("/usr/bin") / name,
    ]
    nvm_root = home / ".nvm" / "versions" / "node"
    if nvm_root.is_dir():
        for version in sorted(nvm_root.iterdir(), reverse=True):
            candidates.append(version / "bin" / name)
    for candidate in candidates:
        if candidate.exists() and os.access(candidate, os.X_OK) and str(candidate) not in found:
            found.append(str(candidate))
    return found


def _find_node() -> str | None:
    nodes = _candidate_bins("node")
    return nodes[0] if nodes else None


def _find_npm() -> str | None:
    npms = _candidate_bins("npm")
    return npms[0] if npms else None


def _node_env() -> dict[str, str] | None:
    node = _find_node()
    if not node:
        return None
    v3 = _scripts_dir()
    node_modules = v3 / "node_modules"
    # Minimal env: pm2 injects NODE_* / PM2_* variables that have been seen to
    # trip libuv's epoll assertion in the spawned node (uv__io_poll EEXIST).
    env: dict[str, str] = {}
    for key in ("HOME", "LANG", "LC_ALL", "TMPDIR", "USER"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    path = os.environ.get("PATH", "")
    env["PATH"] = f"{Path(node).parent}{os.pathsep}{path}" if path else str(Path(node).parent)
    if node_modules.is_dir():
        env["NODE_PATH"] = str(node_modules)
    elif os.environ.get("NODE_PATH"):
        env["NODE_PATH"] = os.environ["NODE_PATH"]
    return env


def _render_node(
    payload: dict,
    avatar: bytes | None,
    base_dir: str | Path | None,
) -> bytes | None:
    env = _node_env()
    if env is None:
        return None
    script = _scripts_dir() / "scripts" / "certificate_render.js"
    if not script.exists():
        return None
    fonts = ensure_fonts(base_dir)
    if not any(Path(f).name == "NotoColorEmoji.ttf" for f in fonts):
        logger.warning(
            "certificate: NotoColorEmoji.ttf missing in %s — emoji render monochrome "
            "(download failed? check network to fonts.gstatic.com)",
            fonts_dir(base_dir),
        )
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        avatar_path = None
        if avatar:
            avatar_path = tmp_path / "avatar.jpg"
            avatar_path.write_bytes(avatar)
        out_path = tmp_path / "cert.png"
        request = dict(payload)
        request.update(
            {
                "avatar": str(avatar_path) if avatar_path else None,
                "out": str(out_path),
                "fonts": fonts,
            }
        )
        node = _find_node() or "node"
        request_path = tmp_path / "request.json"
        request_path.write_text(json.dumps(request))
        # Strategy 1: JSON over stdin pipe. Strategy 2: request file as argv in
        # a detached session (stdin=/dev/null) — dodges the libuv epoll EEXIST
        # crash some hosts show when node is spawned from a threaded server.
        strategies = (
            {"input": json.dumps(request)},
            {"args": [str(request_path)], "start_new_session": True},
        )
        proc = None
        for strategy in strategies:
            out_path.unlink(missing_ok=True)
            kwargs = {
                "capture_output": True,
                "text": True,
                "timeout": 90,
                "env": env,
                "stdin": subprocess.DEVNULL,
            }
            if "input" in strategy:
                kwargs["input"] = strategy["input"]
                kwargs.pop("stdin")
            if strategy.get("start_new_session"):
                kwargs["start_new_session"] = True
            try:
                proc = subprocess.run([node, str(script), *strategy.get("args", [])], **kwargs)
            except Exception as exc:
                logger.warning("certificate node render failed: %s", exc)
                continue
            if proc.returncode == 0 and out_path.exists():
                break
            logger.warning(
                "certificate node render exit=%s stderr=%s",
                proc.returncode,
                (proc.stderr or "")[-300:],
            )
        if proc is None or proc.returncode != 0 or not out_path.exists():
            logger.warning("certificate: node renderer unavailable (install deps: cd v3 && npm install --omit=dev)")
            return None
        data = out_path.read_bytes()
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        logger.debug("certificate: rendered via node/skia")
        return data


# --------------------------------------------------------------------------- #
# Pillow fallback
# --------------------------------------------------------------------------- #


def _font(size: int, *, bold: bool = False, base_dir: str | Path | None = None):
    from PIL import ImageFont

    folder = fonts_dir(base_dir)
    candidates = (
        ["NotoSans-Bold.ttf", "NotoSans-Regular.ttf"] if bold else ["NotoSans-Regular.ttf"]
    )
    for filename in candidates:
        path = folder / filename
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _poop_image(size: int, base_dir: str | Path | None = None):
    """Render 💩 as an RGBA icon from the outline Noto Emoji font (brown fill).

    The colour CBDT font (NotoColorEmoji) yields empty masks in some
    Pillow/FreeType builds, so the monochrome outline font is used and tinted.
    """
    from PIL import Image, ImageDraw, ImageFont

    for filename in ("NotoEmoji-Regular.ttf", "NotoColorEmoji.ttf"):
        path = fonts_dir(base_dir) / filename
        if not path.exists():
            continue
        for strike in (96, 64, 48, 32):
            try:
                font = ImageFont.truetype(str(path), strike)
            except Exception:
                continue
            try:
                canvas = Image.new("RGBA", (strike * 2, strike * 2), (0, 0, 0, 0))
                ImageDraw.Draw(canvas).text(
                    (strike // 4, strike // 4), "💩", font=font, fill=(122, 74, 31, 255)
                )
                bbox = canvas.getbbox()
                if not bbox:
                    continue
                return canvas.crop(bbox).resize((size, size), Image.LANCZOS)
            except Exception:
                continue
    return None


_ARABIC_RE = re.compile(
    r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]"
)
_JAVANESE_RE = re.compile(r"[\uA980-\uA9DF]")


def _name_font_filename(text: str, bold: bool = True) -> str:
    """Pick the Noto font matching the name's script for the Pillow fallback."""
    if _ARABIC_RE.search(text or ""):
        return "NotoSansArabic-Bold.ttf" if bold else "NotoSansArabic-Regular.ttf"
    if _JAVANESE_RE.search(text or ""):
        return "NotoSansJavanese-Regular.ttf"
    return "NotoSans-Bold.ttf" if bold else "NotoSans-Regular.ttf"


def _font_for_text(text: str, size: int, base_dir, *, bold: bool = True):
    from PIL import ImageFont

    folder = fonts_dir(base_dir)
    candidates = [_name_font_filename(text, bold)]
    if bold:
        candidates.append("NotoSans-Regular.ttf")
    for filename in candidates:
        path = folder / filename
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except Exception:
                continue
    return _font(size, bold=bold, base_dir=base_dir)


_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u20E3]"
)


def _script_runs(text: str) -> list[tuple[str, str]]:
    """Split text into (script, run): arabic / javanese / emoji / other."""
    segments: list[tuple[str, str]] = []
    for char in text:
        if _ARABIC_RE.match(char):
            script = "arabic"
        elif _JAVANESE_RE.match(char):
            script = "javanese"
        elif _EMOJI_RE.match(char):
            script = "emoji"
        else:
            script = "other"
        if segments and segments[-1][0] == script:
            segments[-1] = (script, segments[-1][1] + char)
        else:
            segments.append((script, char))
    return segments


def _font_for_script(script: str, run: str, size: int, base_dir, *, bold: bool = False):
    from PIL import ImageFont

    if script == "emoji":
        path = fonts_dir(base_dir) / "NotoEmoji-Regular.ttf"
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except Exception:
                pass
        return _font(size, bold=bold, base_dir=base_dir)
    if script == "arabic":
        return _font_for_text(run, size, base_dir, bold=bold)
    if script == "javanese":
        path = fonts_dir(base_dir) / "NotoSansJavanese-Regular.ttf"
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except Exception:
                pass
    return _font_for_text(run, size, base_dir, bold=bold)


def _run_widths(draw, text: str, size: int, base_dir, *, bold: bool = False):
    runs: list[tuple[str, str, object]] = []
    for script, run in _script_runs(text):
        font = _font_for_script(script, run, size, base_dir, bold=bold)
        if script == "arabic":
            run = _shape_for_pillow(run)
        runs.append((script, run, font))
    return runs


def _draw_runs(
    draw, x: float, y: float, text: str, size: int, base_dir, fill: str,
    *, bold: bool = False, max_right: float | None = None, ellipsis: bool = True,
) -> float:
    """Draw text with one font per script/emoji run; optionally truncate to max_right."""
    if max_right is not None:
        trimmed = False
        while text:
            runs = _run_widths(draw, text, size, base_dir, bold=bold)
            width = sum(draw.textlength(run, font=font) for _s, run, font in runs)
            if x + width <= max_right:
                break
            text = text[:-1]
            trimmed = True
        if trimmed and text:
            text = text.rstrip()[:-1].rstrip() + "…"
    runs = _run_widths(draw, text, size, base_dir, bold=bold)
    for _script, run, font in runs:
        draw.text((x, y), run, font=font, fill=fill)
        x += draw.textlength(run, font=font)
    return x


def _draw_mixed_name(draw, text: str, y: float, size: int, base_dir, fill: str, width: int) -> None:
    """Draw a multi-script/emoji name centered, one font per run."""
    runs = _run_widths(draw, text, size, base_dir, bold=True)
    total = sum(draw.textlength(run, font=font) for _s, run, font in runs)
    x = (width - total) / 2
    for _script, run, font in runs:
        draw.text((x, y), run, font=font, fill=fill)
        x += draw.textlength(run, font=font)


def _shape_for_pillow(text: str) -> str:
    """Reshape Arabic when Pillow lacks raqm (HarfBuzz); uses arabic-reshaper/bidi."""
    if not text or not _ARABIC_RE.search(text):
        return text
    try:
        from PIL import features

        if features.check("raqm"):
            return text
    except Exception:
        pass
    try:
        import arabic_reshaper

        reshaped = arabic_reshaper.reshape(text)
    except Exception:
        return text
    try:
        from bidi.algorithm import get_display

        return get_display(reshaped)
    except Exception:
        return reshaped


def _star(draw, cx: float, cy: float, radius: float, fill: str) -> None:
    points = []
    for index in range(10):
        angle = -math.pi / 2 + index * math.pi / 5
        r = radius if index % 2 == 0 else radius * 0.42
        points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    draw.polygon(points, fill=fill)


def _paste_avatar(image, draw, avatar: bytes, cx: int, cy: int, radius: int) -> None:
    from PIL import Image, ImageDraw

    try:
        photo = Image.open(io.BytesIO(avatar)).convert("RGB")
        side = min(photo.width, photo.height)
        left = (photo.width - side) // 2
        top = (photo.height - side) // 2
        photo = photo.crop((left, top, left + side, top + side)).resize(
            (radius * 2, radius * 2), Image.LANCZOS
        )
        mask = Image.new("L", (radius * 2, radius * 2), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, radius * 2 - 1, radius * 2 - 1], fill=255)
        image.paste(photo, (cx - radius, cy - radius), mask)
        draw.ellipse(
            [cx - radius, cy - radius, cx + radius, cy + radius], outline="#c8a63a", width=5
        )
    except Exception:
        logger.debug("certificate avatar paste failed", exc_info=True)


def _render_pillow(
    name: str,
    good: int,
    bad: int,
    tier: str,
    groups: int,
    date_str: str,
    avatar: bytes | None = None,
    base_dir: str | Path | None = None,
    reviews: list[dict] | None = None,
) -> bytes:
    from PIL import Image, ImageDraw

    reviews = _normalize_reviews(reviews)
    if base_dir is not None:
        try:
            ensure_fonts(base_dir)
        except Exception:
            logger.debug("certificate fonts ensure failed", exc_info=True)
    width = 960
    if reviews:
        height = 606 + len(reviews) * 28 + 22 + 110
    else:
        height = 700
    image = Image.new("RGB", (width, height), "#f7f1df")
    draw = ImageDraw.Draw(image)

    gold = "#a67c00"
    dark = "#2b2b2b"
    ink = "#7a1f1f"

    draw.rectangle([16, 16, width - 16, height - 16], outline=gold, width=6)
    draw.rectangle([34, 34, width - 34, height - 34], outline="#c8a63a", width=2)

    title_font = _font(48, bold=True, base_dir=base_dir)
    sub_font = _font(20, base_dir=base_dir)
    name_font = _font_for_text(name, 48, base_dir, bold=True)
    tier_font = _font(28, bold=True, base_dir=base_dir)
    small_font = _font(20, base_dir=base_dir)
    count_font = _font(24, bold=True, base_dir=base_dir)

    def center(text: str, y: float, font, fill: str = dark) -> None:
        text_width = draw.textlength(text, font=font)
        draw.text(((width - text_width) / 2, y), text, font=font, fill=fill)

    center("SERTIFIKAT", 42, title_font, gold)
    center("REPUTASI MEMBER", 102, sub_font, gold)

    # avatar circle (photo or initial placeholder)
    cx, cy, radius = width // 2, 196, 54
    if avatar:
        _paste_avatar(image, draw, avatar, cx, cy, radius)
    else:
        draw.ellipse(
            [cx - radius, cy - radius, cx + radius, cy + radius],
            fill="#efe6cc", outline="#c8a63a", width=5,
        )
        initial = (name.strip()[:1] or "?").upper()
        initial_font = _font_for_text(initial, 48, base_dir, bold=True)
        initial_width = draw.textlength(initial, font=initial_font)
        draw.text((cx - initial_width / 2, cy - 30), initial, font=initial_font, fill="#b08a1e")

    center("Diberikan kepada", 266, sub_font)
    _draw_mixed_name(draw, name[:40], 298, 48, base_dir, dark, width)
    draw.line([(width / 2 - 270, 386), (width / 2 + 270, 386)], fill="#c8a63a", width=2)
    center(tier.upper(), 398, tier_font, ink)

    # good reputation: gold stars; bad reputation: poop emoji 💩
    # rows with a zero count are skipped entirely (no "+0"/"-0" row)
    poop = _poop_image(28, base_dir=base_dir)
    rows = []
    if good > 0:
        rows.append(("good", good, min(good, 10)))
    if bad > 0:
        rows.append(("bad", bad, min(bad, 10)))
    for row_index, (row_kind, count, shown) in enumerate(rows):
        y = 470 + row_index * 56
        label = f"+{count}" if row_kind == "good" else f"-{count}"
        label_width = draw.textlength(label, font=count_font)
        spacing = 40
        row_width = shown * spacing
        start_x = (width - (row_width + 10 + label_width)) / 2
        if row_kind == "good":
            for index in range(shown):
                _star(draw, start_x + index * spacing + spacing / 2, y, 15, "#d4a017")
        elif poop is not None:
            for index in range(shown):
                image.paste(
                    poop,
                    (int(start_x + index * spacing + 6), int(y - 14)),
                    poop,
                )
        else:
            for index in range(shown):
                draw.ellipse(
                    [start_x + index * spacing + 8, y - 12, start_x + index * spacing + 32, y + 12],
                    fill="#7a4a1f",
                )
        draw.text(
            (start_x + row_width + 10, y - 16), label,
            font=count_font, fill=dark if row_kind == "good" else "#4a4a4a",
        )

    footer_y = 590
    if reviews:
        review_head_font = _font(18, bold=True, base_dir=base_dir)
        date_font = _font(12, bold=True, base_dir=base_dir)
        center("Review terakhir", 582, review_head_font, gold)
        left = 56
        max_right = width - 56
        for index, review in enumerate(reviews):
            y = 606 + index * 28
            x = left
            date_text = review["date"]
            if date_text:
                draw.text((x, y + 3), date_text, font=date_font, fill="#5a4a1f")
                x += draw.textlength(date_text, font=date_font) + 8
            if review["kind"] == "good":
                _star(draw, x + 8, y + 12, 7.5, "#d4a017")
                x += 23
            else:
                if poop is not None:
                    image.paste(poop.resize((16, 16), Image.LANCZOS), (int(x), int(y + 3)), poop.resize((16, 16), Image.LANCZOS))
                    x += 23
                else:
                    draw.ellipse([x, y + 4, x + 14, y + 18], fill="#7a4a1f")
                    x += 23
            giver = review["from"]
            if len(giver) > 20:
                giver = giver[:19].rstrip() + "…"
            if giver:
                x = _draw_runs(draw, x, y + 1, f"{giver}: ", 14, base_dir, dark, bold=True)
            text = review["alasan"].replace("\n", " ")
            _draw_runs(
                draw, x, y + 1, text, 14, base_dir,
                dark if review["kind"] == "good" else "#3f3f3f",
                max_right=max_right,
            )
        footer_y = 606 + len(reviews) * 28 + 22
    center(f"{date_str} · lintas grup · {groups} grup", footer_y, small_font, "#6b6b6b")
    center("SrabatSrobot", footer_y + 28, small_font, gold)

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


_INVISIBLE_NAME_CHARS = str.maketrans(
    "", "", "\u3164\uffa0\u115f\u1160\u200b\ufeff"
)


def _format_review_date(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        return datetime.datetime.strptime(raw[:10], "%Y-%m-%d").strftime("%d %b %Y")
    except Exception:
        return raw


def _normalize_reviews(reviews: list[dict] | None) -> list[dict]:
    normalized: list[dict] = []
    for review in (reviews or [])[:5]:
        normalized.append(
            {
                "date": _format_review_date(review.get("tanggal") or review.get("date")),
                "from": str(review.get("from") or "").strip(),
                "alasan": str(review.get("alasan") or "").strip(),
                "kind": "good" if review.get("kind") == "good" else "bad",
            }
        )
    return normalized


def clean_name(name: str) -> str:
    """Drop invisible filler chars (ㅤ etc.) that only render as tofu boxes."""
    return str(name or "").translate(_INVISIBLE_NAME_CHARS).strip()


def render_certificate(
    name: str,
    good: int,
    bad: int,
    tier: str,
    groups: int,
    date_str: str,
    avatar: bytes | None = None,
    base_dir: str | Path | None = None,
    reviews: list[dict] | None = None,
) -> bytes:
    """Render the certificate PNG (Node/Skia primary, Pillow fallback)."""
    name = clean_name(name) or str(name or "")
    reviews = _normalize_reviews(reviews)
    payload = {
        "name": name,
        "good": good,
        "bad": bad,
        "tier": tier,
        "groups": groups,
        "date": date_str,
        "reviews": reviews,
    }
    try:
        data = _render_node(payload, avatar, base_dir)
    except Exception:
        logger.exception("certificate node render crashed")
        data = None
    if data is not None:
        return data
    logger.info(
        "certificate: Pillow fallback (node=%s npm=%s node_deps=%s)",
        bool(_find_node()),
        bool(_find_npm()),
        node_deps_ready(),
    )
    return _render_pillow(
        name, good, bad, tier, groups, date_str, avatar, base_dir, reviews
    )
