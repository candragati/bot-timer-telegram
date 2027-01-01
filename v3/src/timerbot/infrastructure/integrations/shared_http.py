"""One ``httpx.AsyncClient`` created at bot startup and reused by every integration.

Keeps a single connection pool (keep-alive sessions) for the whole process instead
of one pool per service. Services receive the client through ``client=`` and never
close it themselves; :class:`Integrations` closes it once on shutdown.
"""
from __future__ import annotations

import httpx

DEFAULT_TIMEOUT = 60.0


def create_shared_client(timeout: float = DEFAULT_TIMEOUT) -> httpx.AsyncClient:
    """Build the process-wide client (TLS verification disabled, redirects followed)."""
    return httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=True,
        verify=False,
        headers={"User-Agent": "Mozilla"},
        limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
    )


__all__ = ["DEFAULT_TIMEOUT", "create_shared_client"]
