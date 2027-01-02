"""Liveness heartbeat written by the bot; read by ``scripts/kandang_sarbot.py``.

The event loop writes ``timerbot.heartbeat`` (mtime = last tick) every second.
If the process is alive but the event loop is blocked (stuck handler), the file
stops moving and the watchdog can detect it and restart the bot.
"""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

HEARTBEAT_FILENAME = "timerbot.heartbeat"


def heartbeat_path(base_dir: Path | str) -> Path:
    return Path(base_dir) / HEARTBEAT_FILENAME


def write_heartbeat(base_dir: Path | str) -> None:
    """Atomically stamp the heartbeat file with the current time and pid."""
    path = heartbeat_path(base_dir)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(f"{time.time():.3f} {os.getpid()}\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def heartbeat_age(base_dir: Path | str, now: float | None = None) -> float | None:
    """Seconds since the last heartbeat, or ``None`` when the file is missing."""
    try:
        mtime = heartbeat_path(base_dir).stat().st_mtime
    except OSError:
        return None
    return (time.time() if now is None else now) - mtime


async def heartbeat_loop(base_dir: Path | str, interval: float = 1.0) -> None:
    """Stamp the heartbeat every ``interval`` seconds (runs until cancelled)."""
    while True:
        write_heartbeat(base_dir)
        await asyncio.sleep(interval)
