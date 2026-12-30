"""Process-wide dependency container shared by every handler."""
from __future__ import annotations

from dataclasses import dataclass

from telegram.ext import ContextTypes

from .config import Settings
from .db import Database
from .repositories import Repositories
from .services.corona import CoronaService
from .services.langdetect import LanguageDetector
from .services.nsfw import NsfwService
from .services.pdf import PdfService
from .services.sholat import SholatService

RUNTIME_KEY = "runtime"


@dataclass
class Runtime:
    """Everything a handler needs that is not part of the Telegram update."""

    settings: Settings
    repos: Repositories
    sholat: SholatService
    corona: CoronaService
    pdf: PdfService
    nsfw: NsfwService
    language: LanguageDetector


def build_runtime(settings: Settings, db: Database) -> Runtime:
    """Assemble the runtime container around a (possibly not yet connected) DB."""
    repos = Repositories.build(db)
    return Runtime(
        settings=settings,
        repos=repos,
        sholat=SholatService(),
        corona=CoronaService(),
        pdf=PdfService(repos, settings),
        nsfw=NsfwService(),
        language=LanguageDetector(),
    )


def get_runtime(context: ContextTypes.DEFAULT_TYPE) -> Runtime:
    """Fetch the :class:`Runtime` stored in ``bot_data``."""
    runtime = context.application.bot_data.get(RUNTIME_KEY)
    if runtime is None:  # pragma: no cover - misconfiguration guard
        raise RuntimeError("runtime is not initialised in bot_data")
    return runtime
