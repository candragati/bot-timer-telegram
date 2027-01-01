"""Process-wide httpx defaults: every client skips TLS verification.

Applied on package import so the Telegram Bot API request objects (PTB builds
its own ``httpx.AsyncClient``), the shared integration client and any ad-hoc
``httpx.AsyncClient(...)`` call all default to ``verify=False``.
"""
from __future__ import annotations

import httpx

_patched = False


def apply_httpx_defaults() -> None:
    """Force ``verify=False`` as the default for httpx sync/async clients."""
    global _patched
    if _patched:
        return
    for cls in (httpx.Client, httpx.AsyncClient):
        original = cls.__init__

        def make(orig):
            def __init__(self, *args, **kwargs):  # noqa: N807 - wrapper
                kwargs.setdefault("verify", False)
                orig(self, *args, **kwargs)

            return __init__

        cls.__init__ = make(original)
    _patched = True


__all__ = ["apply_httpx_defaults"]
