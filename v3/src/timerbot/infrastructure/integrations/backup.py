"""Daily database + source archive sent to the admin chat."""
from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import tarfile
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from timerbot.config import Settings
from timerbot.infrastructure.fileio import open_binary

if TYPE_CHECKING:  # pragma: no cover
    from telegram.ext import ExtBot

logger = logging.getLogger(__name__)

_EXCLUDED_DIRS = frozenset({".git", "__pycache__", "logs", "static", ".venv", "tests"})


def _create_backup_sync(settings: Settings) -> Path:
    """Copy the SQLite database and tar every ``.py`` file plus the database."""
    db_path = Path(settings.db_path)
    if db_path.exists():
        backup_db = settings.base_dir / "backup.db"
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(backup_db))
        try:
            with dst:
                src.backup(dst, pages=1)
        finally:
            dst.close()
            src.close()

    now = datetime.now()
    archive_path = settings.base_dir / f"sarbot{now:%d%m%Y-%H%M%S}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        for root, dirs, files in os.walk(settings.base_dir):
            dirs[:] = [d for d in dirs if d not in _EXCLUDED_DIRS]
            for name in files:
                if name.endswith(".py") or name == db_path.name:
                    full_path = os.path.join(root, name)
                    tar.add(full_path, arcname=os.path.relpath(full_path, settings.base_dir))
    return archive_path


async def create_backup_archive(settings: Settings) -> Path:
    """Build the backup archive in a worker thread."""
    return await asyncio.to_thread(_create_backup_sync, settings)


async def send_backup(bot: "ExtBot", settings: Settings) -> Path | None:
    """Create the archive and send it to ``BOT_CHAT_ID``."""
    archive = await create_backup_archive(settings)
    if settings.bot_chat_id is None:
        logger.warning("BOT_CHAT_ID is not set; backup archive kept at %s", archive)
        return archive
    async with open_binary(archive) as handle:
        await bot.send_document(settings.bot_chat_id, handle, filename=archive.name)
    logger.info("Backup archive sent: %s", archive.name)
    return archive
