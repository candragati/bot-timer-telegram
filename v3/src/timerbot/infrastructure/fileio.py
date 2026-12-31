"""Non-blocking helpers for reading local files sent to Telegram."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import IO, AsyncIterator


@asynccontextmanager
async def open_binary(path: str | Path) -> AsyncIterator[IO[bytes]]:
    """Open ``path`` for binary reading in a worker thread.

    The open and close calls run through :func:`asyncio.to_thread` so reading
    local files from async handlers never blocks the event loop.
    """
    handle = await asyncio.to_thread(Path(path).open, "rb")
    try:
        yield handle
    finally:
        await asyncio.to_thread(handle.close)


__all__ = ["open_binary"]
