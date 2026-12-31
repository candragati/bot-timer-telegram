"""Async supervisor that keeps the bot process alive (legacy ``v3/backup.py``).

The original script spawned ``python3 ~/v3/timerbot31.py`` from a background
thread and returned on the first non-zero exit. This version is a proper
asyncio restart loop with logging and a configurable delay.

Run with ``python3 scripts/backup.py`` (the standalone media viewer is now
``scripts/web_viewer.py``; this file is the process supervisor).
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

ENTRYPOINT = Path(__file__).resolve().parent.parent / "timerbot31.py"
RESTART_DELAY = 2.0

logger = logging.getLogger("supervisor")


async def supervise(entrypoint: Path = ENTRYPOINT, restart_delay: float = RESTART_DELAY) -> None:
    """Run ``entrypoint`` forever, restarting it whenever it exits."""
    restarts = 0
    while True:
        process = await asyncio.create_subprocess_exec(sys.executable, str(entrypoint))
        returncode = await process.wait()
        if returncode == 0:
            logger.info("bot exited normally")
        else:
            restarts += 1
            logger.warning("bot exited with code %s (restart #%s)", returncode, restarts)
        await asyncio.sleep(restart_delay)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    try:
        asyncio.run(supervise())
    except KeyboardInterrupt:
        logger.info("supervisor stopped")


if __name__ == "__main__":
    main()
