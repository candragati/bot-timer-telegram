"""Async process monitor + scheduled backup for the bot (legacy ``kandang_sarbot.py``).

Two concurrent tasks:

* ``monitor_script`` – ``git pull origin master``, run ``timerbot31.py``,
  restart it on exit/error with cooldown after repeated crashes, reporting to
  Telegram.
* ``schedule_backup`` – every day at 18:00 send a ``.tar.gz`` of the sources
  plus the SQLite database to ``BOT_CHAT_ID``.

All HTTP calls use ``httpx`` (async); process handling uses ``asyncio``.
"""
from __future__ import annotations

import asyncio
import datetime
import logging
import os
import signal
import sys
import tarfile
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from telegram.helpers import escape_markdown

_V3_DIR = os.path.dirname(os.path.abspath(__file__))
if _V3_DIR not in sys.path:
    sys.path.insert(0, _V3_DIR)

from bot.config import Settings, load_settings  # noqa: E402

logger = logging.getLogger("kandang")

MAX_RESTARTS = 5
COOLDOWN_SECONDS = 300
BACKUP_HOUR = 18
REQUEST_TIMEOUT = 60.0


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


async def send_telegram_message(settings: Settings, message: str) -> None:
    """Send a Markdown text to ``BOT_CHAT_ID`` via the Bot API."""
    if not settings.token or settings.bot_chat_id is None:
        logger.warning("Telegram notify skipped: TOKEN or BOT_CHAT_ID missing")
        return
    url = f"https://api.telegram.org/bot{settings.token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
            response = await client.post(
                url, data={"chat_id": settings.bot_chat_id, "text": message, "parse_mode": "Markdown"}
            )
        if response.status_code != 200:
            logger.warning("Gagal mengirim pesan: %s, %s", response.status_code, response.text)
    except Exception:
        logger.exception("send_telegram_message failed")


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


async def _git_pull(settings: Settings) -> tuple[bool, str]:
    process = await asyncio.create_subprocess_exec(
        "git", "pull", "origin", settings.git_branch, cwd=str(settings.base_dir),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        return False, stderr.decode(errors="replace") or stdout.decode(errors="replace")
    return True, stdout.decode(errors="replace").strip()


async def _stop_process(process: asyncio.subprocess.Process | None) -> None:
    if process is None:
        return
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except (ProcessLookupError, OSError) as exc:
        logger.debug("Error killing process: %s", exc)


async def monitor_script(settings: Settings) -> None:
    """Run the bot, restarting it when it exits; alert Telegram on failures."""
    script_path = settings.base_dir / "timerbot31.py"
    process: asyncio.subprocess.Process | None = None
    restart_count = 0
    while True:
        try:
            if process is None:
                try:
                    ok, output = await _git_pull(settings)
                    if ok:
                        await send_telegram_message(
                            settings,
                            "Bot Berhasil Dimulai Ulang dengan Pull Terbaru!\n"
                            f"Output:\n```\n{output}\n```",
                        )
                    else:
                        await send_telegram_message(
                            settings,
                            escape_markdown(
                                "Bot Berhasil Dimulai Ulang namun gagal melakukan git Pull Terbaru!\n"
                                f"Error: {output}"
                            ),
                        )
                except Exception as exc:
                    logger.exception("git pull failed")
                    await send_telegram_message(
                        settings, escape_markdown(f"Bot Berhasil Dimulai Ulang namun gagal git pull!\nError: {exc}")
                    )
                process = await asyncio.create_subprocess_exec(
                    sys.executable, str(script_path),
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )
                logger.info("Script started with PID: %s", process.pid)

            try:
                returncode = await asyncio.wait_for(process.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                continue

            if returncode != 0:
                restart_count += 1
                timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                await asyncio.to_thread(write_log_entry, settings, f"[{timestamp}] Restart ke {restart_count}")
                stderr_data = b""
                if process.stderr is not None:
                    stderr_data = await process.stderr.read()
                error_message = f"Script error (code {returncode}):\n{stderr_data.decode(errors='replace')}"
                await send_telegram_message(settings, f"Bot Error!\n{escape_markdown(error_message)}")
                logger.warning("Script keluar dengan kode %s. Me-restart...", returncode)
                if restart_count >= MAX_RESTARTS:
                    cooldown_message = (
                        f"Terlalu banyak restart ({restart_count}). "
                        f"Cooling down for {COOLDOWN_SECONDS / 60} minutes..."
                    )
                    logger.warning(cooldown_message)
                    await send_telegram_message(settings, cooldown_message)
                    await asyncio.sleep(COOLDOWN_SECONDS)
                    restart_count = 0
                await _stop_process(process)
                process = None
                await asyncio.sleep(2)
            else:
                logger.info("Script berhenti normal, me-restart...")
                process = None
                restart_count = 0
                await asyncio.sleep(2)
        except Exception as exc:
            error_message = f"Monitor error: {exc}"
            logger.exception("monitor error")
            await send_telegram_message(settings, f"Monitor Error!\n{escape_markdown(error_message)}")
            await _stop_process(process)
            process = None
            await asyncio.sleep(5)


async def _main(settings: Settings) -> None:
    await asyncio.gather(monitor_script(settings), schedule_backup(settings))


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
