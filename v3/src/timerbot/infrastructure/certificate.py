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

# (filename, urls to try in order) — all Noto / Montserrat / Playfair, OFL licensed.
FONT_SPECS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "Montserrat-Regular.ttf",
        ("https://github.com/JulietaUla/Montserrat/raw/master/fonts/ttf/Montserrat-Regular.ttf",),
    ),
    (
        "Montserrat-Medium.ttf",
        ("https://github.com/JulietaUla/Montserrat/raw/master/fonts/ttf/Montserrat-Medium.ttf",),
    ),
    (
        "Montserrat-SemiBold.ttf",
        ("https://github.com/JulietaUla/Montserrat/raw/master/fonts/ttf/Montserrat-SemiBold.ttf",),
    ),
    (
        "Montserrat-Bold.ttf",
        ("https://github.com/JulietaUla/Montserrat/raw/master/fonts/ttf/Montserrat-Bold.ttf",),
    ),
    (
        "Montserrat-ExtraBold.ttf",
        ("https://github.com/JulietaUla/Montserrat/raw/master/fonts/ttf/Montserrat-ExtraBold.ttf",),
    ),
    (
        "PlayfairDisplay-Italic.ttf",
        ("https://github.com/google/fonts/raw/main/ofl/playfairdisplay/PlayfairDisplay-Italic%5Bwght%5D.ttf",),
    ),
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


_WEIGHT_FILES = {
    400: "Montserrat-Regular.ttf",
    500: "Montserrat-Medium.ttf",
    600: "Montserrat-SemiBold.ttf",
    700: "Montserrat-Bold.ttf",
    800: "Montserrat-ExtraBold.ttf",
}


def _font(size: int, *, weight: int = 400, base_dir: str | Path | None = None):
    from PIL import ImageFont

    folder = fonts_dir(base_dir)
    candidates = [_WEIGHT_FILES.get(weight, "Montserrat-Regular.ttf")]
    if weight >= 600:
        candidates += ["NotoSans-Bold.ttf", "NotoSans-Regular.ttf"]
    else:
        candidates += ["NotoSans-Regular.ttf"]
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


def _serif_font(size: int, base_dir: str | Path | None = None):
    """Playfair Display Italic (variable font; weight 500 when supported)."""
    from PIL import ImageFont

    path = fonts_dir(base_dir) / "PlayfairDisplay-Italic.ttf"
    if path.exists():
        try:
            font = ImageFont.truetype(str(path), size=size)
            try:
                font.set_variation_by_axes([500])
            except Exception:
                pass
            return font
        except Exception:
            pass
    return _font(size, weight=500, base_dir=base_dir)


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


def _name_font_filename(text: str, weight: int = 700) -> str:
    """Pick the font matching the name's script for the Pillow fallback."""
    if _ARABIC_RE.search(text or ""):
        return "NotoSansArabic-Bold.ttf" if weight >= 600 else "NotoSansArabic-Regular.ttf"
    if _JAVANESE_RE.search(text or ""):
        return "NotoSansJavanese-Regular.ttf"
    return _WEIGHT_FILES.get(weight, "Montserrat-Regular.ttf")


def _font_for_text(text: str, size: int, base_dir, *, weight: int = 700):
    from PIL import ImageFont

    folder = fonts_dir(base_dir)
    candidates = [_name_font_filename(text, weight)]
    if weight >= 600:
        candidates.append("NotoSans-Bold.ttf")
    candidates.append("NotoSans-Regular.ttf")
    for filename in candidates:
        path = folder / filename
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except Exception:
                continue
    return _font(size, weight=weight, base_dir=base_dir)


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


def _font_for_script(script: str, run: str, size: int, base_dir, *, weight: int = 400):
    from PIL import ImageFont

    if script == "emoji":
        path = fonts_dir(base_dir) / "NotoEmoji-Regular.ttf"
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except Exception:
                pass
        return _font(size, weight=weight, base_dir=base_dir)
    if script == "arabic":
        return _font_for_text(run, size, base_dir, weight=weight)
    if script == "javanese":
        path = fonts_dir(base_dir) / "NotoSansJavanese-Regular.ttf"
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except Exception:
                pass
    return _font_for_text(run, size, base_dir, weight=weight)


def _run_widths(draw, text: str, size: int, base_dir, *, weight: int = 400):
    runs: list[tuple[str, str, object]] = []
    for script, run in _script_runs(text):
        font = _font_for_script(script, run, size, base_dir, weight=weight)
        if script == "arabic":
            run = _shape_for_pillow(run)
        runs.append((script, run, font))
    return runs


def _draw_runs(
    draw, x: float, y: float, text: str, size: int, base_dir, fill: str,
    *, weight: int = 400, max_right: float | None = None, ellipsis: bool = True,
    anchor: str | None = None,
) -> float:
    """Draw text with one font per script/emoji run; optionally truncate to max_right."""
    if max_right is not None:
        trimmed = False
        while text:
            runs = _run_widths(draw, text, size, base_dir, weight=weight)
            width = sum(draw.textlength(run, font=font) for _s, run, font in runs)
            if x + width <= max_right:
                break
            text = text[:-1]
            trimmed = True
        if trimmed and text:
            text = text.rstrip()[:-1].rstrip() + "…"
    runs = _run_widths(draw, text, size, base_dir, weight=weight)
    for _script, run, font in runs:
        draw.text((x, y), run, font=font, fill=fill, anchor=anchor)
        x += draw.textlength(run, font=font)
    return x


def _draw_mixed_name(
    draw, text: str, y: float, size: int, base_dir, fill: str, width: int, *, weight: int = 800
) -> None:
    """Draw a multi-script/emoji name centered on a baseline, one font per run."""
    runs = _run_widths(draw, text, size, base_dir, weight=weight)
    total = sum(draw.textlength(run, font=font) for _s, run, font in runs)
    x = (width - total) / 2
    for _script, run, font in runs:
        draw.text((x, y), run, font=font, fill=fill, anchor="ls")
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


def _star(draw, cx: float, cy: float, radius: float, fill: str, outline: str | None = None) -> None:
    points = []
    for index in range(10):
        angle = -math.pi / 2 + index * math.pi / 5
        r = radius if index % 2 == 0 else radius * 0.42
        points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    draw.polygon(points, fill=fill)
    if outline:
        draw.line(points + [points[0]], fill=outline, width=1)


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
    except Exception:
        logger.debug("certificate avatar paste failed", exc_info=True)


def _hex_rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return (int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16))


def _lerp_rgb(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _radial_background(width: int, height: int, inner: str = "#FDFBF6", outer: str = "#F3EDE0"):
    from PIL import Image

    sw, sh = 160, 115
    small = Image.new("RGB", (sw, sh))
    px = small.load()
    ic, oc = _hex_rgb(inner), _hex_rgb(outer)
    cx, cy = (sw - 1) / 2, (sh - 1) / 2
    maxd = math.hypot(cx, cy)
    for y in range(sh):
        for x in range(sw):
            t = min(1.0, math.hypot(x - cx, y - cy) / maxd)
            px[x, y] = _lerp_rgb(ic, oc, t)
    return small.resize((width, height), Image.BICUBIC)


def _draw_gradient_spaced(
    draw, image, text: str, cx: float, baseline: float, size: int, weight: int,
    spacing: float, base_dir, stops: list[tuple[float, str]],
) -> None:
    from PIL import Image, ImageDraw as _ImageDraw

    font = _font(size, weight=weight, base_dir=base_dir)
    chars = list(text)
    widths = [draw.textlength(ch, font=font) for ch in chars]
    total = sum(widths) + spacing * max(0, len(chars) - 1)
    mask = Image.new("L", image.size, 0)
    md = _ImageDraw.Draw(mask)
    x = cx - total / 2
    for ch, w in zip(chars, widths):
        md.text((x, baseline), ch, font=font, fill=255, anchor="ls")
        x += w + spacing
    top = baseline - size * 0.78
    bottom = baseline + size * 0.06
    strip = Image.new("RGB", (1, image.size[1]))
    for y in range(image.size[1]):
        t = min(1.0, max(0.0, (y - top) / max(1.0, bottom - top)))
        color = _hex_rgb(stops[-1][1])
        for i in range(len(stops) - 1):
            p0, c0 = stops[i]
            p1, c1 = stops[i + 1]
            if p0 <= t <= p1:
                local = (t - p0) / max(1e-6, p1 - p0)
                color = _lerp_rgb(_hex_rgb(c0), _hex_rgb(c1), local)
                break
        strip.putpixel((0, y), color)
    image.paste(strip.resize(image.size), (0, 0), mask)


def _draw_frame(draw, width: int, height: int, gold_outer: str, gold_inner: str) -> None:
    inset, radius = 40, 40
    l, t, r, b = inset, inset, width - inset, height - inset
    draw.line([(l + radius, t), (r - radius, t)], fill=gold_outer, width=3)
    draw.line([(r, t + radius), (r, b - radius)], fill=gold_outer, width=3)
    draw.line([(l + radius, b), (r - radius, b)], fill=gold_outer, width=3)
    draw.line([(l, t + radius), (l, b - radius)], fill=gold_outer, width=3)
    draw.arc([r - radius, t - radius, r + radius, t + radius], 90, 180, fill=gold_outer, width=3)
    draw.arc([r - radius, b - radius, r + radius, b + radius], 180, 270, fill=gold_outer, width=3)
    draw.arc([l - radius, b - radius, l + radius, b + radius], 270, 360, fill=gold_outer, width=3)
    draw.arc([l - radius, t - radius, l + radius, t + radius], 0, 90, fill=gold_outer, width=3)
    draw.rectangle([l + 10, t + 10, r - 10, b - 10], outline=gold_inner, width=2)


def _draw_rosette(image, cx: float, cy: float, r: float, color: str = "#E2D5B0", alpha: int = 140) -> None:
    from PIL import Image, ImageDraw

    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    rgb = _hex_rgb(color) + (alpha,)
    for i in range(12):
        a = i / 12 * math.tau
        px = cx + math.cos(a) * r * 0.82
        py = cy + math.sin(a) * r * 0.82
        pr = r * 0.28
        ld.ellipse([px - pr, py - pr, px + pr, py + pr], fill=rgb)
    rr = r * 0.86
    ld.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=rgb)
    ld.polygon(
        [
            (cx - r * 0.42, cy + r * 0.78), (cx - r * 0.52, cy + r * 1.55),
            (cx - r * 0.26, cy + r * 1.28), (cx - r * 0.08, cy + r * 1.55),
            (cx - r * 0.04, cy + r * 0.78),
        ],
        fill=rgb,
    )
    ld.polygon(
        [
            (cx + r * 0.04, cy + r * 0.78), (cx + r * 0.08, cy + r * 1.55),
            (cx + r * 0.26, cy + r * 1.28), (cx + r * 0.52, cy + r * 1.55),
            (cx + r * 0.42, cy + r * 0.78),
        ],
        fill=rgb,
    )
    ring = (247, 241, 227, min(255, alpha + 40))
    ld.ellipse([cx - r * 0.55, cy - r * 0.55, cx + r * 0.55, cy + r * 0.55], outline=ring, width=2)
    ld.line(
        [(cx - r * 0.18, cy), (cx - r * 0.04, cy + r * 0.14), (cx + r * 0.2, cy - r * 0.14)],
        fill=ring, width=3,
    )
    image.paste(layer.convert("RGB"), (0, 0), layer.split()[3])


def _community_label(title: str | None) -> str:
    """Footer org line: ``KOMUNITAS <current group title>`` (default fallback)."""
    clean = " ".join(str(title or "").split()).strip()
    name = clean.upper() if clean else "SRABATSROBOT"
    return name if name.startswith("KOMUNITAS ") else f"KOMUNITAS {name}"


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
    community: str | None = None,
) -> bytes:
    from PIL import Image, ImageDraw, ImageFilter

    reviews = _normalize_reviews(reviews)
    if base_dir is not None:
        try:
            ensure_fonts(base_dir)
        except Exception:
            logger.debug("certificate fonts ensure failed", exc_info=True)

    width, height = 1280, 920
    image = _radial_background(width, height)
    draw = ImageDraw.Draw(image)

    gold_outer = "#B89546"
    gold_inner = "#C6A659"
    gold_line = "#D4C5A1"
    dark = "#2B2B2B"
    ink = "#222222"
    maroon = "#6F1414"
    star_a = "#F7D358"
    star_edge = "#C99426"

    _draw_frame(draw, width, height, gold_outer, gold_inner)

    # ---- header ----------------------------------------------------------------
    _draw_gradient_spaced(
        draw, image, "SERTIFIKAT", width / 2, 160, 68, 800, 4, base_dir,
        [(0.0, "#9E7B2F"), (0.5, "#CFAF5E"), (1.0, "#A68232")],
    )

    def spaced_center(text: str, y: float, font, fill: str, spacing: float) -> None:
        chars = list(text)
        widths = [draw.textlength(ch, font=font) for ch in chars]
        total = sum(widths) + spacing * max(0, len(chars) - 1)
        x = (width - total) / 2
        for ch, w in zip(chars, widths):
            draw.text((x, y), ch, font=font, fill=fill, anchor="ls")
            x += w + spacing

    spaced_center("REPUTASI MEMBER", 203, _font(24, weight=400, base_dir=base_dir), "#2A2A2A", 6)

    # ---- avatar medallion ------------------------------------------------------
    cx, cy = width // 2, 327
    photo_r = 84
    shadow = Image.new("L", (width, height), 0)
    ImageDraw.Draw(shadow).ellipse([cx - 99, cy - 99 + 6, cx + 99, cy + 99 + 6], fill=40)
    shadow = shadow.filter(ImageFilter.GaussianBlur(9))
    image.paste((0, 0, 0), (0, 0), shadow)
    if avatar:
        _paste_avatar(image, draw, avatar, cx, cy, photo_r)
    else:
        draw.ellipse([cx - photo_r, cy - photo_r, cx + photo_r, cy + photo_r], fill="#EFE6CC")
        initial = (name.strip()[:1] or "?").upper()
        initial_font = _font_for_text(initial, 66, base_dir, weight=800)
        draw.text((cx, cy + 2), initial, font=initial_font, fill="#B08A1E", anchor="mm")
    # thick beveled gradient ring (concentric 1px rings, light -> dark)
    ring_widths = 11
    steps = 11
    for i in range(steps):
        t = i / max(1, steps - 1)
        rr = photo_r + 0.5 + ring_widths * (i + 0.5) / steps
        color = _lerp_rgb(_hex_rgb("#E7CC86"), _hex_rgb("#8E6D2A"), t)
        draw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=color, width=1)
    draw.ellipse(
        [cx - photo_r - 0.8, cy - photo_r - 0.8, cx + photo_r + 0.8, cy + photo_r + 0.8],
        outline=(255, 255, 255), width=1,
    )
    outer_r = 100
    draw.ellipse([cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r], outline="#B08B3C", width=3)

    # ---- recipient -------------------------------------------------------------
    draw.text(
        (width / 2, 462), "Diberikan kepada",
        font=_serif_font(22, base_dir), fill="#2D2D2D", anchor="ms",
    )

    name_text = name.upper()
    name_size = 56
    while name_size > 22:
        runs = _run_widths(draw, name_text, name_size, base_dir, weight=800)
        total = sum(draw.textlength(run, font=font) for _s, run, font in runs)
        if total <= 1040:
            break
        name_size -= 2
    _draw_mixed_name(draw, name_text, 523, name_size, base_dir, dark, width, weight=800)

    # gold diamond divider with tapered wings
    div_y = 540
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    for direction in (-1, 1):
        segments = 24
        for i in range(segments):
            t0 = i / segments
            t1 = (i + 1) / segments
            x0 = width / 2 + direction * (16 + (210 - 16) * t0)
            x1 = width / 2 + direction * (16 + (210 - 16) * t1)
            half0 = 1.6 * (1 - t0)
            half1 = 1.6 * (1 - t1)
            alpha = int(240 * (1 - t0) ** 1.2)
            ld.polygon(
                [(x0, div_y - half0), (x0, div_y + half0), (x1, div_y + half1), (x1, div_y - half1)],
                fill=(184, 149, 70, max(0, alpha)),
            )
    ld.polygon(
        [
            (width / 2, div_y - 7), (width / 2 + 7, div_y),
            (width / 2, div_y + 7), (width / 2 - 7, div_y),
        ],
        fill=(184, 147, 66, 255),
    )
    image.paste(layer.convert("RGB"), (0, 0), layer.split()[3])

    # humorous predicate: uppercase bold maroon
    tier_text = tier.upper()
    tier_size = 28
    while tier_size > 16:
        probe = _font(tier_size, weight=700, base_dir=base_dir)
        probe_w = sum(draw.textlength(ch, font=probe) for ch in tier_text) + max(0, len(tier_text) - 1)
        if probe_w <= 1040:
            break
        tier_size -= 2
    spaced_center(tier_text, 598, _font(tier_size, weight=700, base_dir=base_dir), maroon, 1)

    # ---- reputation pills ------------------------------------------------------
    pill_font = _font(18, weight=700, base_dir=base_dir)
    pill_pad_x, pill_h, pill_gap, pill_icon, pill_icon_gap = 28, 46, 20, 20, 10
    left_label = f"{good:,} POIN POSITIF"
    right_label = f"{bad:,} POIN NEGATIF"
    left_text_w = draw.textlength(left_label, font=pill_font)
    right_text_w = draw.textlength(right_label, font=pill_font)
    left_w = pill_pad_x + pill_icon + pill_icon_gap + left_text_w + pill_pad_x
    right_w = pill_pad_x + pill_icon + pill_icon_gap + right_text_w + pill_pad_x
    total_w = left_w + pill_gap + right_w
    pill_top = 622
    left_x = width / 2 - total_w / 2
    right_x = left_x + left_w + pill_gap

    shadow = Image.new("L", image.size, 0)
    sd = ImageDraw.Draw(shadow)
    for px0, pw in ((left_x, left_w), (right_x, right_w)):
        sd.rounded_rectangle(
            [px0, pill_top + 6, px0 + pw, pill_top + pill_h + 6], radius=pill_h // 2, fill=22
        )
    shadow = shadow.filter(ImageFilter.GaussianBlur(8))
    image.paste((0, 0, 0), (0, 0), shadow)

    poop_pill = _poop_image(pill_icon + 2, base_dir=base_dir)
    for px0, pw, kind, label in (
        (left_x, left_w, "star", left_label),
        (right_x, right_w, "poop", right_label),
    ):
        draw.rounded_rectangle(
            [px0, pill_top, px0 + pw, pill_top + pill_h],
            radius=pill_h // 2, fill="#FFFFFF", outline="#F0EAD8", width=1,
        )
        icon_cx = px0 + pill_pad_x + pill_icon / 2
        icon_cy = pill_top + pill_h / 2
        if kind == "star":
            _star(draw, icon_cx, icon_cy, pill_icon / 2 + 1, star_a, outline=star_edge)
        elif poop_pill is not None:
            image.paste(
                poop_pill,
                (int(icon_cx - (pill_icon + 2) / 2), int(icon_cy - (pill_icon + 2) / 2)),
                poop_pill,
            )
        draw.text(
            (px0 + pill_pad_x + pill_icon + pill_icon_gap, pill_top + pill_h / 2 + 1),
            label, font=pill_font, fill=ink, anchor="lm",
        )

    # ---- reviews: header line + 5-column grid ----------------------------------
    content_left, content_right = 100, width - 100
    header_text = "REVIEW TERAKHIR"
    header_font = _font(15, weight=700, base_dir=base_dir)
    header_w = sum(draw.textlength(ch, font=header_font) for ch in header_text) + max(
        0, len(header_text) - 1
    )
    draw.line([(content_left, 698), (width / 2 - header_w / 2 - 14, 698)], fill=gold_line, width=1)
    draw.line([(width / 2 + header_w / 2 + 14, 698), (content_right, 698)], fill=gold_line, width=1)
    spaced_center(header_text, 705, header_font, "#1E1E1E", 1)

    col_gap = 20
    col_w = (content_right - content_left - col_gap * 4) / 5
    review_size = 13
    review_line = 19
    meta_baseline = 734
    body_top = 752
    space_w = draw.textlength(" ", font=_font_for_text(" ", review_size, base_dir, weight=400))

    def token_width(text: str, weight: int) -> float:
        runs = _run_widths(draw, text, review_size, base_dir, weight=weight)
        return sum(draw.textlength(run, font=font) for _s, run, font in runs)

    poop_review = _poop_image(16, base_dir=base_dir)
    for index, review in enumerate(reviews):
        x = content_left + index * (col_w + col_gap)
        positive = review["kind"] == "good"
        date_font = _font(review_size, weight=400, base_dir=base_dir)
        cursor = x
        date_text = review["date"]
        if date_text:
            draw.text((cursor, meta_baseline), date_text, font=date_font, fill=ink, anchor="ls")
            cursor += draw.textlength(date_text, font=date_font)
            draw.text((cursor, meta_baseline), " | ", font=date_font, fill=ink, anchor="ls")
            cursor += draw.textlength(" | ", font=date_font)
        if positive:
            for i in range(5):
                _star(draw, cursor + 7 + i * 16, meta_baseline - 4, 6.5, star_a)
        elif poop_review is not None:
            image.paste(poop_review, (int(cursor), int(meta_baseline - 12)), poop_review)

        giver = review["from"]
        reason = review["alasan"].replace("\n", " ").strip()
        tokens: list[tuple[str, int]] = []
        if giver:
            tokens.append((f"{giver}:", 700))
        if reason:
            words = reason.split()
            for wi, word in enumerate(words):
                token = word
                if wi == 0:
                    token = '"' + token
                if wi == len(words) - 1:
                    token = token + '"'
                tokens.append((token, 400))
        lines: list[list[tuple[str, int, float]]] = []
        current: list[tuple[str, int, float]] = []
        current_w = 0.0

        def flush_line() -> None:
            nonlocal current, current_w
            if current:
                lines.append(current)
                current = []
                current_w = 0.0

        def push_token(text: str, weight: int, tw: float) -> None:
            nonlocal current_w
            gap = space_w if current else 0.0
            if current and current_w + gap + tw > col_w:
                flush_line()
            current.append((text, weight, tw))
            current_w += (space_w if len(current) > 1 else 0.0) + tw

        for text, weight in tokens:
            tw = token_width(text, weight)
            if tw <= col_w:
                push_token(text, weight, tw)
                continue
            # token wider than the column (long username / word): break it across lines
            flush_line()
            chunk = ""
            chunk_w = 0.0
            for ch in text:
                ch_w = token_width(ch, weight)
                if chunk and chunk_w + ch_w > col_w:
                    lines.append([(chunk, weight, chunk_w)])
                    chunk = ""
                    chunk_w = 0.0
                chunk += ch
                chunk_w += ch_w
            if chunk:
                push_token(chunk, weight, chunk_w)
        flush_line()
        if len(lines) > 3:
            lines = lines[:3]
            last = lines[2]
            ell_w = token_width("…", 400)
            while last:
                total = sum(t for _s, _w, t in last) + space_w * (len(last) - 1)
                if total + ell_w <= col_w:
                    break
                last.pop()
            last.append(("…", 400, ell_w))
        for li, line in enumerate(lines):
            y = body_top + li * review_line
            lx = x
            for ti, (text, weight, _tw) in enumerate(line):
                if ti > 0:
                    lx += space_w
                lx = _draw_runs(
                    draw, lx, y, text, review_size, base_dir, ink, weight=weight, anchor="ls"
                )
    if not reviews:
        draw.text(
            (width / 2, 760), "Belum ada review",
            font=_font(14, weight=400, base_dir=base_dir), fill="#6B6B6B", anchor="ms",
        )

    # ---- footer: divider + three columns ---------------------------------------
    draw.line([(content_left, 798), (content_right, 798)], fill=gold_line, width=1)
    draw.text(
        (content_left, 825), "Tanggal Penerbitan:",
        font=_font(14, weight=400, base_dir=base_dir), fill="#2C2C2C", anchor="ls",
    )
    draw.text(
        (content_left, 846), date_str,
        font=_font(15, weight=700, base_dir=base_dir), fill=ink, anchor="ls",
    )
    _draw_rosette(image, width // 2, 828, 24, "#E2D5B0", 128)
    draw.text(
        (width / 2, 825), "Terverifikasi di",
        font=_font(14, weight=400, base_dir=base_dir), fill="#2C2C2C", anchor="ms",
    )
    draw.text(
        (width / 2, 846), f"Lintas {groups} Grup Komunitas",
        font=_font(15, weight=700, base_dir=base_dir), fill=ink, anchor="ms",
    )
    org = _community_label(community)
    org_size = 15
    org_font = _font(org_size, weight=700, base_dir=base_dir)
    org_w = draw.textlength(org, font=org_font)
    while org_size > 9 and org_w > 520:
        org_size -= 1
        org_font = _font(org_size, weight=700, base_dir=base_dir)
        org_w = draw.textlength(org, font=org_font)
    while len(org) > 4 and org_w > 520:
        org = org[:-2].rstrip() + "…"
        org_w = draw.textlength(org, font=org_font)
    draw.text((content_right, 825), org, font=org_font, fill=ink, anchor="rs")
    draw.text(
        (content_right - org_w / 2, 846), "Ketua Komunitas",
        font=_font(14, weight=400, base_dir=base_dir), fill="#2C2C2C", anchor="ms",
    )

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


_INVISIBLE_NAME_CHARS = str.maketrans(
    "",
    "",
    "\u3164\uffa0\u115f\u1160\u200b\u200c\u200e\u200f"
    "\u202a\u202b\u202c\u202d\u202e\u2060\u2061\u2062\u2063\u2064"
    "\u00ad\u180e\ufeff",
)


def _format_review_date(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        return datetime.datetime.strptime(raw[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except Exception:
        return raw


def _normalize_reviews(reviews: list[dict] | None) -> list[dict]:
    """Normalise up to five DISTINCT reviews (identical ones collapse to one)."""
    normalized: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for review in reviews or []:
        item = {
            "date": _format_review_date(review.get("tanggal") or review.get("date")),
            "from": clean_name(str(review.get("from") or "")).strip(),
            "alasan": clean_name(str(review.get("alasan") or "")).strip(),
            "kind": "good" if review.get("kind") == "good" else "bad",
        }
        key = (" ".join(item["alasan"].casefold().split()), item["from"].casefold(), item["kind"])
        if key in seen:
            continue
        seen.add(key)
        normalized.append(item)
        if len(normalized) >= 5:
            break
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
    community: str | None = None,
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
        "community": community or "",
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
        name, good, bad, tier, groups, date_str, avatar, base_dir, reviews, community
    )
