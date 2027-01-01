"""Logging configuration (size-capped single file + console).

The log stays ONE file. ``RotatingFileHandler`` with ``backupCount=5`` produced
``srabat.log.1`` … ``srabat.log.5`` beside the main log: ``/log -show`` listed
them, ``/log -purge`` had to clean them, and the chat flooded with rotated
backups. This handler keeps the newest HALF of the file once it reaches
``max_bytes`` (drops the oldest lines from the middle downwards) instead of
renaming or wiping it, so the directory always holds exactly one log file and
recent lines survive every trim.
"""
from __future__ import annotations

import logging
from logging import FileHandler
from pathlib import Path

from .config import Settings
from .domain.redaction import redact_ips

LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


class RedactingFormatter(logging.Formatter):
    """Format a record, then mask every IP address in the rendered line."""

    def format(self, record: logging.LogRecord) -> str:  # noqa: A003
        return redact_ips(super().format(record))

#: Size at which the oldest half of the log is dropped (newest lines kept).
LOG_MAX_BYTES = 10 * 1024 * 1024


class CappedFileHandler(FileHandler):
    """Append to ONE log file; drop the OLDEST HALF when it reaches ``max_bytes``.

    ``FileHandler`` in ``"a"`` mode never renames and never multiplies files.
    When the file reaches ``max_bytes`` the handler keeps the newest half of the
    content (from the middle line boundary to the end) and rewrites the file in
    place, then keeps appending — one file, capped size, no ``.1``/``.2``
    backups, and the most recent lines are never lost (a full truncate used to
    wipe the whole history the moment the cap was hit).
    """

    def __init__(self, filename, max_bytes: int = LOG_MAX_BYTES, encoding: str = "utf-8",
                 delay: bool = False) -> None:
        self.max_bytes = max_bytes
        super().__init__(filename, mode="a", encoding=encoding, delay=delay)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._trim_when_full()
        except Exception:
            self.handleError(record)
            return
        super().emit(record)

    def _trim_when_full(self) -> None:
        """Keep the newest half of the file once it reached the cap."""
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
        path = Path(self.baseFilename)
        try:
            data = path.read_bytes()
        except OSError:
            data = b""
        half = len(data) // 2
        # Start the kept part on a line boundary so no partial line remains.
        cut = data.find(b"\n", half)
        kept = data[cut + 1:] if cut != -1 else data[half:]
        try:
            with path.open("wb") as handle:
                handle.write(kept)
        except OSError:
            pass
        self.stream = self._open()
        try:
            self.stream.seek(0, 2)  # append position after the rewrite
        except (OSError, ValueError):  # pragma: no cover - non-seekable
            pass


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
    formatter = RedactingFormatter(LOG_FORMAT, datefmt=DATE_FORMAT)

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
