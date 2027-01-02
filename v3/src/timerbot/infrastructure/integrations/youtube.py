"""yt-dlp backed YouTube tooling for the legacy ``/cyt`` command.

The legacy path called the dead ``qiospay.site`` API (NXDOMAIN since 2025), so
``/cyt`` now downloads with yt-dlp. yt-dlp is an optional dependency
(``pip install yt-dlp``); without it the handler reports a clear message.

Public helpers (all synchronous, callers use ``asyncio.to_thread``):

``probe_sync``      metadata only (title, channel, upload date, views, ...)
``download_sync``   download video (capped height) or audio (codec), returns
                    :class:`Download` carrying both the file and metadata
``thumbnail_sync``  fetch the thumbnail as JPEG (for the Telegram preview)
``build_caption``   caption text for the media message
``build_keyboard``  inline keyboard (audio formats + resolutions + link)
``parse_callback``  decode ``yt|kind|id|value[|uid]``
"""
from __future__ import annotations

import logging
import os
import queue
import shutil
import subprocess
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

#: Upload ceilings. The public Bot API rejects > 50 MB; a local Bot API server
#: running with ``--local`` allows "up to 2000 MB" (telegram-bot-api README /
#: core.telegram.org/bots/api) — 2000 MB decimal, NOT 2 GiB (2 147 483 648 B),
#: which would be over the documented limit and get rejected after the upload.
OFFICIAL_UPLOAD_LIMIT = 50 * 1024 * 1024
LOCAL_UPLOAD_LIMIT = 2000 * 1000 * 1000
#: Safety margin kept below the documented local ceiling: the Bot API counts
#: the multipart envelope as well, so a file exactly at 2000 MB can still be
#: rejected. Default local cap is therefore 1900 MB.
UPLOAD_HEADROOM_BYTES = 100 * 1000 * 1000
DEFAULT_LOCAL_UPLOAD_LIMIT = LOCAL_UPLOAD_LIMIT - UPLOAD_HEADROOM_BYTES
MAX_UPLOAD_BYTES = DEFAULT_LOCAL_UPLOAD_LIMIT
DEFAULT_MAX_HEIGHT = 720


def upload_limit(bot_api_url: str | None = None) -> int:
    """Max upload size for the active Bot API endpoint.

    A configured, non-official ``BOT_API_URL`` (local Bot API ``--local``)
    raises the ceiling to the documented 2000 MB minus a 100 MB safety margin
    (1900 MB default) so the multipart envelope never pushes a file over the
    limit; without it the documented 50 MB applies. ``YTDLP_MAX_FILESIZE_MB``
    overrides both.
    """
    override = os.environ.get("YTDLP_MAX_FILESIZE_MB", "").strip()
    if override:
        try:
            value = float(override)
            if value > 0:
                return int(value * 1000 * 1000)
        except ValueError:
            pass
    cleaned = (bot_api_url or "").strip()
    if cleaned and cleaned.lower() not in {"none", "official", "default"}:
        return DEFAULT_LOCAL_UPLOAD_LIMIT
    return OFFICIAL_UPLOAD_LIMIT

#: Audio formats offered as buttons -> yt-dlp FFmpegExtractAudio codec.
AUDIO_FORMATS: dict[str, str] = {
    "mp3": "mp3",
    "aac": "aac",
    "flac": "flac",
    "wav": "wav",
    "opus": "opus",
    "ogg": "vorbis",
}
#: Video heights offered as buttons.
VIDEO_HEIGHTS = (144, 360, 480, 720, 1080)


@dataclass(frozen=True)
class Download:
    """Result of a yt-dlp download (file + metadata)."""

    path: Path | None
    title: str = ""
    duration: int | None = None
    resolution: str = ""
    error: str | None = None
    video_id: str = ""
    channel: str = ""
    upload_date: str = ""
    view_count: int | None = None
    filesize: int = 0
    audio_only: bool = False
    audio_format: str = ""
    webpage_url: str = ""

    @property
    def ok(self) -> bool:
        return self.path is not None and self.error is None


@dataclass(frozen=True)
class VideoInfo:
    """Metadata extracted without downloading the media."""

    video_id: str = ""
    title: str = ""
    duration: int | None = None
    channel: str = ""
    upload_date: str = ""
    view_count: int | None = None
    description: str = ""
    thumbnail_url: str = ""
    webpage_url: str = ""
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.title)


def available() -> bool:
    """True when the optional ``yt_dlp`` module can be imported."""
    try:
        import importlib.util

        return importlib.util.find_spec("yt_dlp") is not None
    except Exception:
        return False


#: yt-dlp added ``js_runtimes`` in 2026.02.21; older builds ignore the option
#: and always fail with "Requested format is not available" on YouTube.
MIN_YTDLP = (2026, 2, 21)

#: Builds 2026.10.21/2026.10.26 cannot list a single YouTube format (the
#: ``web`` client was temporarily removed from the defaults, #18131); every
#: request fails "Requested format is not available" regardless of cookies or
#: JS runtime. Verified here: 2026.10.21/2026.10.26 fail, 2026.11.23 -> 31
#: formats, 2026.12.06/2026.12.12 -> 26 formats. Those broken builds were
#: published before the fix, so any version in this window must be rejected.
BROKEN_YTDLP_WINDOW = ((2026, 10, 21), (2026, 11, 23))


def ytdlp_version() -> str:
    """Installed yt-dlp version string, or ``""`` when unavailable."""
    try:
        from yt_dlp.version import __version__

        return str(__version__)
    except Exception:
        return ""


def _version_tuple(version: str) -> tuple[int, ...]:
    """``"2026.10.21"`` -> ``(2026, 10, 21)``; empty tuple when unparseable."""
    parts: list[int] = []
    for chunk in version.split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        if digits:
            parts.append(int(digits))
    return tuple(parts[:3])


def ytdlp_supports_js_runtime() -> bool:
    """True when the installed yt-dlp is new enough to accept ``js_runtimes``."""
    version = ytdlp_version()
    if not version:
        return False
    return _version_tuple(version) >= MIN_YTDLP


def ytdlp_broken() -> bool:
    """True for builds in the window where no YouTube format demuxes work."""
    parsed = _version_tuple(ytdlp_version())
    if not parsed:
        return False
    return BROKEN_YTDLP_WINDOW[0] <= parsed < BROKEN_YTDLP_WINDOW[1]


def rejected_runtimes() -> list[str]:
    """Human-readable list of runtimes found but below yt-dlp's minimum."""
    rejected: list[str] = []
    for runtime in ("deno", "node", "bun"):
        for candidate in _candidate_paths(runtime)[:4]:
            version = runtime_version(candidate, runtime)
            if version is None:
                continue
            minimum = MIN_RUNTIME_VERSIONS.get(runtime)
            if minimum and version < minimum:
                have = ".".join(str(n) for n in version)
                need = ".".join(str(n) for n in minimum)
                rejected.append(f"{runtime} {have} @ {candidate} (butuh >= {need})")
    return rejected


def runtime_diagnostic() -> str:
    """One-line state for failure hints: yt-dlp version, runtime, cookie file."""
    runtime = js_runtime()
    if runtime:
        name, options = next(iter(runtime.items()))
        where = options.get("path") or "path"
        runtime_text = f"{name}:{where}"
    else:
        runtime_text = f"TIDAK ADA (target: {_install_target()})"
    supported = ytdlp_supports_js_runtime()
    parts = [
        f"yt-dlp {ytdlp_version() or 'tidak terpasang'}",
        f"runtime {runtime_text}",
        "js_runtimes didukung" if supported else "TERLALU TUA (< 2026.02.21)",
    ]
    if ytdlp_broken():
        parts.append("VERSI RUSAK (2026.10.21/26) — upgrade ke >= 2026.11.23")
    if use_binary():
        binary = ytdlp_binary() or ""
        binary_version = _binary_version(Path(binary)) if binary else ""
        parts.append(f"backend binary yt-dlp_linux {binary_version}".strip())
    rejected = rejected_runtimes()
    if rejected:
        parts.append("ditolak: " + "; ".join(rejected[:3]))
    return " · ".join(parts)


def ffmpeg_location() -> str | None:
    """Path to ffmpeg for yt-dlp post-processing (``None`` when missing).

    Order: explicit env override, PATH, then the self-installed copy in
    ``<project>/storage/ffmpeg`` (and the bundled Hermes tools dir). Without
    ffmpeg yt-dlp cannot merge ``bv*+ba`` and only leaves ``.fNNN.mp4`` /
    ``.fNNN.webm`` fragments on disk — which used to surface as the confusing
    "file hasil download tidak ditemukan".
    """
    configured = os.environ.get("FFMPEG_LOCATION") or os.environ.get("YTDLP_FFMPEG")
    if configured and Path(configured).exists():
        return configured
    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path
    for root in project_roots():
        candidate = root / FFMPEG_STORE_DIR / FFMPEG_BINARY
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    for candidate in _extra_ffmpeg_dirs():
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


#: Where a self-installed ffmpeg lives (relative to a project root).
FFMPEG_STORE_DIR = "storage"
FFMPEG_BINARY = "ffmpeg"
#: Static ffmpeg build (yt-dlp's own FFmpeg-Builds project, linux gpl).
FFMPEG_URLS = {
    "x86_64": "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-master-latest-linux64-gpl.tar.xz",
    "aarch64": "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-master-latest-linuxarm64-gpl.tar.xz",
}


def _extra_ffmpeg_dirs() -> list[Path]:
    """Known bundled locations (Hermes tools, /usr/local/bin)."""
    import glob

    candidates: list[Path] = []
    for pattern in (
        "~/.hermes/tools/ffmpeg-*/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        "/opt/ffmpeg/bin/ffmpeg",
    ):
        for match in sorted(glob.glob(os.path.expanduser(pattern))):
            candidates.append(Path(match))
    return candidates


def ensure_ffmpeg(base_dir: Path | None = None) -> str | None:
    """Make sure ffmpeg exists; download the static build once when missing.

    Merging video+audio (``bv*+ba``) needs ffmpeg; without it yt-dlp writes
    separate ``.fNNN`` fragments and the download looks "missing". Blocking
    network call: run via ``asyncio.to_thread``. Returns the ffmpeg path.
    """
    import platform
    import tarfile

    existing = ffmpeg_location()
    if existing:
        return existing
    target = (Path(base_dir) if base_dir is not None else project_roots()[0]) / FFMPEG_STORE_DIR / FFMPEG_BINARY
    url = FFMPEG_URLS.get(platform.machine().lower())
    if not url:
        logger.warning("ffmpeg auto-install: architecture %s not supported", platform.machine())
        return None
    try:
        import urllib.request

        target.parent.mkdir(parents=True, exist_ok=True)
        archive = target.parent / "ffmpeg.tar.xz"
        request = urllib.request.Request(url, headers={"User-Agent": "timerbot"})
        with urllib.request.urlopen(request, timeout=600) as response:  # noqa: S310
            expected = response.headers.get("Content-Length")
            size = 0
            with archive.open("wb") as handle:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
                    size += len(chunk)
        if expected and expected.isdigit() and size != int(expected):
            archive.unlink(missing_ok=True)
            logger.warning("ffmpeg download incomplete (%s of %s)", size, expected)
            return None
        with tarfile.open(archive) as tar:
            member = next(
                (m for m in tar.getmembers()
                 if m.name.endswith("/bin/ffmpeg") or m.name == "ffmpeg"),
                None,
            )
            if member is None:
                logger.warning("ffmpeg archive has no ffmpeg binary")
                archive.unlink(missing_ok=True)
                return None
            extracted = tar.extractfile(member)
            if extracted is None:
                return None
            target.write_bytes(extracted.read())
        archive.unlink(missing_ok=True)
        os.chmod(target, 0o755)
        logger.info("installed ffmpeg at %s (%d byte)", target, target.stat().st_size)
        return str(target)
    except Exception as exc:  # pragma: no cover - network/disk failure
        logger.warning("ffmpeg auto-install failed (target %s): %s", target, exc)
        return None


def _format_for(max_height: int) -> str:
    """Prefer a video+audio merge capped at ``max_height``.

    ``bestvideo`` alone is video-only on YouTube; without a separate audio
    stream Telegram receives a silent file. The trailing ``/b`` keeps very old
    videos (single pre-merged stream) working.
    """
    return (
        f"bv*[height<={max_height}]+ba/b[height<={max_height}]/b"
        " / worst"  # last resort: any playable stream
    )


#: Extra places a JS runtime hides in when the PM2/systemd PATH is thin
#: (nvm, fnm, volta, the Hermes tool dir, system package locations).
_RUNTIME_SEARCH_DIRS = (
    "/usr/local/bin",
    "/usr/bin",
    "/bin",
    "/snap/bin",
    "~/.local/bin",
    "~/.nvm/versions/node",
    "~/.volta/bin",
    "~/.fnm/current/bin",
    "~/.deno/bin",
    "~/.bun/bin",
    "~/.hermes/tools",
    "/opt/node/bin",
    "/opt/homebrew/bin",
)


def _runtime_candidates(runtime: str) -> list[str]:
    """Every existing path that could be ``runtime`` (node/deno/bun)."""
    import glob
    import shutil

    found: list[str] = []
    on_path = shutil.which(runtime)
    if on_path:
        found.append(on_path)
    for base in _RUNTIME_SEARCH_DIRS:
        expanded = os.path.expanduser(base)
        if base.endswith("node") and os.path.isdir(expanded):
            # ~/.nvm/versions/node/v22.x/bin/node -> pick the newest match
            for candidate in sorted(glob.glob(os.path.join(expanded, "*", "bin", runtime))):
                if os.access(candidate, os.X_OK):
                    found.append(candidate)
            continue
        direct = os.path.join(expanded, runtime)
        if os.access(direct, os.X_OK):
            found.append(direct)
        if os.path.isdir(expanded):
            for candidate in sorted(glob.glob(os.path.join(expanded, "*", "bin", runtime))):
                if os.access(candidate, os.X_OK):
                    found.append(candidate)
    # newest/nvm matches last win: prefer the last candidate found
    unique: list[str] = []
    for path in found:
        if path not in unique:
            unique.append(path)
    return unique


#: Where a self-installed deno binary lives (relative to the project dir).
DENO_STORE_DIR = "storage"
DENO_BINARY = "deno"
#: Official deno release archive per architecture (linux only auto-install).
_DENO_URLS = {
    "x86_64": "https://github.com/denoland/deno/releases/latest/download/"
    "deno-x86_64-unknown-linux-gnu.zip",
    "aarch64": "https://github.com/denoland/deno/releases/latest/download/"
    "deno-aarch64-unknown-linux-gnu.zip",
}


def project_roots() -> list[Path]:
    """Roots a ``storage/`` dir may legitimately live under, best first.

    A bot started by PM2/systemd can have a cwd different from the package
    ``BASE_DIR`` (e.g. cwd ``/home/u/v3`` while BASE_DIR is ``/home/u/v3/v3``),
    and a shell command typed by an admin resolves relative paths against the
    cwd. So every candidate root is checked: the explicit override, the
    package BASE_DIR, the cwd, and their parents, each with a ``v3`` suffix
    variant. The first entry is the canonical install location.
    """
    roots: list[Path] = []
    env_base = os.environ.get("TIMERBOT_BASE_DIR")
    if env_base:
        roots.append(Path(env_base))
    try:
        from timerbot.config import BASE_DIR as _base

        roots.append(Path(_base))
    except Exception:  # pragma: no cover - odd import contexts
        pass
    cwd = Path.cwd()
    for depth in range(3):
        base = cwd if depth == 0 else cwd.parents[depth - 1]
        roots.extend([base, base / "v3"])
    unique: list[Path] = []
    for root in roots:
        try:
            resolved = root.resolve()
        except OSError:  # pragma: no cover - broken symlink
            resolved = root
        if resolved not in unique:
            unique.append(resolved)
    return unique


def _deno_candidates() -> list[Path]:
    """Every place a manually or self-installed deno may live, in priority order."""
    candidates: list[Path] = []
    for base in project_roots():
        candidate = base / DENO_STORE_DIR / DENO_BINARY
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


#: Error text from the last auto-install attempt (for the chat report).
LAST_INSTALL_ERROR = ""
#: Full traceback of the last auto-install failure (for the chat report).
LAST_INSTALL_TRACEBACK = ""
#: Full traceback of the last download/probe failure (for the chat report).
LAST_FAILURE_TRACEBACK = ""


def _install_target(base_dir: Path | None = None) -> Path:
    """Canonical location for a fresh deno install.

    An explicit ``base_dir`` (the bot's ``settings.base_dir``) wins so the
    handler and the lookup agree; otherwise the first project root (BASE_DIR).
    Never a cwd-relative path that depends on where PM2 happened to start.
    """
    if base_dir is not None:
        return Path(base_dir) / DENO_STORE_DIR / DENO_BINARY
    return _deno_candidates()[0]


def _deno_target() -> Path:
    """Location of a self-installed deno binary (an existing one wins).

    ``TIMERBOT_BASE_DIR`` then the package ``BASE_DIR`` come first; if neither
    has the file, an existing binary in any other candidate is returned, and
    otherwise the canonical (first) path is used for a fresh install.
    """
    candidates = _deno_candidates()
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return candidates[0]


def _file_size(path: Path) -> int:
    """Size in bytes, ``0`` when the file is gone."""
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _nearest_existing(path: Path) -> Path:
    """First ancestor of ``path`` that exists (for a writability check)."""
    current = path
    while not current.exists() and current != current.parent:
        current = current.parent
    return current


def ensure_js_runtime(base_dir: Path | None = None) -> str | None:
    """Make sure a JS runtime exists; auto-install deno when none is found.

    YouTube's challenge needs node/deno/bun. A server that has none fails with
    ``Requested format is not available`` even with valid cookies, so when the
    search finds nothing this downloads the official deno release once into
    ``<base_dir>/storage/deno`` (chmod 755) and returns its path. Blocking
    network call: run it via ``asyncio.to_thread`` from handlers.

    Returns the runtime key (``"deno"``) or ``None`` when installation failed.
    """
    import platform
    import zipfile

    # 1) anything already available (version + smoke-tested) wins, no download
    if js_runtime() is not None:
        return next(iter(js_runtime()))
    globals()["LAST_INSTALL_ERROR"] = ""
    globals()["LAST_INSTALL_TRACEBACK"] = ""
    # 2) an earlier auto-install may already be on disk — but only reuse it
    #    when it still runs; a corrupt/truncated binary is replaced below
    target = _install_target(base_dir)
    if not os.access(target.parent if target.parent.exists() else _nearest_existing(target.parent), os.W_OK):
        # A read-only project dir (or a root-owned v3/) must not silently
        # produce "no runtime": fall back to the first writable root.
        for root in project_roots():
            candidate = root / DENO_STORE_DIR / DENO_BINARY
            parent = _nearest_existing(candidate.parent)
            if os.access(parent, os.W_OK):
                target = candidate
                break
    if target.is_file() and os.access(target, os.X_OK) and runtime_supported("deno", str(target)):
        os.environ["YTDLP_JS_RUNTIME"] = f"deno:{target}"
        logger.info("reusing deno runtime at %s", target)
        return "deno"
    if target.is_file():
        logger.warning("stored deno at %s failed the smoke test; re-installing", target)
    url = _DENO_URLS.get(platform.machine().lower())
    if not url:
        logger.warning("deno auto-install: architecture %s not supported", platform.machine())
        return None
    last_error = ""
    try:
        import urllib.request

        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_zip = target.parent / "deno.zip"
        request = urllib.request.Request(url, headers={"User-Agent": "timerbot"})
        # Stream to disk: the archive is ~43 MB; reading it fully with a 120 s
        # urlopen timeout fails on slow links and the failure used to be
        # swallowed (the bot then reported "no runtime" again, silently).
        with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310
            expected = response.headers.get("Content-Length")
            size = 0
            with tmp_zip.open("wb") as handle:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
                    size += len(chunk)
        if expected and expected.isdigit() and size != int(expected):
            last_error = f"unduhan tidak lengkap ({size} dari {expected} byte)"
            raise OSError(last_error)
        with zipfile.ZipFile(tmp_zip) as zf:
            member = next((name for name in zf.namelist() if name == "deno"), None)
            if member is None:
                last_error = "arsip deno tidak memuat biner 'deno'"
                raise OSError(last_error)
            target.write_bytes(zf.read(member))
        tmp_zip.unlink(missing_ok=True)
        os.chmod(target, 0o755)
        logger.info("installed deno runtime at %s (%d byte)", target, target.stat().st_size)
        if not runtime_supported("deno", str(target)):
            detail = LAST_RUNTIME_ERROR or runtime_version(str(target), "deno") or "unknown"
            last_error = f"biner deno hasil unduhan gagal smoke test: {detail}"
            globals()["LAST_INSTALL_ERROR"] = last_error
            # The traceback for a smoke failure is a synthetic stack (there was
            # no exception): record where it failed and the runtime output.
            globals()["LAST_INSTALL_TRACEBACK"] = (
                "deno smoke test failed\n"
                f"  command: {_smoke_command('deno', str(target))[0]}\n"
                f"  detail : {detail}\n"
                f"  binary : {target} ({_file_size(target)} byte)\n"
                f"  version: {runtime_version(str(target), 'deno')}"
            )
            logger.warning("installed deno at %s failed the smoke test (%s)", target, detail)
            # A timeout means the machine is just slow to start the 100 MB
            # binary: keep the download so the next `/cyt` retries it instead
            # of pulling 43 MB again. A real execution error discards it.
            if "time-out" not in (LAST_RUNTIME_ERROR or ""):
                target.unlink(missing_ok=True)
            return None
        os.environ["YTDLP_JS_RUNTIME"] = f"deno:{target}"
        globals()["LAST_INSTALL_ERROR"] = ""
        return "deno"
    except Exception as exc:  # pragma: no cover - network/disk failure
        last_error = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        globals()["LAST_INSTALL_ERROR"] = last_error
        globals()["LAST_INSTALL_TRACEBACK"] = traceback.format_exc()
        logger.warning("deno auto-install failed (target %s): %s\n%s",
                       target, exc, traceback.format_exc())
        return None


#: Minimum runtime versions yt-dlp accepts for its JS challenge solver
#: (``yt_dlp/utils/_jsruntime.py``). Anything older is silently ignored and
#: every YouTube format request fails with "Requested format is not available".
MIN_RUNTIME_VERSIONS: dict[str, tuple[int, ...]] = {
    "node": (22, 0, 0),
    "deno": (2, 3, 0),
    "bun": (1, 2, 11),
}


def runtime_version(path: str, runtime: str) -> tuple[int, ...] | None:
    """Run ``<runtime> --version`` and parse the version tuple.

    Returns ``None`` when the binary cannot be executed or prints no version.
    """
    args = ["--version"]
    if runtime == "quickjs":
        args = ["--help"]
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [path, *args],
            capture_output=True,
            text=True,
            timeout=10,
            env=child_env(),
        )
    except Exception:
        return None
    output = (result.stdout or "") + (result.stderr or "")
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue
        token = _version_token(line)
        numbers: list[int] = []
        for chunk in token.replace("-", ".").split("."):
            digits = "".join(ch for ch in chunk if ch.isdigit())
            if digits:
                numbers.append(int(digits))
            if len(numbers) == 3:
                break
        if numbers:
            return tuple(numbers)
    return None


def _version_token(line: str) -> str:
    """Pick the version token out of one ``--version`` output line.

    Handles ``v22.23.5`` (node), ``deno 2.9.10``, ``bun 1.2.11`` and
    ``QuickJS-ng version 0.9.0`` / ``QuickJS version 2025-09-13``.
    """
    parts = line.split()
    lowered = line.lower()
    if lowered.startswith(("quickjs", "quickjs-ng")):
        return parts[-1]
    if len(parts) >= 2 and parts[0].lower() in {"deno", "bun"}:
        return parts[1]
    return parts[-1]


def runtime_supported(runtime: str, path: str) -> bool:
    """True when ``path`` is a ``runtime`` binary at/above yt-dlp's minimum.

    Also run a one-line smoke test: a binary can answer ``--version`` fine and
    still fail when actually executing a script (a corrupted deno cache, a
    wrapper that swallows stdin). yt-dlp would accept it, fail the challenge
    and report only "Requested format is not available", so the broken runtime
    is filtered out here instead.
    """
    minimum = MIN_RUNTIME_VERSIONS.get(runtime)
    version = runtime_version(path, runtime)
    if version is None:
        return False
    if minimum is not None and version < minimum:
        return False
    return runtime_smoke_test(runtime, path)


#: Why the last smoke test failed (stderr tail or "timeout"), for chat reports.
LAST_RUNTIME_ERROR = ""

#: A first deno run spawns/decompresses the ~100 MB binary; a slow VM can take
#: well over the 15 s used before, which looked like "the runtime is broken".
SMOKE_TEST_TIMEOUT = 60


def _smoke_command(runtime: str, path: str) -> tuple[list[str], bool]:
    """argv + whether the script goes through stdin (else ``-e``)."""
    if runtime == "deno":
        return [path, "run", "--no-config", "--no-prompt", "--no-remote", "--no-npm", "-"], True
    if runtime in {"node", "bun"}:
        return [path, "-"], True
    if runtime == "quickjs":
        return [path, "-e", "console.log('ok')"], False
    return [], False


#: PM2 (and node cluster parents) export these to children; deno reads
#: NODE_CHANNEL_FD and dies with "Failed to open IPC channel from
#: NODE_CHANNEL_FD (3): fd is not from BiPipe". Every child we spawn gets a
#: clean environment without them, and they are dropped from ``os.environ`` at
#: import so the Python yt-dlp path (which copies os.environ for deno) is fixed
#: as well — the Python bot process never uses PM2's node IPC.
_NODE_PARENT_VARS = (
    "NODE_CHANNEL_FD",
    "NODE_CHANNEL_SERIALIZATION_MODE",
    "NODE_UNIQUE_ID",
)
for _name in _NODE_PARENT_VARS:
    os.environ.pop(_name, None)


def child_env(extra: dict | None = None) -> dict:
    """Environment for runtime/yt-dlp subprocesses: no inherited node IPC vars.

    The bot often runs under PM2, which passes ``NODE_CHANNEL_FD`` down; deno
    and node treat it as an IPC channel and abort. Removing the variable (the
    fd itself is not inherited unless passed explicitly) makes them work.
    """
    env = {key: value for key, value in os.environ.items() if key not in _NODE_PARENT_VARS}
    if extra:
        env.update(extra)
    return env


def _smoke_env(runtime: str, path: str) -> dict:
    """Environment for the smoke run: a private cache dir under storage/."""
    extra: dict = {}
    if runtime == "deno":
        # The bot's HOME may be read-only; without a writable DENO_DIR deno
        # aborts before evaluating the script.
        extra["DENO_DIR"] = os.environ.get("DENO_DIR") or str(Path(path).parent / ".deno_cache")
    return child_env(extra)


def runtime_smoke_test(runtime: str, path: str, *, timeout: float | None = None) -> bool:
    """Run a tiny script through the runtime; False when it cannot execute.

    A deno first run unpacks ~100 MB of caches, so the timeout is generous
    (60 s) and configurable; a time-out is recorded separately so a slow
    machine is not mistaken for a broken binary (retried with a longer limit).
    """
    global LAST_RUNTIME_ERROR
    command, via_stdin = _smoke_command(runtime, path)
    if not command:
        return True
    limit = timeout or SMOKE_TEST_TIMEOUT
    attempts = [limit]
    if runtime == "deno":
        attempts.append(max(limit * 3, 180))  # slow VM: one longer retry
    for attempt, wait in enumerate(attempts):
        try:
            completed = subprocess.run(  # noqa: S603 - fixed argv
                command,
                input="console.log('ok')" if via_stdin else None,
                capture_output=True,
                text=True,
                timeout=wait,
                env=_smoke_env(runtime, path),
            )
        except subprocess.TimeoutExpired:
            LAST_RUNTIME_ERROR = f"{runtime}: smoke test time-out ({wait:.0f}s)"
            if attempt + 1 < len(attempts):
                logger.info("smoke test timed out after %.0fs, retrying with a longer limit", wait)
                continue
            return False
        except Exception as exc:
            LAST_RUNTIME_ERROR = f"{runtime}: {exc}"
            return False
        ok = (completed.returncode == 0 or runtime == "quickjs") and "ok" in (completed.stdout or "")
        LAST_RUNTIME_ERROR = "" if ok else (
            f"{runtime}: exit {completed.returncode} "
            f"{(completed.stderr or completed.stdout or '').strip()[:200]}"
        )
        return ok
    return False


def _candidate_paths(runtime: str) -> list[str]:
    """All paths that might be ``runtime``, version-checked ones first.

    For deno the self-installed copy in the project ``storage`` dir is part of
    the list, so it is evaluated with the other deno candidates and therefore
    *before* any node: the previous ordering let a node found on PATH shadow a
    working stored deno.
    """
    import shutil

    paths: list[str] = []
    on_path = shutil.which(runtime)
    if on_path:
        paths.append(on_path)
    for candidate in _runtime_candidates(runtime):
        if candidate not in paths:
            paths.append(candidate)
    if runtime == "deno":
        for stored in _deno_candidates():
            if stored.is_file() and os.access(stored, os.X_OK) and str(stored) not in paths:
                paths.append(str(stored))
    return paths


def js_runtime() -> dict | None:
    """JavaScript runtime configuration for yt-dlp's YouTube challenge solver.

    A JS runtime (node/deno/bun) is required for YouTube's signature and
    ``n``-param challenge; without it yt-dlp only offers images and every
    format request fails with "Requested format is not available".

    yt-dlp also enforces minimum versions (node >= 22, deno >= 2.3, bun >=
    1.2.11) and silently ignores an older binary — the failure then looks the
    same as having no runtime at all. So each candidate is version-checked:
    an old ``node`` on PATH no longer shadows a working deno.

    ``YTDLP_JS_RUNTIME`` may hold ``node:/path/to/node`` and wins outright.
    """
    configured = os.environ.get("YTDLP_JS_RUNTIME")
    if configured:
        name, _, path = configured.partition(":")
        runtime = name.strip().lower()
        if runtime in {"node", "deno", "bun", "quickjs"}:
            # A path-set runtime must still exist: a stored env var survives the
            # binary being deleted and would make the bot report a runtime that
            # is not there (and every download fail).
            if not path.strip() or runtime_supported(runtime, path.strip()):
                return {runtime: {"path": path.strip()} if path.strip() else {}}
            logger.warning(
                "YTDLP_JS_RUNTIME points at unusable runtime %s:%s; ignoring it",
                runtime, path.strip(),
            )
    # deno first: it is the runtime yt-dlp recommends and default-enables
    for runtime in ("deno", "node", "bun"):
        for candidate in _candidate_paths(runtime):
            if runtime_supported(runtime, candidate):
                return {runtime: {"path": candidate}}
    # a self-installed deno from ensure_js_runtime() (project storage dir)
    for stored in _deno_candidates():
        if stored.is_file() and os.access(stored, os.X_OK) and runtime_supported("deno", str(stored)):
            return {"deno": {"path": str(stored)}}
    return None


# --------------------------------------------------------------------------
# Standalone yt-dlp binary backend
# --------------------------------------------------------------------------
#
# yt-dlp >= 2026.10.26 requires Python >= 3.11. A bot running on Python 3.10
# can never pip-upgrade past 2026.10.21, and that build cannot list a single
# YouTube format (#18131). The official ``yt-dlp_linux`` self-contained binary
# has no such limit, so when the Python module is missing/too old/broken (or
# YTDLP_BINARY is set) the helpers shell out to that binary instead.
#
# The binary is auto-downloaded once to <project>/storage/yt-dlp (chmod 755),
# exactly like the deno runtime.

YTDLP_STORE_DIR = "storage"
YTDLP_BINARY_NAME = "yt-dlp"
YTDLP_BINARY_URLS = {
    "x86_64": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux",
    "aarch64": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux_aarch64",
    "armv7l": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux_armv7l",
}


def _ytdlp_binary_candidates() -> list[Path]:
    """Where a standalone yt-dlp binary may live (env, BASE_DIR, cwd)."""
    paths: list[Path] = []
    configured = os.environ.get("YTDLP_BINARY")
    if configured:
        paths.append(Path(configured).expanduser())
    for base in _deno_candidates_base():
        for name in (YTDLP_BINARY_NAME, "ytdlp"):
            candidate = base / YTDLP_STORE_DIR / name
            if candidate not in paths:
                paths.append(candidate)
    return paths


def _ytdlp_binary_base() -> Path:
    """Canonical directory for the auto-installed binary (first base)."""
    bases = _deno_candidates_base()
    return bases[0]


def _deno_candidates_base() -> list[Path]:
    """Project roots to check, most authoritative first (BASE_DIR, env, cwd)."""
    return project_roots()


def ytdlp_binary() -> str | None:
    """Path to a usable standalone yt-dlp binary, or ``None``.

    A binary is usable when it runs and reports a version that is neither too
    old for ``js_runtimes`` nor in the broken 2026.10.21/26 window.
    """
    for candidate in _ytdlp_binary_candidates():
        if candidate.is_file() and os.access(candidate, os.X_OK):
            version = _binary_version(candidate)
            if version and _usable_version(version):
                return str(candidate)
    return None


def _binary_version(path: Path) -> str:
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv
            [str(path), "--version"], capture_output=True, text=True, timeout=30,
            env=child_env(),
        )
    except Exception:
        return ""
    for line in (completed.stdout or "").splitlines():
        line = line.strip()
        if line and line[0].isdigit():
            return line.split()[0]
    return ""


def _usable_version(version: str) -> bool:
    """True when ``version`` supports js_runtimes and is not a broken build."""
    parsed = _version_tuple(version)
    if not parsed or parsed < MIN_YTDLP:
        return False
    return not (BROKEN_YTDLP_WINDOW[0] <= parsed < BROKEN_YTDLP_WINDOW[1])


def ensure_ytdlp_binary(base_dir: Path | None = None) -> str | None:
    """Make sure a usable yt-dlp exists; auto-install the official binary.

    Only called when the Python module is unusable (old Python, broken build,
    or not installed). Downloads the self-contained ``yt-dlp_linux`` once into
    ``<base_dir>/storage/yt-dlp`` (chmod 755). Blocking: use to_thread.
    Returns the binary path (or ``"python"`` when the module is fine).
    """
    if python_ytdlp_usable():
        return "python"
    existing = ytdlp_binary()
    if existing:
        return existing
    import platform
    import urllib.request

    target = (Path(base_dir) if base_dir is not None else _ytdlp_binary_base()) / YTDLP_STORE_DIR / YTDLP_BINARY_NAME
    url = YTDLP_BINARY_URLS.get(platform.machine().lower())
    if not url:
        return None
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "timerbot"})
        with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310
            payload = response.read()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        os.chmod(target, 0o755)
        logger.info("installed standalone yt-dlp binary at %s", target)
        return str(target)
    except Exception as exc:  # pragma: no cover - network/disk failure
        logger.warning("yt-dlp binary auto-install failed: %s", exc)
        return None


def _runtime_choices() -> list[dict]:
    """Every usable JS runtime, preferred first, for retry-on-failure.

    ``js_runtime()`` picks one; a runtime can still fail at solving the
    challenge (e.g. a wrapper that rejects yt-dlp's ``--permission`` flag), so
    the helpers try the remaining supported runtimes before giving up.
    """
    choices: list[dict] = []
    configured = os.environ.get("YTDLP_JS_RUNTIME")
    if configured:
        name, _, path = configured.partition(":")
        runtime = name.strip().lower()
        if runtime in {"node", "deno", "bun", "quickjs"} and (
            not path.strip() or runtime_supported(runtime, path.strip())
        ):
            choices.append({runtime: {"path": path.strip()} if path.strip() else {}})
    for runtime in ("deno", "node", "bun"):
        for candidate in _candidate_paths(runtime):
            if runtime_supported(runtime, candidate):
                entry = {runtime: {"path": candidate}}
                if entry not in choices:
                    choices.append(entry)
    for stored in _deno_candidates():
        if stored.is_file() and os.access(stored, os.X_OK) and runtime_supported("deno", str(stored)):
            entry = {"deno": {"path": str(stored)}}
            if entry not in choices:
                choices.append(entry)
    return choices


def _binary_common_args(cookies: str | None, runtime: dict | None = None) -> list[str]:
    """Common CLI flags mirroring :func:`_base_options`.

    ``runtime`` overrides the auto-chosen runtime (used by the retry loop).
    """
    # NOTE: no --no-warnings here. yt-dlp prints the real reason a JS runtime
    # failed ("Error solving 2 challenge requests using deno provider: ...")
    # as a WARNING; suppressing warnings left only the generic "Requested
    # format is not available" and made every failure look identical.
    args: list[str] = [
        # NOTE: no --no-progress here. The download path passes --progress +
        # a --progress-template to stream samples; --no-progress would cancel
        # it and every status message stayed frozen until the file finished.
        "--no-playlist",
        "--playlist-items",
        "1",
        "--socket-timeout",
        "30",
        "--retries",
        "3",
        "--fragment-retries",
        "5",
        "--concurrent-fragments",
        str(worker_count()),
    ]
    location = ffmpeg_location()
    if location:
        args += ["--ffmpeg-location", location]
    chosen = runtime if runtime is not None else js_runtime()
    if chosen:
        name, options = next(iter(chosen.items()))
        args += ["--js-runtimes", f"{name}:{options.get('path')}" if options.get("path") else name]
        args += ["--remote-components", "ejs:github"]
    if cookies:
        args += ["--cookies", cookies]
    return args


#: Error fragment meaning "the JS runtime could not solve the challenge".
CHALLENGE_ERROR_MARKERS = (
    "requested format is not available",
    "only images are available",
    "challenge solving failed",
    "no supported javascript runtime",
)


def _looks_like_runtime_failure(message: str) -> bool:
    lowered = message.lower()
    return any(marker in lowered for marker in CHALLENGE_ERROR_MARKERS)


#: Prefix used by the ``--progress-template`` lines in :func:`_run_binary`.
PROGRESS_PREFIX = "__TB__"
#: Prefix of the ``--print`` line with the title/metadata.
META_PREFIX = "__TBMETA__"
#: Prefix of the ``after_move`` ``--print`` line (final file path).
DONE_PREFIX = "__TBDONE__"

#: The progress template: every field we need for the live status message.
PROGRESS_TEMPLATE = (
    f"download:{PROGRESS_PREFIX} "
    "%(progress.status)s|%(progress.downloaded_bytes)s|"
    "%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|"
    "%(progress.speed)s|%(progress.eta)s|%(info.title)s"
)


@dataclass
class Progress:
    """One yt-dlp progress sample, parsed from a ``__TB__`` line."""

    status: str = ""
    downloaded: int = 0
    total: int = 0
    speed: float = 0.0
    eta: int | None = None
    title: str = ""

    @property
    def fraction(self) -> float:
        if self.total <= 0:
            return 0.0
        return max(0.0, min(1.0, self.downloaded / self.total))


def parse_progress(line: str) -> Progress | None:
    """Decode ``__TB__ downloading|1024|3706724|NA|512000|6`` → :class:`Progress`.

    yt-dlp prints ``NA`` for a value it does not know yet (speed/eta before
    the first sample, total before the Content-Length is parsed).
    """
    if not line.startswith(PROGRESS_PREFIX):
        return None
    parts = line[len(PROGRESS_PREFIX):].strip().split("|")
    if len(parts) < 6:
        return None

    def number(value: str) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    total = int(number(parts[2])) or int(number(parts[3]))
    eta = number(parts[5])
    return Progress(
        status=parts[0],
        downloaded=int(number(parts[1])),
        total=total,
        speed=number(parts[4]),
        eta=int(eta) if eta > 0 else None,
        title=(parts[6].strip() if len(parts) > 6 else ""),
    )


def download_timeout() -> float:
    """Hard limit for one yt-dlp download (``YTDLP_TIMEOUT`` seconds, 600 default)."""
    value = os.environ.get("YTDLP_TIMEOUT", "").strip()
    try:
        return max(30.0, float(value)) if value else 600.0
    except ValueError:
        return 600.0


def stall_timeout() -> float:
    """Seconds of no output before a download is treated as stuck (``YTDLP_STALL``)."""
    value = os.environ.get("YTDLP_STALL", "").strip()
    try:
        return max(15.0, float(value)) if value else 120.0
    except ValueError:
        return 120.0


def _run_binary(
    args: list[str], timeout: float | None = None, on_progress=None,
    stall_timeout: float | None = None,
) -> tuple[bool, str, str]:
    """Run the standalone binary; returns (ok, stdout, stderr).

    ``on_progress`` is called with a :class:`Progress` sample for each
    ``download:__TB__`` line. Output is read line by line so the caller can
    edit a Telegram status while the download runs (``subprocess.run`` would
    buffer everything until exit — the reason the status looked frozen).
    """
    binary = ytdlp_binary()
    if not binary:
        return False, "", "yt-dlp binary tidak tersedia"
    if timeout is None:
        timeout = download_timeout()
    if stall_timeout is None:
        stall_timeout = globals()["stall_timeout"]()
    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    try:
        process = subprocess.Popen(  # noqa: S603 - argv list, no shell
            [binary, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=child_env(),
        )
    except Exception as exc:
        return False, "", str(exc)
    if process.stdout is None or process.stderr is None:  # pragma: no cover
        return False, "", "yt-dlp tidak bisa dijalankan"
    # yt-dlp writes its phase messages ([youtube] Solving JS challenges,
    # [download] Sleeping 5.00 seconds as required by the site, [ExtractAudio])
    # to stderr. Reading them lets the Telegram status show what is happening
    # during the 3-10 s before the first byte of the file arrives — otherwise
    # the status only had an elapsed counter and looked stuck.
    phase = {"stage": ""}

    def report_stage(line: str) -> None:
        """Turn a yt-dlp phase message into a ``stage:`` progress event."""
        if on_progress is None:
            return
        text = line.strip()
        if "Solving JS challenges" in text:
            new_stage = "challenge"
        elif "Sleeping " in text and "as required by the site" in text:
            new_stage = "preroll"
        elif "Downloading format" in text or "Destination:" in text:
            new_stage = "download"
        elif "ExtractAudio" in text:
            new_stage = "convert"
        else:
            return
        if new_stage == phase["stage"]:
            return
        phase["stage"] = new_stage
        try:
            on_progress(Progress(status=f"stage:{new_stage}"))
        except Exception:
            pass

    def read_stderr() -> None:
        try:
            for line in process.stderr:
                stderr_lines.append(line)
                report_stage(line)
        except Exception:  # pragma: no cover - stream closed
            pass

    stderr_thread = threading.Thread(target=read_stderr, daemon=True)
    stderr_thread.start()
    # stdout is consumed by a reader thread into a queue: a plain
    # ``for line in process.stdout`` blocks in readline() when yt-dlp hangs
    # with no output (on the server: 155 s of silence), and a stall check
    # inside that loop can never run. With a queue the main loop can time out
    # and kill the child.
    lines: "queue.Queue[str | None]" = queue.Queue()

    def read_stdout() -> None:
        try:
            for line in process.stdout:
                lines.put(line)
        except Exception:  # pragma: no cover - stream closed
            pass
        finally:
            lines.put(None)

    stdout_thread = threading.Thread(target=read_stdout, daemon=True)
    stdout_thread.start()
    deadline = time.monotonic() + timeout
    last_activity = time.monotonic()
    stalled = False
    try:
        while True:
            try:
                item = lines.get(timeout=0.5)
            except queue.Empty:
                if time.monotonic() > deadline:
                    process.kill()
                    return False, "".join(stdout_lines), "yt-dlp time-out"
                if stall_timeout and time.monotonic() - last_activity > stall_timeout:
                    stalled = True
                    process.kill()
                    break
                continue
            if item is None:
                break
            last_activity = time.monotonic()
            stdout_lines.append(item)
            if on_progress is not None and item.startswith(PROGRESS_PREFIX):
                sample = parse_progress(item)
                if sample is not None:
                    on_progress(sample)
            else:
                # Phase messages land on stdout with --newline as well.
                report_stage(item)
            if time.monotonic() > deadline:
                process.kill()
                return False, "".join(stdout_lines), "yt-dlp time-out"
    finally:
        try:
            process.wait(timeout=10)
        except Exception:  # pragma: no cover
            process.kill()
        stderr_thread.join(timeout=5)
    if stalled:
        return (
            False,
            "".join(stdout_lines),
            f"yt-dlp tidak ada kemajuan selama {stall_timeout:.0f} dtk (stalled)",
        )
    return process.returncode == 0, "".join(stdout_lines), "".join(stderr_lines)


def _binary_info(args: list[str], on_progress=None) -> tuple[dict | None, str]:
    """Run the binary with ``--print-json`` and parse the last JSON line.

    The returned error keeps the **whole** stderr (tail) instead of only the
    last line: with a failing JS runtime yt-dlp prints the real reason first
    ("n challenge solving failed", "Only images are available") and the
    generic "Requested format is not available" last. Keeping only the last
    line hid the diagnosis.
    """
    import json

    ok, stdout, stderr = _run_binary(args, on_progress=on_progress)
    lines = [line for line in stdout.splitlines() if line.strip().startswith("{")]
    if not lines:
        detail = stderr.strip()
        if detail:
            # prefer the first ERROR/WARNING-looking line, keep the rest as context
            return None, detail[-1500:]
        return None, "tidak ada keluaran yt-dlp"
    try:
        info = json.loads(lines[-1])
    except Exception as exc:
        return None, f"gagal parse JSON yt-dlp: {exc}"
    if not ok and not info.get("id"):
        return None, stderr.strip()[-1500:] or "yt-dlp gagal"
    return info, ""


def _binary_attempts(build_args, url: str, on_progress=None) -> tuple[dict | None, str]:
    """Try the preferred runtime, then the remaining ones on challenge errors.

    ``build_args(runtime)`` returns the full argv for a runtime choice. A
    runtime that yt-dlp accepts but that cannot solve the challenge (a node
    wrapper rejecting ``--permission``, for instance) fails with the generic
    "Requested format is not available"; retrying with the other supported
    runtimes (e.g. a stored deno) recovers without user action.
    """
    choices = _runtime_choices()
    if not choices:
        info, error = _binary_info(build_args(None), on_progress=on_progress)
        return info, error
    last_error = ""
    for index, runtime in enumerate(choices):
        info, error = _binary_info(build_args(runtime), on_progress=on_progress)
        if info is not None:
            if index and _looks_like_runtime_failure(last_error):
                logger.info("yt-dlp binary recovered with runtime %s", list(runtime))
            return info, ""
        last_error = error
        if not _looks_like_runtime_failure(error):
            return None, error
        logger.info(
            "yt-dlp binary challenge failed with runtime %s, trying next (%s)",
            list(runtime), error.splitlines()[0][:120] if error else "",
        )
    return None, last_error


def probe_binary(url: str, *, cookies: str | None = None) -> VideoInfo:
    """Metadata probe through the standalone binary."""
    info, error = _binary_attempts(
        lambda runtime: [
            "--skip-download",
            "--print-json",
            *_binary_common_args(cookies, runtime),
            url,
        ],
        url,
    )
    if info is None:
        return VideoInfo(error=hint_error(error))
    return VideoInfo(**_metadata(info))


#: yt-dlp's per-format fragment suffix (``.f398.mp4``) — what is left when
#: ffmpeg cannot merge.
_FRAGMENT_RE = None


def _fragment_files(out_dir: Path) -> list[Path]:
    """``.fNNN.<ext>`` fragments left when the merge could not run."""
    global _FRAGMENT_RE
    if _FRAGMENT_RE is None:
        import re as _re

        _FRAGMENT_RE = _re.compile(r"\.f\d+\.[A-Za-z0-9]+$")
    try:
        return sorted(p for p in Path(out_dir).iterdir() if _FRAGMENT_RE.search(p.name))
    except OSError:
        return []


def _missing_file_error(path: Path | None, out_dir: Path, info: dict) -> str:
    """Detailed message when yt-dlp reported success but no file exists.

    Also records a traceback in ``LAST_FAILURE_TRACEBACK`` so the chat shows
    *where* the check failed — this error used to be a bare string. When only
    ``.fNNN`` fragments exist the real cause is a missing ffmpeg (merge did
    not run), and the message says so.
    """
    fragments = _fragment_files(out_dir)
    try:
        files = sorted(
            f"{item.name} ({_file_size(item)} B)" for item in Path(out_dir).iterdir()
        )[:10]
    except OSError:
        files = []
    if fragments and not ffmpeg_location():
        globals()["LAST_FAILURE_TRACEBACK"] = (
            "ffmpeg tidak ada — yt-dlp tidak bisa merge bv*+ba, hanya meninggalkan fragmen\n"
            f"  out_dir : {out_dir}\n"
            f"  fragmen : {[f.name for f in fragments]}\n"
            "  perbaiki: pasang ffmpeg atau jalankan /cyt lagi (bot akan mengunduh ffmpeg statis)"
        )
        logger.warning("download left fragments and ffmpeg is missing: %s", [f.name for f in fragments])
        return (
            "ffmpeg tidak terpasang — video+audio tidak bisa di-merge "
            f"(tinggal {len(fragments)} fragmen .fNNN di {out_dir}).\n"
            "Jalankan `/cyt` lagi: bot akan mengunduh ffmpeg statis otomatis."
        )
    requested = info.get("_filename") or info.get("filename") or "(kosong)"
    detail = (
        "file hasil download tidak ditemukan\n"
        f"  dilaporkan: {requested}\n"
        f"  ada       : {path}\n"
        f"  out_dir   : {out_dir}\n"
        f"  isi dir   : {files or '(kosong)'}\n"
        f"  ext       : {info.get('ext')} · format: {info.get('format_id')} · id: {info.get('id')}"
    )
    globals()["LAST_FAILURE_TRACEBACK"] = (
        "download reported success but the file is missing\n"
        f"{detail}\n"
        f"  caller    : {__file__}: download_binary/_download path check"
    )
    logger.warning("download path missing: %s", detail)
    return detail


def download_binary(
    url: str,
    *,
    out_dir: Path,
    max_height: int = DEFAULT_MAX_HEIGHT,
    max_filesize: int = MAX_UPLOAD_BYTES,
    cookies: str | None = None,
    audio_only: bool = False,
    audio_format: str = "mp3",
    on_progress=None,
) -> Download:
    """Download via the standalone binary; returns a :class:`Download`.

    ``on_progress`` receives :class:`Progress` samples while the file streams.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    codec = AUDIO_FORMATS.get(audio_format, audio_format)

    def build_args(runtime: dict | None) -> list[str]:
        args = [
            "--no-simulate",
            "--print-json",
            "--newline",
            "--progress",
            "--progress-template",
            PROGRESS_TEMPLATE,
            "-o",
            str(out_dir / "%(title).120s [%(id)s].%(ext)s"),
            "--restrict-filenames",
            *_binary_common_args(cookies, runtime),
        ]
        if max_filesize:
            args += ["--max-filesize", str(max_filesize)]
        if audio_only:
            args += ["-f", "bestaudio/best", "-x", "--audio-format", codec, "--audio-quality", "192"]
        else:
            args += ["-f", _format_for(max_height), "--merge-output-format", "mp4"]
        args.append(url)
        return args

    info, error = _binary_attempts(build_args, url, on_progress=on_progress)
    if info is None:
        return Download(path=None, error=hint_error(error))
    downloaded = info.get("_filename") or info.get("filename") or ""
    path = Path(downloaded) if downloaded else None
    if path is not None and not path.exists() and audio_only:
        extension = "ogg" if codec == "vorbis" else ("m4a" if codec == "aac" else codec)
        alternate = path.with_suffix("." + extension)
        if alternate.exists():
            path = alternate
    if path is None or not path.exists():
        return Download(
            path=None,
            title=str(info.get("title") or ""),
            error=_missing_file_error(path, out_dir, info),
        )
    size = path.stat().st_size
    if max_filesize and size > max_filesize:
        path.unlink(missing_ok=True)
        return Download(path=None, title=str(info.get("title") or ""), error=f"ukuran file melebihi batas ({size} byte)")
    meta = _metadata(info)
    return Download(
        path=path,
        title=meta["title"],
        duration=meta["duration"],
        resolution=str(info.get("resolution") or ""),
        video_id=meta["video_id"],
        channel=meta["channel"],
        upload_date=meta["upload_date"],
        view_count=meta["view_count"],
        filesize=size,
        audio_only=audio_only,
        audio_format=audio_format if audio_only else "",
        webpage_url=meta["webpage_url"] or url,
    )


def python_ytdlp_usable() -> bool:
    """True when the imported yt-dlp module can actually list YouTube formats."""
    return available() and ytdlp_supports_js_runtime() and not ytdlp_broken()


def use_binary() -> bool:
    """True when the helpers should shell out to the standalone binary.

    The Python module wins when it is usable (fast, no subprocess). When it is
    missing, too old (Python 3.10 caps it at 2026.10.21) or a broken build and
    a standalone binary is present, the binary takes over.
    """
    if not python_ytdlp_usable() and ytdlp_binary():
        return True
    return False


def _base_options(out_dir: Path | None = None) -> dict:
    options: dict = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        # /playlist?list=... URLs (e.g. RD mixes) would otherwise download every
        # entry; /cyt only ever wants the first video.
        "playlist_items": "1",
        "socket_timeout": 30,
        "retries": 3,
        "cachedir": False,
    }
    location = ffmpeg_location()
    if location:
        options["ffmpeg_location"] = str(location)
    runtime = js_runtime()
    if runtime:
        options["js_runtimes"] = runtime
        # The ejs challenge solver is fetched from GitHub when absent locally;
        # without it YouTube only offers storyboard images ("Requested format
        # is not available" / "Only images are available").
        options["remote_components"] = ["ejs:github"]
    if out_dir is not None:
        options["outtmpl"] = str(Path(out_dir) / "%(title).120s [%(id)s].%(ext)s")
        options["restrictfilenames"] = True
        options["windowsfilenames"] = True
    return options


def _metadata(info: dict) -> dict:
    """Pull the card fields out of a yt-dlp info dict."""
    upload_date = str(info.get("upload_date") or "")
    if upload_date.isdigit() and len(upload_date) == 8:
        upload_date = f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:8]}"
    view_count = info.get("view_count")
    return {
        "video_id": str(info.get("id") or ""),
        "title": str(info.get("title") or ""),
        "duration": info.get("duration"),
        "channel": str(info.get("uploader") or info.get("channel") or ""),
        "upload_date": upload_date,
        "view_count": int(view_count) if isinstance(view_count, (int, float)) else None,
        "description": str(info.get("description") or ""),
        "thumbnail_url": str(info.get("thumbnail") or ""),
        "webpage_url": str(info.get("webpage_url") or info.get("original_url") or ""),
    }


def probe_sync(url: str, *, cookies: str | None = None) -> VideoInfo:
    """Fetch metadata without downloading; never raises."""
    if use_binary():
        try:
            return probe_binary(url, cookies=cookies)
        except Exception as exc:  # pragma: no cover - binary failure
            return VideoInfo(error=hint_error(str(exc)))
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.utils import DownloadError
    except Exception as exc:  # pragma: no cover - optional dependency
        return VideoInfo(error=f"yt-dlp tidak terpasang: {exc}")
    options = _base_options()
    options["skip_download"] = True
    if cookies:
        options["cookiefile"] = cookies
    try:
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                return VideoInfo(error="tidak ada hasil dari yt-dlp")
            if info.get("entries"):
                info = next((entry for entry in info["entries"] if entry), None)
                if not info:
                    return VideoInfo(error="playlist tanpa entri")
            return VideoInfo(**_metadata(info))
    except DownloadError as exc:
        return VideoInfo(error=str(exc))
    except Exception as exc:  # pragma: no cover - network/format failures
        return VideoInfo(error=str(exc))


def download_sync(
    url: str,
    *,
    out_dir: Path,
    max_height: int = DEFAULT_MAX_HEIGHT,
    max_filesize: int = MAX_UPLOAD_BYTES,
    cookies: str | None = None,
    audio_only: bool = False,
    audio_format: str = "mp3",
    on_progress=None,
) -> Download:
    """Download ``url`` with yt-dlp; returns a :class:`Download` (never raises).

    ``on_progress`` gets a :class:`Progress` sample per progress hook call.
    """
    globals()["LAST_FAILURE_TRACEBACK"] = ""
    if use_binary():
        try:
            return download_binary(
                url,
                out_dir=out_dir,
                max_height=max_height,
                max_filesize=max_filesize,
                cookies=cookies,
                audio_only=audio_only,
                audio_format=audio_format,
                on_progress=on_progress,
            )
        except Exception as exc:  # pragma: no cover - binary failure
            globals()["LAST_FAILURE_TRACEBACK"] = traceback.format_exc()
            return Download(path=None, error=hint_error(str(exc)))
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.utils import DownloadError
    except Exception as exc:  # pragma: no cover - optional dependency
        return Download(path=None, error=f"yt-dlp tidak terpasang: {exc}")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    options = _base_options(out_dir)
    options["max_filesize"] = max_filesize
    options["concurrent_fragment_downloads"] = worker_count()
    options["retries"] = 3
    options["fragment_retries"] = 5
    codec = AUDIO_FORMATS.get(audio_format, audio_format)
    if audio_only:
        options["format"] = "bestaudio/best"
        options["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": codec,
                "preferredquality": "192",
            }
        ]
    else:
        options["format"] = _format_for(max_height)
        options["merge_output_format"] = "mp4"
    if cookies:
        options["cookiefile"] = cookies
    if on_progress is not None:
        def _hook(status: dict) -> None:
            total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
            sample = Progress(
                status=str(status.get("status") or ""),
                downloaded=int(status.get("downloaded_bytes") or 0),
                total=int(total),
                speed=float(status.get("speed") or 0.0),
                eta=int(status["eta"]) if status.get("eta") else None,
                title=str((status.get("info_dict") or {}).get("title") or ""),
            )
            try:
                on_progress(sample)
            except Exception:  # pragma: no cover - hook must never abort yt-dlp
                logger.debug("progress hook failed", exc_info=True)

        options["progress_hooks"] = [_hook]
    try:
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
            if info is None:
                return Download(path=None, error="tidak ada hasil dari yt-dlp")
            if info.get("entries"):
                info = next((entry for entry in info["entries"] if entry), None)
                if info is None:
                    return Download(path=None, error="playlist tanpa entri")
            target = info.get("requested_downloads") or []
            downloaded = None
            if target:
                downloaded = target[0].get("filepath")
            if not downloaded:
                downloaded = ydl.prepare_filename(info)
            path = Path(downloaded)
            if not path.exists() and audio_only:
                # Audio post-processing rewrites the extension (e.g. .webm -> .mp3)
                extension = "ogg" if codec == "vorbis" else ("m4a" if codec == "aac" else codec)
                alternate = path.with_suffix("." + extension)
                if alternate.exists():
                    path = alternate
            if not path.exists():
                return Download(
                    path=None,
                    title=str(info.get("title") or ""),
                    error=_missing_file_error(path, out_dir, info),
                )
            size = path.stat().st_size
            if max_filesize and size > max_filesize:
                path.unlink(missing_ok=True)
                return Download(
                    path=None,
                    title=str(info.get("title") or ""),
                    error=f"ukuran file melebihi batas ({size} byte)",
                )
            meta = _metadata(info)
            return Download(
                path=path,
                title=meta["title"],
                duration=meta["duration"],
                resolution=str(info.get("resolution") or ""),
                video_id=meta["video_id"],
                channel=meta["channel"],
                upload_date=meta["upload_date"],
                view_count=meta["view_count"],
                filesize=size,
                audio_only=audio_only,
                audio_format=audio_format if audio_only else "",
                webpage_url=meta["webpage_url"] or url,
            )
    except DownloadError as exc:
        globals()["LAST_FAILURE_TRACEBACK"] = traceback.format_exc()
        return Download(path=None, error=hint_error(str(exc)))
    except Exception as exc:  # pragma: no cover - network/format failures
        globals()["LAST_FAILURE_TRACEBACK"] = traceback.format_exc()
        return Download(path=None, error=hint_error(str(exc)))


#: Fragments in yt-dlp errors -> a short actionable hint for the chat.
ERROR_HINTS: tuple[tuple[str, str], ...] = (
    (
        "error solving",  # first line when the JS runtime itself failed
        "JS runtime gagal menjalankan challenge solver (lihat pesan di atas). "
        "Kalau deno rusak/terpotong: hapus `storage/deno` lalu ulangi `/cyt` "
        "(bot akan mengunduhnya lagi).",
    ),
    (
        "error running deno process",
        "deno gagal dijalankan (biner rusak/versi salah). Hapus `storage/deno` "
        "lalu ulangi `/cyt`.",
    ),
    (
        "requested format is not available",
        "format tidak tersedia: JS challenge yt-dlp perlu JS runtime + cookies. "
        "Coba `/cyt --cookies <url>` (kunci) lalu ulangi.",
    ),
    (
        "sign in to confirm",
        "YouTube minta login: simpan cookies dulu dengan `/cyt --cookies <url>`.",
    ),
    (
        "only images are available",
        "tidak ada JS runtime (node/deno) untuk challenge YouTube; "
        "pasang node atau set `YTDLP_JS_RUNTIME=node:/path`.",
    ),
    (
        "video unavailable",
        "video tidak tersedia (dihapus/privat/region).",
    ),
)


#: Control characters and the huge Python repr yt-dlp prints for challenge
#: requests make the error unreadable in a Telegram message.
_CONTROL_CHARS = {code: None for code in list(range(0, 32)) + [127]}


def clean_error(message: str, limit: int = 600) -> str:
    """Make a yt-dlp error readable in chat.

    yt-dlp's "Error solving challenge requests" warning dumps a Python repr
    that includes ``SigChallengeInput(challenges=['\x00\x01\x02…'])`` — raw
    control characters and thousands of bytes of noise. This strips control
    characters, drops the ``requests = [...]`` continuation, and caps length.
    """
    lines: list[str] = []
    for line in message.splitlines():
        stripped = line.translate(_CONTROL_CHARS).strip()
        if not stripped:
            continue
        if stripped.startswith("requests = [") or stripped.startswith("Please report this issue"):
            continue
        if stripped.startswith("input=SigChallengeInput") or stripped.startswith("input=NChallengeInput"):
            continue
        lines.append(stripped)
    text = "\n".join(lines) if lines else message.translate(_CONTROL_CHARS).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def hint_error(message: str) -> str:
    """Append an actionable hint to a yt-dlp failure message when recognized."""
    message = clean_error(message)
    lowered = message.lower()
    if "maximum file size" in lowered or "larger than" in lowered:
        return "ukuran file melebihi batas"
    for fragment, hint in ERROR_HINTS:
        if fragment in lowered:
            text = f"{message}\n\n💡 {hint}"
            if "requested format" in fragment and not ytdlp_supports_js_runtime():
                text += (
                    "\nyt-dlp versimu terlalu tua (butuh >= 2026.02.21 untuk "
                    "`js_runtimes`) — jalankan `/bash pip install -U yt-dlp`."
                )
            if "requested format" in fragment and ytdlp_broken():
                text += (
                    "\nyt-dlp 2026.10.21/2026.10.26 rusak untuk YouTube "
                    "(klien `web` dihapus sementara, #18131) — "
                    "jalankan `/bash pip install -U yt-dlp` (>= 2026.11.23)."
                )
            return f"{text}\n🔧 {runtime_diagnostic()}"
    return message


#: How many parallel download fragments yt-dlp is allowed to fetch. DASH /
#: merged formats are split into fragments; a few connections saturate a small
#: VPS link without overloading it. ``YTDLP_WORKERS`` overrides the auto value.
#: Auto: one worker per CPU up to 8, capped at 4 when RAM is below 2 GB.
MAX_WORKERS = 8


def worker_count() -> int:
    """Parallel yt-dlp download workers tuned to this machine.

    ``YTDLP_WORKERS`` (1-16) wins. Otherwise: ``min(cpu_count, 8)``, halved
    when available RAM is under 2 GiB so a small VPS does not thrash.
    """
    override = os.environ.get("YTDLP_WORKERS", "").strip()
    if override.isdigit():
        return max(1, min(16, int(override)))
    try:
        cpu = os.cpu_count() or 2
    except Exception:  # pragma: no cover - defensive
        cpu = 2
    workers = max(2, min(MAX_WORKERS, cpu))
    try:
        mem_kb = 0
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    mem_kb = int(line.split()[1])
                    break
        if mem_kb and mem_kb < 2 * 1024 * 1024:
            workers = min(workers, 4)
    except Exception:  # pragma: no cover - non-Linux
        pass
    return max(1, workers)


#: Telegram Bot API thumbnail limit: JPEG/PNG at most 320 px on the longest
#: side (and <= 200 KB). Larger thumbnails are dropped for videos.
_THUMB_MAX = 320


#: Direct thumbnail URLs for a video id (no extraction needed). Tried in
#: order: the 480x360 hqdefault exists for every public video; maxresdefault
#: is nicer but absent for uploads without a HD master.
def thumbnail_candidates(video_id: str) -> list[str]:
    """Known static thumbnail URLs for ``video_id``, best first."""
    if not video_id:
        return []
    return [
        f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg",
        f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg",
    ]


def thumbnail_sync(url: str, out_dir: Path, *, video_id: str = "", cookies: str | None = None) -> Path | None:
    """Download a JPEG thumbnail for the media preview (``None`` when unavailable).

    Fetches yt-dlp's selected thumbnail URL (YouTube serves webp by default)
    and converts it to JPEG with ffmpeg, because Telegram only accepts
    JPEG/PNG thumbnails up to 200 KB.

    When ``video_id`` is known, the static ``i.ytimg.com`` JPEGs are tried
    first: they need no yt-dlp extraction (3.5 s saved every time and no
    cookies/JS runtime involved), which is what broke the audio thumbnail
    when the extraction call failed.
    """
    import urllib.request

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if video_id:
        for candidate in thumbnail_candidates(video_id):
            try:
                request = urllib.request.Request(
                    candidate, headers={"User-Agent": "Mozilla/5.0 (compatible; timerbot)"}
                )
                with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
                    data = response.read()
            except Exception:
                continue
            if not data:
                continue
            result = _store_thumbnail(data, out, video_id)
            if result is not None:
                return result
    thumb_url = ""
    if use_binary():
        info, _err = _binary_info(
            ["--skip-download", "--print-json", *_binary_common_args(cookies), url]
        )
        info = info or {}
        thumb_url = str(info.get("thumbnail") or "")
        if not thumb_url:
            thumbnails = info.get("thumbnails") or []
            if thumbnails:
                thumb_url = str((thumbnails[-1] or {}).get("url") or "")
        if not thumb_url:
            return None
    else:
        try:
            from yt_dlp import YoutubeDL

            options = _base_options()
            if cookies:
                options["cookiefile"] = cookies
            with YoutubeDL(options) as ydl:
                info = ydl.extract_info(url, download=False) or {}
            thumb_url = str(info.get("thumbnail") or "")
            if not thumb_url:
                thumbnails = info.get("thumbnails") or []
                if thumbnails:
                    thumb_url = str((thumbnails[-1] or {}).get("url") or "")
        except Exception as exc:  # pragma: no cover - network failures
            logger.info("thumbnail metadata failed: %s", exc)
            return None
    if not thumb_url:
        return None
    try:
        request = urllib.request.Request(
            thumb_url, headers={"User-Agent": "Mozilla/5.0 (compatible; timerbot)"}
        )
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
            data = response.read()
    except Exception as exc:  # pragma: no cover - network failures
        logger.info("thumbnail download failed: %s", exc)
        return None
    if not data:
        return None
    return _store_thumbnail(data, out, video_id)


def _store_thumbnail(data: bytes, out: Path, video_id: str = "") -> Path | None:
    """Write ``data`` as a <=320 px JPEG (Telegram's thumbnail limit).

    YouTube serves a 1280x720 JPEG/WebP; Telegram silently drops a video
    thumbnail above 320 px on the longest side, so every thumbnail goes
    through ffmpeg's scale filter (even a source JPEG).
    """
    stem = f"thumb_{video_id}" if video_id else "thumb"
    source = out / (stem + ".webp")
    source.write_bytes(data)
    location = ffmpeg_location()
    if not location:
        return None
    jpg = out / (stem + ".jpg")
    try:
        subprocess.run(
            [
                location, "-y", "-loglevel", "error", "-i", str(source),
                "-frames:v", "1",
                "-vf", f"scale={_THUMB_MAX}:{_THUMB_MAX}:force_original_aspect_ratio=decrease",
                str(jpg),
            ],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except Exception:  # pragma: no cover - ffmpeg failures
        return None
    if jpg.exists() and 0 < jpg.stat().st_size <= 200 * 1024:
        return jpg
    return None


# --------------------------------------------------------------------------
# Caption + keyboard (the "card" shown under the media, like the reference)
# --------------------------------------------------------------------------


def _escape(text: str) -> str:
    """Escape Markdown-v1 specials for a ``parse_mode="Markdown"`` caption."""
    try:
        from telegram.helpers import escape_markdown

        return escape_markdown(str(text), version=1)
    except Exception:  # pragma: no cover - telegram import missing
        return str(text)


def format_duration(seconds: object) -> str:
    """``0:23`` / ``1:02:03``; ``N/A`` when unknown."""
    try:
        total = int(seconds or 0)
    except (TypeError, ValueError):
        return "N/A"
    if total <= 0:
        return "N/A"
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_upload_date(value: str) -> str:
    """``2025-01-24`` -> ``Jan 24, 2025`` (``N/A`` when unknown)."""
    months = (
        "Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    )
    parts = str(value or "").split("-")
    if len(parts) == 3 and len(parts[0]) == 4 and parts[1].isdigit() and parts[2].isdigit():
        try:
            month = int(parts[1])
            if 1 <= month <= 12:
                return f"{months[month - 1]} {int(parts[2])}, {parts[0]}"
        except ValueError:
            pass
    return str(value or "N/A")


def format_views(count: object) -> str:
    """``37700000`` -> ``37.7M``, ``1851993928`` -> ``1.9B`` (``N/A`` when unknown)."""
    if not isinstance(count, (int, float)):
        return "N/A"
    value = int(count)
    if value >= 1_000_000_000:
        return f"{value / 1_000_000_000:.1f}B"
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}M"
    if value >= 1_000:
        return f"{value / 1_000:.1f}K"
    return str(value)


def format_speed(bytes_per_second: object) -> str:
    """``512000`` -> ``500 KB/s``; ``N/A`` when unknown."""
    try:
        value = float(bytes_per_second or 0)
    except (TypeError, ValueError):
        return "N/A"
    if value <= 0:
        return "N/A"
    if value >= 1024 * 1024:
        return f"{value / 1024 / 1024:.1f} MB/s"
    if value >= 1024:
        return f"{value / 1024:.0f} KB/s"
    return f"{value:.0f} B/s"


def format_eta(seconds: object) -> str:
    """Compact remaining time: ``7`` -> ``7 dtk``, ``65`` -> ``1m05s``, ``3600`` -> ``1j00m``."""
    try:
        total = int(seconds or 0)
    except (TypeError, ValueError):
        return "N/A"
    if total <= 0:
        return "N/A"
    if total < 60:
        return f"{total} dtk"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m{secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}j{minutes:02d}m"


#: Human text for the yt-dlp phases reported as ``Progress(status="stage:...")``.
STAGE_TEXT = {
    "challenge": "Menyelesaikan challenge YouTube...",
    "preroll": "Menunggu jeda YouTube 5 dtk...",
    "download": "Menyiapkan unduhan...",
    "convert": "Mengonversi dengan ffmpeg...",
}


def render_download_status(
    label: str,
    progress: "Progress | None",
    *,
    title: str = "",
    elapsed: float | None = None,
) -> str:
    """Status text for the live-edited message: percent, speed, ETA, size."""
    header = f"⏳ Mengunduh {label}..."
    if title:
        header = f"⏳ Mengunduh {label}\n🎬 {title[:90]}"
    if progress is not None and progress.status.startswith("stage:"):
        stage = progress.status.split(":", 1)[1]
        lines = [header, f"🔧 {STAGE_TEXT.get(stage, stage)}"]
        if elapsed is not None:
            lines.append(f"⏱ {elapsed:.0f} dtk")
        return "\n".join(lines)
    if progress is None or (progress.total <= 0 and progress.downloaded <= 0):
        if elapsed is not None:
            return f"{header}\n⏱ {elapsed:.0f} dtk berjalan..."
        return header
    percent = progress.fraction * 100
    bar_filled = int(progress.fraction * 10)
    bar = "█" * bar_filled + "░" * (10 - bar_filled)
    lines = [header, f"{bar} {percent:.1f}%"]
    if progress.total > 0:
        lines.append(
            f"📦 {format_size(progress.downloaded)} / {format_size(progress.total)}"
        )
    else:
        lines.append(f"📦 {format_size(progress.downloaded)}")
    speed = format_speed(progress.speed)
    eta = format_eta(progress.eta)
    if speed != "N/A":
        lines.append(f"⚡ {speed}")
    if eta != "N/A":
        lines.append(f"⏳ ETA {eta}")
    if elapsed is not None:
        lines.append(f"⏱ {elapsed:.0f} dtk")
    return "\n".join(lines)


def render_upload_status(
    label: str, sent: int, total: int, *, elapsed: float | None = None,
    title: str = "",
) -> str:
    """Status text while Telegram uploads the finished file."""
    header = f"📤 Mengunggah {label}"
    if title:
        header += f"\n🎬 {title[:90]}"
    if total <= 0:
        lines = [header, f"📦 {format_size(sent) if sent > 0 else '0 B'}"]
    else:
        fraction = max(0.0, min(1.0, sent / total))
        filled = int(fraction * 10)
        bar = "█" * filled + "░" * (10 - filled)
        lines = [
            header,
            f"{bar} {fraction * 100:.1f}%",
            f"📦 {format_size(sent) if sent > 0 else '0 B'} / {format_size(total)}",
        ]
    if elapsed:
        lines.append(f"⏱ {elapsed:.0f} dtk")
    return "\n".join(lines)


def format_size(size: object) -> str:
    """``365568`` -> ``357 KB``."""
    if not isinstance(size, (int, float)) or size <= 0:
        return "N/A"
    if size >= 1024 * 1024:
        return f"{size / 1024 / 1024:.1f} MB"
    return f"{size / 1024:.0f} KB"


def build_caption_html(
    *,
    title: str,
    channel: str = "",
    upload_date: str = "",
    duration: object = None,
    view_count: object = None,
    filesize: object = None,
    audio_only: bool = False,
    audio_format: str = "",
    height: int | None = None,
    url: str | None = None,
) -> str:
    """Rich-message HTML caption: hyperlinked title + metadata lines."""
    from html import escape

    def esc(value: object) -> str:
        return escape(str(value or ""), quote=False)

    title_text = esc((title or "N/A")[:200])
    if url:
        head = f'<a href="{escape(url, quote=True)}"><b>🎬 {title_text}</b></a>'
    else:
        head = f"<b>🎬 {title_text}</b>"
    lines = [
        head,
        f"📺 Channel: {esc(channel or 'N/A')[:120]}",
        f"📅 Uploaded: {esc(format_upload_date(upload_date))}",
        f"⏱ Duration: {esc(format_duration(duration))}",
        f"👁 Views: {esc(format_views(view_count))}",
    ]
    if audio_only:
        lines.append(f"🎵 Format: Audio only ({esc((audio_format or 'audio').upper())})")
    elif height:
        lines.append(f"📺 Format: Video {height}p")
    if filesize:
        lines.append(f"📦 Size: {esc(format_size(filesize))}")
    return "<br>".join(lines)


def build_caption(
    *,
    title: str,
    channel: str = "",
    upload_date: str = "",
    duration: object = None,
    view_count: object = None,
    filesize: object = None,
    audio_only: bool = False,
    audio_format: str = "",
    height: int | None = None,
) -> str:
    """Metadata caption in the reference layout.

    Telegram rejects the whole caption when an entity is left open, so the
    title is shortened *before* assembling: the 1024-character cut must never
    land inside the bold title or any escaped text.
    """
    title_text = _escape(title or "N/A")
    # Reserve room for the fixed lines; keep the title short enough to fit.
    title_text = title_text[:200] + ("…" if len(title_text) > 200 else "")
    lines = [f"🎬 **{title_text}**", ""]
    lines.append(f"📺 Channel: {_escape(channel or 'N/A')[:120]}")
    lines.append(f"📅 Uploaded: {format_upload_date(upload_date)}")
    lines.append(f"⏱ Duration: {format_duration(duration)}")
    lines.append(f"👁 Views: {format_views(view_count)}")
    if audio_only:
        label = (audio_format or "audio").upper()
        lines.append(f"🎵 Format: Audio only ({label})")
    elif height:
        lines.append(f"📺 Format: Video {height}p")
    if filesize:
        lines.append(f"📦 Size: {format_size(filesize)}")
    caption = "\n".join(lines)
    if len(caption) > 1024:
        # Drop trailing metadata lines instead of cutting an entity in half.
        kept = lines[:1]
        for line in lines[1:]:
            candidate = "\n".join(kept + [line])
            if len(candidate) > 1024:
                break
            kept.append(line)
        caption = "\n".join(kept)
    return caption


def build_keyboard(
    video_id: str,
    url: str,
    user_id: int | None = None,
    *,
    exclude: str | None = None,
) -> dict:
    """Inline keyboard: audio formats, video resolutions, YouTube link.

    ``exclude`` is the ``kind|value`` of the button already used (``audio|mp3``):
    that button is left out so the same format cannot be requested twice from
    the keyboard attached to the finished media.
    """
    uid = str(user_id or "")
    suffix = f"|{uid}" if uid else ""

    def row(items: list[tuple[str, str, str]]) -> list[dict]:
        return [
            {"text": label, "callback_data": f"yt|{kind}|{video_id}|{value}{suffix}"}
            for label, kind, value in items
            if exclude is None or f"{kind}|{value}" != exclude
        ]

    audio = [
        ("🎵 MP3", "audio", "mp3"),
        ("🎵 AAC", "audio", "aac"),
        ("🎵 FLAC", "audio", "flac"),
        ("🎵 WAV", "audio", "wav"),
        ("🎵 OPUS", "audio", "opus"),
        ("🎵 OGG", "audio", "ogg"),
    ]
    rows = [
        row(audio[0:2]),
        row(audio[2:5]),
        row(audio[5:6]),
        row([("📺 144p", "video", "144"), ("📺 360p", "video", "360"),
             ("📺 480p", "video", "480")]),
        row([("📺 720p", "video", "720"), ("📺 1080p", "video", "1080")]),
        [{"text": "▶️ Watch on YouTube", "url": url}],
    ]
    return {"inline_keyboard": [r for r in rows if r]}


def parse_callback(data: str) -> tuple[str, str, str, str] | None:
    """Decode ``yt|kind|video_id|value[|uid]`` -> ``(kind, video_id, value, uid)``."""
    parts = (data or "").split("|")
    if len(parts) < 4 or parts[0] != "yt":
        return None
    kind, video_id, value = parts[1], parts[2], parts[3]
    uid = parts[4] if len(parts) > 4 else ""
    if kind not in {"audio", "video"} or not video_id:
        return None
    return kind, video_id, value, uid


def watch_url(video_id: str) -> str:
    """Canonical watch URL for a video id."""
    return f"https://www.youtube.com/watch?v={video_id}"
