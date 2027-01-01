"""Logging configuration (size-capped single file + console).

The log stays ONE file. ``RotatingFileHandler`` with ``backupCount=5`` produced
``srabat.log.1`` … ``srabat.log.5`` beside the main log: ``/log -show`` listed
them, ``/log -purge`` had to clean them, and the chat flooded with rotated
backups. This handler overwrites the log from the top once it reaches
``max_bytes`` (``mode="w"`` after the cap) instead of renaming it, so the
directory always holds exactly one log file.
"""
from __future__ import annotations

import logging
from logging import FileHandler
from pathlib import Path

from .config import Settings

LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

#: Size at which the log file is restarted from the beginning (overwrite).
LOG_MAX_BYTES = 10 * 1024 * 1024


class CappedFileHandler(FileHandler):
    """Append to ONE log file; restart it (overwrite) past ``max_bytes``.

    ``FileHandler`` in ``"a"`` mode never renames and never multiplies files.
    When the file reaches ``max_bytes`` the handler closes it, reopens in
    ``"w"`` mode (truncating) and keeps appending — one file, capped size, no
    ``.1``/``.2`` backups.
    """

    def __init__(self, filename, max_bytes: int = LOG_MAX_BYTES, encoding: str = "utf-8",
                 delay: bool = False) -> None:
        self.max_bytes = max_bytes
        super().__init__(filename, mode="a", encoding=encoding, delay=delay)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._truncate_when_full()
        except Exception:
            self.handleError(record)
            return
        super().emit(record)

    def _truncate_when_full(self) -> None:
        """Truncate the file once its size reached the cap."""
        if self.stream is None or self.max_bytes <= 0:
            return
        self.stream.flush()
        try:
            size = self.stream.tell()
        except (OSError, ValueError):
            return
        if size < self.max_bytes:
            return
        self.stream.close()
        self.mode = "w"  # FileHandler._open() truncates when mode is "w"
        self.stream = self._open()
        self.mode = "a"


def _remove_rotated_backups(log_file: Path) -> None:
    """Delete leftovers of the old rotating handler (``srabat.log.1`` …).

    The cap now overwrites the same file, so numeric backups are stale garbage:
    they made ``/log -show`` list extra files and filled the disk.
    """
    import re

    pattern = re.compile(re.escape(log_file.name) + r"\.\d+$")
    try:
        for path in log_file.parent.iterdir():
            if path.is_file() and pattern.fullmatch(path.name):
                path.unlink(missing_ok=True)
    except OSError:  # pragma: no cover - permission/disk issue
        pass


def setup_logging(settings: Settings, level: int = logging.INFO) -> logging.Logger:
    """Configure the root logger; safe to call more than once."""
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

    root = logging.getLogger()
    root.setLevel(level)
    for handler in root.handlers[:]:
        root.removeHandler(handler)
        handler.close()

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(level)
    root.addHandler(console_handler)

    try:
        _remove_rotated_backups(settings.log_file)
        file_handler = CappedFileHandler(
            filename=str(settings.log_file),
            max_bytes=LOG_MAX_BYTES,
            encoding="utf-8",
            delay=True,
        )
        file_handler.setFormatter(formatter)
        file_handler.setLevel(level)
        root.addHandler(file_handler)
    except OSError as exc:  # pragma: no cover - disk/permission issue
        root.warning("Could not set up file logging: %s", exc)

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    return root
