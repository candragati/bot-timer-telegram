"""YouTube cookies for ``/cyt``: net-export parsing + persistent storage.

Three cookie sources are accepted by ``/cyt --cookies``:

* a ``.txt`` file (Netscape cookie format, e.g. exported by a browser extension)
* a ``.json`` file (cookie-editor / "EditThisCookie" export: ``[{name, value, domain}]``)
* a Chrome ``chrome-net-export-log.json`` (``chrome://net-export`` capture)

The last one is special: Chrome masks most ``Cookie:`` headers as ``***`` but a
few raw request-header strings survive unredacted; the parser finds the longest
cookie line containing ``SID=``/``LOGIN_INFO=`` (the YouTube session) and writes
it as Netscape format.

The resulting path is stored in SQLite (``setting`` table, ``youtube_cookies``
key) so the next ``/cyt`` run keeps using it without re-uploading. Uploading a
new cookie file REPLACES the old one: the previous absolute path is removed
from disk and the DB pointer is updated, so no stale cookie files pile up.
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

#: Netscape cookie file header.
NETSCAPE_HEADER = "# Netscape HTTP Cookie File\n"

#: Cookie names that mark a YouTube *logged-in* session.
YOUTUBE_SESSION_MARKERS = ("SID=", "LOGIN_INFO=")

#: File name prefixes used to detect cookie inputs by content.
NETLOG_MARKER = "chrome-net-export"
NETLOG_KEYS = ("constants", "events", "polledData")


@dataclass(frozen=True)
class CookieResult:
    """Outcome of :func:`save_cookies_file`."""

    path: Path | None
    count: int = 0
    error: str | None = None
    replaced: str | None = None

    @property
    def ok(self) -> bool:
        return self.path is not None and self.error is None


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------


def looks_like_netlog(data: bytes) -> bool:
    """True when ``data`` is a Chrome net-export JSON capture.

    The top-level object is huge (``constants`` holds thousands of field
    trials), so the check scans the first 64 KB for the ``"events"`` key and
    verifies ``"constants"`` is present as a top-level key.
    """
    head = data[:65536].decode("utf-8", errors="ignore").lstrip()
    if not head.startswith("{"):
        return False
    if '"constants"' not in head:
        return False
    return '"events"' in head or '"events"' in data[: 512 * 1024].decode("utf-8", errors="ignore")


def parse_netscape(text: str) -> list[tuple[str, str, str, str, str, str, str]]:
    """Parse a Netscape ``cookies.txt`` into 7-field tuples (name, value, ...)."""
    cookies: list[tuple[str, str, str, str, str, str, str]] = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 7:
            continue
        domain, flag, path, secure, expires, name, value = parts
        if not name:
            continue
        cookies.append((domain, flag, path, secure, expires, name, value))
    return cookies


def parse_json_cookies(text: str) -> list[tuple[str, str, str, str, str, str, str]]:
    """Parse a cookie-editor JSON export into Netscape tuples.

    Accepts either a list of ``{name, value, domain, ...}`` objects or an
    object wrapping such a list under ``cookies``.
    """
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if isinstance(data, dict):
        data = data.get("cookies") or data.get("Cookies") or []
    if not isinstance(data, list):
        return []
    cookies: list[tuple[str, str, str, str, str, str, str]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        domain = str(item.get("domain") or ".youtube.com").strip()
        path = str(item.get("path") or "/").strip()
        secure = "TRUE" if item.get("secure", True) else "FALSE"
        expires = item.get("expirationDate", item.get("expires", item.get("expiry", 0)))
        try:
            expires_int = int(float(expires)) if expires else 0
        except (TypeError, ValueError):
            expires_int = 0
        flag = "TRUE" if domain.startswith(".") else "FALSE"
        cookies.append((domain, flag, path, secure, str(expires_int), name, str(item.get("value") or "")))
    return cookies


def parse_netlog_cookies(text: str) -> list[tuple[str, str, str, str, str, str, str]]:
    """Extract the YouTube session cookie header from a Chrome net-export log.

    Chrome redacts most ``Cookie:`` headers to ``***``. Raw header strings that
    escaped redaction contain the full cookie line; the parser picks the
    longest one that carries ``SID=``/``LOGIN_INFO=``.
    """
    best: str | None = None
    best_score = 0
    # Cookie headers appear inside JSON strings; find ``cookie: ...`` runs.
    for match in re.finditer(r"(?i)cookie:\s*([^\"\\]{20,})", text):
        candidate = match.group(1).strip()
        if len(candidate) <= best_score:
            continue
        upper = candidate.upper()
        if not any(marker.upper() in upper for marker in YOUTUBE_SESSION_MARKERS):
            continue
        # The raw line may end with the rest of the JSON text; cut at whitespace+quote.
        best = candidate
        best_score = len(candidate)
    if not best:
        return []
    pairs: dict[str, str] = {}
    for part in best.split(";"):
        if "=" not in part:
            continue
        name, value = part.strip().split("=", 1)
        name = name.strip()
        value = value.strip().strip('"')
        if name and name not in pairs:
            pairs[name] = value
    return [
        (".youtube.com", "TRUE", "/", "TRUE", "0", name, value)
        for name, value in pairs.items()
    ]


def parse_cookies(data: bytes, filename: str = "") -> list[tuple[str, str, str, str, str, str, str]]:
    """Detect the cookie format from a file's bytes and parse it."""
    text = data.decode("utf-8", errors="ignore")
    if filename:
        name = filename.lower()
        if name.endswith(".json") or name.endswith(".har") or looks_like_netlog(data):
            if looks_like_netlog(data):
                cookies = parse_netlog_cookies(text)
                if cookies:
                    return cookies
            cookies = parse_json_cookies(text)
            if cookies:
                return cookies
    cookies = parse_netscape(text)
    if cookies:
        return cookies
    cookies = parse_json_cookies(text)
    if cookies:
        return cookies
    return parse_netlog_cookies(text)


def write_netscape(cookies: list[tuple[str, str, str, str, str, str, str]], path: Path) -> int:
    """Write cookie tuples as a Netscape ``cookies.txt`` (chmod 600)."""
    lines = [NETSCAPE_HEADER.rstrip("\n")]
    for domain, flag, cookie_path, secure, expires, name, value in cookies:
        lines.append("\t".join([domain, flag, cookie_path, secure, expires, name, value]))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:  # pragma: no cover - chmod may fail on exotic fs
        pass
    return len(cookies)


def store_path(base_dir: Path) -> Path:
    """Absolute path where ``/cyt`` keeps the YouTube cookies file."""
    return (base_dir / "storage" / "youtube_cookies.txt").resolve()


def cookies_to_dict(cookies: list[tuple[str, str, str, str, str, str, str]]) -> dict[str, str]:
    """``{name: value}`` for an in-memory cookie list (validation probes)."""
    return {name: value for *_rest, name, value in cookies}


def write_cookies(
    cookies: list[tuple[str, str, str, str, str, str, str]], *, base_dir: Path
) -> CookieResult:
    """Write already-parsed cookies to the bot's canonical store path.

    Kept separate from parsing/validation so an upload is only committed after
    the session proved valid: validating before writing means a bad upload
    cannot destroy the previous working cookie file.
    """
    target = store_path(base_dir)
    old = target if target.exists() else None
    count = write_netscape(cookies, target)
    logger.info("stored %d youtube cookies at %s (replaced=%s)", count, target, bool(old))
    return CookieResult(path=target, count=count, replaced=str(old) if old else None)


def save_cookies_file(
    data: bytes,
    *,
    base_dir: Path,
    filename: str = "",
) -> CookieResult:
    """Parse an uploaded cookie file and save it as the bot's YouTube cookies.

    The file is only written when at least one cookie parsed (a wrong upload
    must not wipe a working session). When a new file IS saved, the previous
    cookie file (if a different path) is removed so no garbage accumulates.

    NOTE: the handler validates the session BEFORE calling this (see
    :func:`write_cookies`); this convenience wrapper skips validation.
    """
    cookies = parse_cookies(data, filename)
    if not cookies:
        return CookieResult(
            path=None,
            error="tidak ada cookie yang parseable (butuh Netscape .txt, JSON, atau Chrome net-export log)",
        )
    return write_cookies(cookies, base_dir=base_dir)


def purge_cookies(base_dir: Path) -> bool:
    """Delete the stored cookies file (used when replacing a session)."""
    target = store_path(base_dir)
    try:
        if target.exists():
            target.unlink()
            return True
    except OSError as exc:  # pragma: no cover
        logger.warning("could not remove cookie file %s: %s", target, exc)
    return False


def replace_cookies(old_path: str | None, new_path: Path) -> str | None:
    """Delete ``old_path`` when it differs from the freshly written cookie file.

    Prevents stale cookie files piling up when the stored path changes (e.g. the
    config points at a new location or an older upload left a copy behind).
    Returns the removed path, or ``None`` when nothing was removed.
    """
    if not old_path:
        return None
    try:
        old = Path(old_path).expanduser().resolve()
        new = Path(new_path).resolve()
    except OSError:
        return None
    if old == new:
        return None
    try:
        if old.is_file():
            old.unlink()
            return str(old)
    except OSError as exc:  # pragma: no cover
        logger.warning("could not remove stale cookie file %s: %s", old, exc)
    return None


# --------------------------------------------------------------------------
# Session validation + account info
# --------------------------------------------------------------------------

#: Browser UA needed for the youtube.com HTML probe (the default httpx UA is
#: answered with a consent page and no LOGGED_IN marker).
PROBE_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


@dataclass(frozen=True)
class AccountInfo:
    """Result of probing youtube.com with a cookie jar."""

    logged_in: bool = False
    account_name: str = ""
    channel_title: str = ""
    http_status: int = 0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.logged_in


def parse_account_info(html: str, status: int = 200) -> AccountInfo:
    """Extract the signed-in state and account name from the YouTube home HTML.

    YouTube embeds the login state in its page config: ``"LOGGED_IN":true``
    and ``"USER_ACCOUNT_NAME":"<handle>"``. A signed-out (or invalid-cookie)
    response has ``"LOGGED_IN":false`` or no marker at all.
    """
    logged_in = '"LOGGED_IN":true' in html
    account = ""
    for marker in ('"USER_ACCOUNT_NAME":"', '"CHANNEL_TITLE":"'):
        index = html.find(marker)
        if index < 0:
            continue
        start = index + len(marker)
        end = html.find('"', start)
        value = html[start:end] if end > start else ""
        if value and value != "N/A":
            account = value
            break
    return AccountInfo(logged_in=logged_in, account_name=account, http_status=status)


async def probe_account(html: str = "", *, cookies: dict[str, str] | None = None) -> AccountInfo:
    """Validate a cookie jar against youtube.com and read the account name.

    Synchronous helper :func:`parse_account_info` does the parsing; this async
    wrapper takes an optional pre-fetched HTML (tests pass it) or fetches the
    home page with ``cookies``.
    """
    if html or cookies is None:
        return parse_account_info(html)
    import httpx

    try:
        async with httpx.AsyncClient(
            timeout=20,
            follow_redirects=True,
            headers={"User-Agent": PROBE_USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
        ) as client:
            response = await client.get("https://www.youtube.com/", cookies=cookies)
        return parse_account_info(response.text, response.status_code)
    except Exception as exc:  # pragma: no cover - network failure
        return AccountInfo(error=str(exc))


def cookies_dict(path: Path) -> dict[str, str]:
    """Read a Netscape cookies file into ``{name: value}`` for HTTP probes."""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {}
    return {name: value for *_rest, name, value in parse_netscape(text)}


def read_for_use(path: Path) -> Path | None:
    """Return a *temporary copy* of the cookie file for yt-dlp.

    yt-dlp rewrites the cookie file it is given (it dumps the refreshed jar), so
    the canonical copy must never be handed to it directly: each run gets a
    throwaway copy under the system temp dir that is deleted afterwards.
    """
    import shutil
    import tempfile

    try:
        if not path or not path.is_file():
            return None
        handle, tmp_name = tempfile.mkstemp(prefix="ytcookies_", suffix=".txt")
        os.close(handle)
        shutil.copy2(path, tmp_name)
        os.chmod(tmp_name, 0o600)
        return Path(tmp_name)
    except OSError as exc:  # pragma: no cover
        logger.warning("cookie temp copy failed: %s", exc)
        return None
