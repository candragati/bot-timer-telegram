"""timerbot — async, layered Telegram group-assistant bot.

Layer overview:

* :mod:`timerbot.domain` – pure models, ports and rules (no I/O)
* :mod:`timerbot.application` – use-case services depending on ports
* :mod:`timerbot.infrastructure` – SQLite repositories, HTTP integrations and
  the Telegram adapter (runtime container, handlers, jobs)
* :mod:`timerbot.app` – composition root (``build_application`` / ``main``)
"""

__version__ = "4.0.0"

__all__ = ["__version__"]

from timerbot._httpx_defaults import apply_httpx_defaults as _apply_httpx_defaults

_apply_httpx_defaults()
