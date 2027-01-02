"""Async monitor + scheduled backup for the bot (legacy ``kandang_sarbot.py``).

Monitoring only: it never starts ``timerbot31.py`` and never calls ``getUpdates``
— it uses the SAME bot token as the bot for ``sendMessage``/``sendDocument``
(allowed concurrently with the bot's polling) and watches the pm2 process.

Every ``KANDANG_INTERVAL`` seconds it reads ``pm2 jlist`` plus the bot's
heartbeat file (``timerbot.heartbeat``):

* status not ``online`` → report (pm2 owns the autorestart); only if it stays
  dead longer than ``KANDANG_DEAD_GRACE`` (default 60 s) does kandang run
  ``pm2 restart <name>``;
* ``online`` but heartbeat older than ``KANDANG_STUCK_TIMEOUT`` (default 90 s)
  → report STUCK + ``pm2 restart`` right away;
* ``restart_time`` bumped (pm2 auto-restarted after a crash) → report the crash
  with the last ``exit_code`` and the error log tail.

Reports go to ``BOT_CHAT_ID`` as HTML (title, status, exit code/signal, restarts,
last uptime, heartbeat age, log tail), followed by a "✅ online lagi" note when
the restart worked.

``schedule_backup`` still sends a ``.tar.gz`` of the sources + SQLite database to
``BOT_CHAT_ID`` every day at 18:00.
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import html
import json
import logging
import os
import signal
import sys
import tarfile
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from telegram.helpers import escape_markdown

_V3_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC_DIR = os.path.join(_V3_DIR, "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from timerbot.config import Settings, load_settings  # noqa: E402

logger = logging.getLogger("kandang")

BACKUP_HOUR = 18
REQUEST_TIMEOUT = 60.0

#: Heartbeat file written by ``timerbot.heartbeat`` (mtime = last event-loop tick).
HEARTBEAT_NAME = "timerbot.heartbeat"
#: Heartbeat older than this = event loop stuck.
STUCK_TIMEOUT = float(os.environ.get("KANDANG_STUCK_TIMEOUT", "90"))
#: How often the pm2 monitor checks status/heartbeat.
CHECK_INTERVAL = float(os.environ.get("KANDANG_INTERVAL", "5"))
#: Minimum seconds between two reports for the same kind of incident.
ALERT_COOLDOWN = float(os.environ.get("KANDANG_COOLDOWN", "600"))
#: Wait after ``pm2 restart`` before checking the new status.
RESTART_SETTLE_SECONDS = 3.0
#: How long to poll pm2 for ``online`` after a restart before declaring failure.
ONLINE_WAIT_SECONDS = float(os.environ.get("KANDANG_ONLINE_WAIT", "25"))
#: A dead process is left to pm2's own autorestart for this long before kandang
#: steps in with ``pm2 restart`` (pm2 gives up when status stays errored).
DEAD_GRACE_SECONDS = float(os.environ.get("KANDANG_DEAD_GRACE", "60"))
#: While the bot process is dead, answer /status /error /ping with this token
#: (getUpdates is free then; the poller stops before pm2 restart).
TAKEOVER_ENABLED = os.environ.get("KANDANG_TAKEOVER", "1").strip().lower() not in {"0", "false", "no", "off"}


def _now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %X")


def _log_path(settings: Settings) -> Path:
    return settings.base_dir / "sarbot.log"


def write_log_entry(settings: Settings, text: str) -> None:
    """Append a restart entry, replacing the trailing ``reading...`` marker."""
    log_path = _log_path(settings)
    try:
        lines = log_path.read_text(encoding="utf-8").splitlines(keepends=True)
        if lines:
            lines = lines[:-1]
    except FileNotFoundError:
        lines = []
    lines.append(f"{_now_str()} {text}\nreading...\n")
    log_path.write_text("".join(lines), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Diagnosis helpers
# --------------------------------------------------------------------------- #


def heartbeat_age(settings: Settings) -> float | None:
    """Seconds since the bot last stamped its heartbeat, or ``None`` if absent."""
    try:
        return time.time() - (Path(settings.base_dir) / HEARTBEAT_NAME).stat().st_mtime
    except OSError:
        return None


def tail_text(path: str | Path | None, max_lines: int = 20, max_chars: int = 1800) -> str:
    """Last non-empty lines of a log file (bounded read)."""
    if not path:
        return ""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - 8192))
            data = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    lines = [line for line in data.splitlines() if line.strip()]
    return "\n".join(lines[-max_lines:])[-max_chars:]


def _signal_name(code: int | None) -> str:
    if code is None or code >= 0:
        return ""
    try:
        return signal.Signals(-code).name
    except ValueError:
        return f"SIG{-code}"


def _human_duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} dtk"
    if seconds < 3600:
        return f"{seconds // 60} mnt"
    if seconds < 86400:
        return f"{seconds // 3600} jam"
    return f"{seconds // 86400} hari"


def format_report(
    title: str,
    *,
    status: str | None = None,
    exit_code: int | None = None,
    restarts: int | None = None,
    uptime: float | None = None,
    hb_age: float | None = None,
    log_tail: str = "",
) -> str:
    """HTML report (``parse_mode=HTML``) describing why the bot went down."""
    rows: list[str] = []
    if status:
        rows.append(f"status: <code>{html.escape(str(status))}</code>")
    if exit_code is not None:
        sig = _signal_name(exit_code)
        rows.append(f"exit: <code>{exit_code}</code>" + (f" ({sig})" if sig else ""))
    if restarts is not None:
        rows.append(f"restarts: <code>{restarts}</code>")
    if uptime is not None:
        rows.append(f"uptime terakhir: <code>{_human_duration(uptime)}</code>")
    if hb_age is not None:
        rows.append(f"heartbeat: <code>{hb_age:.0f} dtk lalu</code>")
    text = f"<b>{html.escape(title)}</b>"
    if rows:
        text += "\n" + "\n".join(rows)
    if log_tail:
        text += f"\n\n<pre>{html.escape(log_tail)}</pre>"
    return text[:4000]


# --------------------------------------------------------------------------- #
# Telegram (same token, sendMessage only — never getUpdates)
# --------------------------------------------------------------------------- #


async def send_telegram_message(settings: Settings, message: str, *, html_mode: bool = False) -> None:
    """Send a text to ``BOT_CHAT_ID`` via the Bot API (HTML or Markdown)."""
    if not settings.token or settings.bot_chat_id is None:
        logger.warning("Telegram notify skipped: TOKEN or BOT_CHAT_ID missing")
        return
    url = f"https://api.telegram.org/bot{settings.token}/sendMessage"
    payload = {
        "chat_id": settings.bot_chat_id,
        "text": message,
        "parse_mode": "HTML" if html_mode else "Markdown",
    }
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
            response = await client.post(url, data=payload)
        if response.status_code != 200:
            logger.warning("Gagal mengirim pesan: %s, %s", response.status_code, response.text)
    except Exception:
        logger.exception("send_telegram_message failed")


# --------------------------------------------------------------------------- #
# Backup (legacy)
# --------------------------------------------------------------------------- #


def _build_backup_archive(settings: Settings) -> tuple[Path, datetime.datetime, datetime.datetime]:
    start = datetime.datetime.now()
    timestamp = start.strftime("%d%m%Y-%H%M%S")
    archive_path = settings.base_dir / f"sarbot{timestamp}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        for root, dirs, files in os.walk(settings.base_dir):
            dirs[:] = [d for d in dirs if d not in {".git", "__pycache__", "logs", "static", "tests"}]
            for name in files:
                if name.endswith(".py") or name == Path(settings.db_path).name:
                    full = os.path.join(root, name)
                    tar.add(full, arcname=os.path.relpath(full, settings.base_dir))
    return archive_path, start, datetime.datetime.now()


async def backup_and_send(settings: Settings) -> None:
    """Create the archive and upload it to Telegram (with duration caption)."""
    if not settings.token or settings.bot_chat_id is None:
        logger.warning("Backup skipped: TOKEN or BOT_CHAT_ID missing")
        return
    archive_path, start, end = await asyncio.to_thread(_build_backup_archive, settings)
    duration = int((end - start).total_seconds())
    url = f"https://api.telegram.org/bot{settings.token}/sendDocument"
    try:
        with archive_path.open("rb") as handle:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
                response = await client.post(
                    url,
                    data={
                        "chat_id": settings.bot_chat_id,
                        "parse_mode": "Markdown",
                        "caption": f"{start}\n{end}\n\n{duration} detik",
                    },
                    files={"document": (archive_path.name, handle, "application/gzip")},
                )
        if response.status_code != 200:
            error_msg = f"Gagal mengirim dokumen: {response.status_code}, {response.text}"
            logger.warning(error_msg)
            await send_telegram_message(settings, escape_markdown(error_msg))
        else:
            logger.info("Backup %s berhasil dikirim.", archive_path.name)
    finally:
        archive_path.unlink(missing_ok=True)


async def schedule_backup(settings: Settings) -> None:
    """Sleep until the next 18:00 local time, then run :func:`backup_and_send`."""
    zone = ZoneInfo(settings.timezone)
    while True:
        now = datetime.datetime.now(zone)
        target = now.replace(hour=BACKUP_HOUR, minute=0, second=0, microsecond=0)
        if now >= target:
            target += datetime.timedelta(days=1)
        sleep_seconds = max(0.0, (target - now).total_seconds())
        logger.info("Backup dijadwalkan dalam %.0f detik.", sleep_seconds)
        await asyncio.sleep(sleep_seconds)
        await backup_and_send(settings)


# --------------------------------------------------------------------------- #
# pm2 mode
# --------------------------------------------------------------------------- #


def _find_pm2_entry(entries: list[dict], name: str) -> dict | None:
    for entry in entries:
        env = entry.get("pm2_env") or {}
        if env.get("name") == name:
            return entry
    return None


async def _pm2_jlist(settings: Settings) -> list[dict]:
    process = await asyncio.create_subprocess_exec(
        settings.pm2_bin, "jlist",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    stdout, _ = await process.communicate()
    text = stdout.decode(errors="replace")
    start = text.find("[")
    if start < 0:
        return []
    try:
        return json.loads(text[start:])
    except ValueError:
        return []


async def _pm2_restart(settings: Settings, name: str) -> None:
    process = await asyncio.create_subprocess_exec(
        settings.pm2_bin, "restart", name,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    await process.communicate()


def _pm2_uptime_seconds(env: dict) -> float | None:
    started = env.get("pm_uptime")
    if not started:
        return None
    try:
        started = float(started)
    except (TypeError, ValueError):
        return None
    if started > 1e12:  # epoch milliseconds on some pm2 versions
        started /= 1000.0
    return max(0.0, time.time() - started)


def pm2_health(status: str, hb_age: float | None, stuck_timeout: float = STUCK_TIMEOUT) -> str:
    """Classify a pm2 process: ``"alive"``, ``"stuck"`` or ``"dead"``."""
    if status != "online":
        return "dead"
    if hb_age is not None and hb_age > stuck_timeout:
        return "stuck"
    return "alive"


async def _tg_call(settings: Settings, method: str, payload: dict, timeout: float = 40.0) -> dict:
    """Raw Bot API call (JSON body); returns ``{}`` on any failure."""
    if not settings.token:
        return {}
    url = f"https://api.telegram.org/bot{settings.token}/{method}"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, data=payload)
        return response.json()
    except Exception:
        return {}


async def _pm2_env(settings: Settings, name: str) -> dict:
    entries = await _pm2_jlist(settings)
    return (_find_pm2_entry(entries, name) or {}).get("pm2_env") or {}


async def dead_status_report(settings: Settings, name: str) -> str:
    """``/status`` answer while the bot is dead (pm2 facts + error tail)."""
    env = await _pm2_env(settings, name)
    hb_age = heartbeat_age(settings)
    log_path = env.get("pm_err_log_path") or env.get("pm_out_log_path")
    return format_report(
        f"🔴 {name} mati — sarbot takeover",
        status=str(env.get("status") or "unknown"),
        exit_code=env.get("exit_code"),
        restarts=env.get("restart_time"),
        uptime=_pm2_uptime_seconds(env),
        hb_age=hb_age,
        log_tail=tail_text(log_path, max_lines=12),
    )


async def dead_error_report(settings: Settings, name: str) -> str:
    """``/error`` answer while the bot is dead: last lines of the pm2 error log."""
    env = await _pm2_env(settings, name)
    log_path = env.get("pm_err_log_path") or env.get("pm_out_log_path")
    return format_report(
        f"📄 {name} error log",
        status=str(env.get("status") or "unknown"),
        exit_code=env.get("exit_code"),
        log_tail=tail_text(log_path, max_lines=40, max_chars=3600),
    )


async def _run_git(settings: Settings, *args: str) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        "git", *args, cwd=str(settings.base_dir),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    stdout, _ = await process.communicate()
    return process.returncode or 0, stdout.decode(errors="replace").strip()


async def pull_branch(settings: Settings) -> str:
    """Branch to pull: the checked-out branch wins (like /restart_pull).

    ``GIT_BRANCH`` is only consulted when HEAD is detached; the remote default
    branch is the last resort.
    """
    code, out = await _run_git(settings, "rev-parse", "--abbrev-ref", "HEAD")
    current = out.strip()
    if code == 0 and current and current != "HEAD":
        return current
    configured = (settings.git_branch or "").strip()
    if configured:
        return configured
    code, out = await _run_git(
        settings, "rev-parse", "--verify", "--quiet", "refs/remotes/origin/HEAD"
    )
    if code == 0 and out.strip():
        return out.strip().rsplit("/", 1)[-1]
    return "master"


async def _git_pull_text(settings: Settings) -> str:
    """Pull the checked-out branch in the project dir; last 1500 chars of output."""
    branch = await pull_branch(settings)
    _, output = await _run_git(settings, "pull", "origin", branch)
    return f"branch {branch}\n{output}"[-1500:]


async def pull_and_restart(settings: Settings, name: str, do_pull: bool = True) -> str:
    """``git pull`` (optional) + ``pm2 restart`` + wait for online; HTML result."""
    parts: list[str] = []
    if do_pull:
        try:
            output = await _git_pull_text(settings)
            parts.append("git pull:\n" + (output or "(no output)"))
        except Exception as exc:  # pragma: no cover - subprocess failure
            parts.append(f"git pull gagal: {exc}")
    await _pm2_restart(settings, name)
    await asyncio.sleep(RESTART_SETTLE_SECONDS)
    deadline = time.monotonic() + ONLINE_WAIT_SECONDS
    env: dict = {}
    status = "unknown"
    while True:
        env = await _pm2_env(settings, name)
        status = str(env.get("status") or "unknown")
        if status == "online" or time.monotonic() >= deadline:
            break
        await asyncio.sleep(1.0)
    head = f"✅ {name} online lagi" if status == "online" else f"⚠️ {name} masih {status}"
    text = f"<b>{html.escape(head)}</b>"
    if parts:
        text += f"\n<pre>{html.escape(chr(10).join(parts))}</pre>"
    if status != "online":
        log_path = env.get("pm_err_log_path") or env.get("pm_out_log_path")
        tail = tail_text(log_path, max_lines=10)
        if tail:
            text += f"\n<pre>{html.escape(tail)}</pre>"
    return text[:4000]


async def minimal_crash_notice(settings: Settings, name: str, command: str) -> str:
    """Public crash notice for any registered command while the bot is down.

    No diagnostics (exit code, restarts, log tail) and no sudo-only hints
    (/status, /error, /restart_pull) — those are admin-only.
    """
    env = await _pm2_env(settings, name)
    status = str(env.get("status") or "unknown")
    return (
        f"🔴 <b>{html.escape(name)}</b> sedang error (<code>{html.escape(status)}</code>)\n"
        f"Perintah <code>{html.escape(command)}</code> tidak bisa dijalankan — "
        "bot sedang error, admin akan segera memperbaiki."
    )


async def takeover_loop(
    settings: Settings,
    name: str,
    stop: asyncio.Event,
    control: dict | None = None,
) -> None:
    """Answer ``/status``, ``/error``, ``/ping``, ``/restart_pull`` while the bot is dead.

    Only runs when the bot process is not polling (status != online), so the
    shared token has no ``getUpdates`` conflict; it stops before a restart.
    ``control["restart_requested_at"]`` tells the monitor a restart is in flight.
    """
    control = control if control is not None else {}
    offset: int | None = None
    while not stop.is_set():
        # The bot polls again as soon as pm2 says online: back off immediately
        # so both processes never call getUpdates at the same time.
        if str((await _pm2_env(settings, name)).get("status") or "") == "online":
            return
        payload: dict = {"timeout": 20}
        if offset is not None:
            payload["offset"] = offset
        result = await _tg_call(settings, "getUpdates", payload, timeout=30.0)
        if not result.get("ok"):
            await asyncio.sleep(2)
            continue
        for update in result.get("result") or []:
            offset = int(update.get("update_id", 0)) + 1
            message = update.get("message") or {}
            text = (message.get("text") or "").strip()
            chat_id = (message.get("chat") or {}).get("id")
            if not chat_id or not text.startswith("/"):
                continue
            command = text.split()[0].split("@")[0].lower()
            sender_id = (message.get("from") or {}).get("id")
            is_sudo = sender_id in settings.sudo_ids
            if command == "/ping":
                body = f"pong — sarbot takeover ({name} mati)"
            elif command in {"/status", "/kandang", "/sarbot"} and is_sudo:
                body = await dead_status_report(settings, name)
            elif command in {"/error", "/log"} and is_sudo:
                body = await dead_error_report(settings, name)
            elif command in {"/restart_pull", "/restart"} and is_sudo:
                await _tg_call(
                    settings,
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": (
                            "⏳ git pull + restart " + name + "..."
                            if command == "/restart_pull"
                            else "⏳ restart " + name + "..."
                        ),
                        "reply_to_message_id": message.get("message_id"),
                    },
                )
                control["restart_requested_at"] = time.time()
                result = await pull_and_restart(settings, name, command == "/restart_pull")
                await _tg_call(
                    settings,
                    "sendMessage",
                    {"chat_id": chat_id, "text": result, "parse_mode": "HTML"},
                )
                # still down -> keep answering commands (loop re-checks status)
                continue
            else:
                # Any other registered command (/rqotd, /status bot, ...) cannot run
                # while the process is down: answer with a minimal crash notice.
                body = await minimal_crash_notice(settings, name, command)
            await _tg_call(
                settings,
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": body,
                    "parse_mode": "HTML",
                    "reply_to_message_id": message.get("message_id"),
                },
            )


async def monitor_pm2(settings: Settings, name: str) -> None:
    """Watch the pm2-managed bot: report why it crashed/stuck, restart when needed.

    pm2 already auto-restarts a crashed process, so a bump of ``restart_time``
    (with the last ``exit_code`` + error log still describing the death) is the
    crash signal. ``stuck`` (online but heartbeat stale) is restarted right away;
    a ``dead`` status is only reported at first — pm2 owns the autorestart — and
    kandang runs ``pm2 restart`` itself only when the process stays down longer
    than ``DEAD_GRACE_SECONDS``.
    """
    alerted: str | None = None
    last_alert = 0.0
    last_restarts: int | None = None
    dead_since: float | None = None
    takeover_task: asyncio.Task | None = None
    takeover_stop = asyncio.Event()
    control: dict = {"restart_requested_at": 0.0}

    async def _stop_takeover() -> None:
        nonlocal takeover_task, takeover_stop
        if takeover_task is not None:
            takeover_stop.set()
            takeover_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await takeover_task
            takeover_task = None
            takeover_stop = asyncio.Event()

    async def _start_takeover() -> None:
        nonlocal takeover_task
        if takeover_task is not None and takeover_task.done():
            takeover_task = None
        if not TAKEOVER_ENABLED or takeover_task is not None:
            return
        takeover_task = asyncio.create_task(takeover_loop(settings, name, takeover_stop, control))

    async def _wait_online(timeout: float | None = None) -> tuple[str, dict]:
        """Poll pm2 until the process is online (pm2 restart takes a few seconds)."""
        deadline = time.monotonic() + (ONLINE_WAIT_SECONDS if timeout is None else timeout)
        status2, env2 = "unknown", {}
        while True:
            entries = await _pm2_jlist(settings)
            env2 = (_find_pm2_entry(entries, name) or {}).get("pm2_env") or {}
            status2 = str(env2.get("status") or "unknown")
            if status2 == "online" or time.monotonic() >= deadline:
                return status2, env2
            await asyncio.sleep(1.0)

    async def _restart_and_confirm() -> None:
        nonlocal last_restarts
        await _pm2_restart(settings, name)
        await asyncio.sleep(RESTART_SETTLE_SECONDS)
        status2, env2 = await _wait_online()
        if status2 == "online":
            await send_telegram_message(
                settings,
                f"✅ <b>{html.escape(name)}</b> sudah online lagi setelah restart.",
                html_mode=True,
            )
        else:
            log_path = env2.get("pm_err_log_path") or env2.get("pm_out_log_path")
            await send_telegram_message(
                settings,
                format_report(
                    f"⚠️ {name} masih {status2} setelah restart",
                    status=status2,
                    exit_code=env2.get("exit_code"),
                    restarts=env2.get("restart_time"),
                    uptime=_pm2_uptime_seconds(env2),
                    hb_age=heartbeat_age(settings),
                    log_tail=tail_text(log_path),
                ),
                html_mode=True,
            )
        last_restarts = env2.get("restart_time")

    while True:
        try:
            entries = await _pm2_jlist(settings)
            entry = _find_pm2_entry(entries, name)
            if entry is None:
                if alerted != "missing":
                    await send_telegram_message(
                        settings,
                        format_report(f"⚠️ {name} tidak ada di pm2", status="missing"),
                        html_mode=True,
                    )
                    alerted = "missing"
                last_restarts = None
                dead_since = None
                await _stop_takeover()
            else:
                env = entry.get("pm2_env") or {}
                status = str(env.get("status") or "unknown")
                restarts = env.get("restart_time")
                hb_age = heartbeat_age(settings)
                health = pm2_health(status, hb_age)
                log_path = env.get("pm_err_log_path") or env.get("pm_out_log_path")
                now = time.time()

                restarted = False
                crashed = (
                    isinstance(restarts, int)
                    and last_restarts is not None
                    and restarts > last_restarts
                )
                if crashed and now - last_alert > ALERT_COOLDOWN:
                    await send_telegram_message(
                        settings,
                        format_report(
                            f"🔴 {name} crash (restart ke-{restarts})",
                            status=status,
                            exit_code=env.get("exit_code"),
                            restarts=restarts,
                            uptime=_pm2_uptime_seconds(env),
                            hb_age=hb_age,
                            log_tail=tail_text(log_path),
                        ),
                        html_mode=True,
                    )
                    last_alert = now

                if health == "stuck":
                    dead_since = None
                    if alerted != "stuck" or now - last_alert > ALERT_COOLDOWN:
                        await send_telegram_message(
                            settings,
                            format_report(
                                f"🟠 {name} STUCK (heartbeat {hb_age:.0f} dtk)",
                                status=status,
                                exit_code=env.get("exit_code"),
                                restarts=restarts,
                                uptime=_pm2_uptime_seconds(env),
                                hb_age=hb_age,
                                log_tail=tail_text(log_path),
                            ),
                            html_mode=True,
                        )
                        alerted = "stuck"
                        last_alert = now
                        await _restart_and_confirm()
                        alerted = None
                        restarted = True
                elif health == "dead":
                    await _start_takeover()
                    if dead_since is None:
                        dead_since = now
                    if control.get("restart_requested_at", 0.0) > dead_since:
                        # takeover already ran git pull + pm2 restart: restart grace
                        dead_since = control["restart_requested_at"]
                    if alerted != "dead" or now - last_alert > ALERT_COOLDOWN:
                        await send_telegram_message(
                            settings,
                            format_report(
                                f"🔴 {name} mati",
                                status=status,
                                exit_code=env.get("exit_code"),
                                restarts=restarts,
                                uptime=_pm2_uptime_seconds(env),
                                hb_age=hb_age,
                                log_tail=tail_text(log_path),
                            ),
                            html_mode=True,
                        )
                        alerted = "dead"
                        last_alert = now
                    if now - dead_since >= DEAD_GRACE_SECONDS:
                        # pm2 did not bring it back (errored/stopped): step in.
                        logger.warning("%s masih mati %.0f dtk; pm2 restart", name, now - dead_since)
                        await _stop_takeover()
                        await _restart_and_confirm()
                        dead_since = None
                        alerted = None
                        restarted = True
                else:
                    await _stop_takeover()
                    dead_since = None
                    if alerted is not None:
                        await send_telegram_message(
                            settings,
                            f"✅ <b>{html.escape(name)}</b> online lagi.",
                            html_mode=True,
                        )
                        alerted = None

                if isinstance(restarts, int) and not restarted:
                    last_restarts = restarts
        except Exception:
            logger.exception("monitor_pm2 error")
        await asyncio.sleep(CHECK_INTERVAL)


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


async def _main(settings: Settings) -> None:
    name = (
        os.environ.get("KANDANG_PM2_NAME")
        or settings.pm2_process_name
        or "timerbot31"
    )
    logger.info("Kandang memantau proses pm2 '%s' (token sama, tanpa getUpdates)", name)
    await asyncio.gather(monitor_pm2(settings, name), schedule_backup(settings))


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    settings = load_settings(require_token=False)
    try:
        asyncio.run(_main(settings))
    except KeyboardInterrupt:
        logger.info("Received KeyboardInterrupt. Exiting...")


if __name__ == "__main__":
    main()
