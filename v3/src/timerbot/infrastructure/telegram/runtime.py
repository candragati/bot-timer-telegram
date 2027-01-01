"""Typed DI container: settings, integration adapters and application services."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from telegram.ext import ContextTypes

from timerbot.application.corona import CoronaStatsService
from timerbot.application.english_day import EnglishDayService
from timerbot.application.membership import MembershipService
from timerbot.application.media import MediaService
from timerbot.application.moderation import ModerationService
from timerbot.application.news import NewsService
from timerbot.application.prayer import PrayerService
from timerbot.application.profiles import AfkService, ProfileService
from timerbot.application.quotes import QuoteService
from timerbot.application.recording import RecordingService
from timerbot.application.reputation import ReputationService
from timerbot.application.settings import SettingsService
from timerbot.application.timers import TimerDeliveryService, TimerService
from timerbot.config import Settings
from timerbot.infrastructure.database import Database
from timerbot.infrastructure.integrations import icetea as icetea_integration
from timerbot.infrastructure.integrations.legacy_http import LegacyHttpClient
from timerbot.infrastructure.integrations.corona import CoronaService
from timerbot.infrastructure.integrations.langdetect import LanguageDetector
from timerbot.infrastructure.integrations.news import NewsClient
from timerbot.infrastructure.integrations.nsfw import NsfwService
from timerbot.infrastructure.integrations.pdf import PdfService
from timerbot.infrastructure.integrations.shared_http import create_shared_client
from timerbot.infrastructure.integrations.sholat import SholatService
from timerbot.infrastructure.repositories import BotConfigRepository, Repositories
from timerbot.domain.ports import MessengerPort
from timerbot.infrastructure.telegram.messenger import TelegramMessenger, UnboundMessenger

logger = logging.getLogger(__name__)

RUNTIME_KEY = "runtime"


@dataclass
class Integrations:
    """Outbound adapters (HTTP APIs, PDF renderer, NSFW model, bridge)."""

    sholat: SholatService
    corona: CoronaService
    pdf: PdfService
    nsfw: NsfwService
    language: LanguageDetector
    news: NewsClient
    icetea: icetea_integration.IceTeaBridge
    legacy: LegacyHttpClient
    http: Any = None

    async def aclose(self) -> None:
        """Release every resource held by an integration (HTTP clients, NSFW model)."""
        for name, client in (
            ("sholat", self.sholat),
            ("corona", self.corona),
            ("language", self.language),
            ("news", self.news),
            ("icetea", self.icetea),
            ("legacy", self.legacy),
            ("nsfw", self.nsfw),
        ):
            try:
                await client.aclose()
            except Exception:  # pragma: no cover - best-effort shutdown
                logger.debug("failed to close %s client", name, exc_info=True)
        if self.http is not None:
            try:
                await self.http.aclose()
            except Exception:  # pragma: no cover - best-effort shutdown
                logger.debug("failed to close shared http client", exc_info=True)


@dataclass
class Services:
    """Application use cases, one named object per feature."""

    timers: TimerService
    delivery: TimerDeliveryService
    prayer: PrayerService
    quotes: QuoteService
    media: MediaService
    moderation: ModerationService
    recordings: RecordingService
    reputation: ReputationService
    profiles: ProfileService
    afk: AfkService
    settings: SettingsService
    membership: MembershipService
    english_day: EnglishDayService
    corona: CoronaStatsService
    news: NewsService


@dataclass
class Runtime:
    """Everything a handler or job needs, wired once at startup."""

    settings: Settings
    services: Services
    integrations: Integrations
    database: Database
    bot_config: BotConfigRepository

    async def aclose(self) -> None:
        """Close integration clients and the database connection."""
        await self.integrations.aclose()
        await self.database.close()


def build_runtime(settings: Settings, database: Database, bot: Any | None = None) -> Runtime:
    """Assemble repositories, integrations and services around a DB handle.

    ``bot`` may be ``None`` for offline tools/tests; a placeholder messenger
    is used then. The database is *not* connected here (see ``app.post_init``).
    """
    repositories = Repositories.build(database)
    messenger: MessengerPort = TelegramMessenger(bot) if bot is not None else UnboundMessenger()

    # One connection pool for every integration, created once at startup.
    shared_http = create_shared_client()
    integrations = Integrations(
        sholat=SholatService(client=shared_http),
        corona=CoronaService(client=shared_http),
        pdf=PdfService(repositories.rekam, repositories.media, settings),
        nsfw=NsfwService(),
        language=LanguageDetector(client=shared_http),
        news=NewsClient(client=shared_http),
        icetea=icetea_integration.IceTeaBridge(settings.icetea_key, client=shared_http),
        legacy=LegacyHttpClient(client=shared_http),
        http=shared_http,
    )
    settings_service = SettingsService(repositories.settings)
    timers = TimerService(repositories.timers)
    services = Services(
        timers=timers,
        delivery=TimerDeliveryService(timers, repositories.members, messenger),
        prayer=PrayerService(integrations.sholat, timers),
        quotes=QuoteService(repositories.quotes),
        media=MediaService(repositories.media, repositories.rekam),
        moderation=ModerationService(settings_service, messenger),
        recordings=RecordingService(repositories.rekam, integrations.pdf),
        reputation=ReputationService(repositories.profiles),
        profiles=ProfileService(repositories.profiles),
        afk=AfkService(repositories.profiles),
        settings=settings_service,
        membership=MembershipService(repositories.members, settings_service, timers),
        english_day=EnglishDayService(
            settings_service, repositories.blacklist, integrations.language, messenger
        ),
        corona=CoronaStatsService(
            repositories.corona, integrations.corona, messenger, settings.base_dir
        ),
        news=NewsService(integrations.news),
    )
    return Runtime(
        settings=settings,
        services=services,
        integrations=integrations,
        database=database,
        bot_config=repositories.bot_config,
    )


def get_runtime(context: ContextTypes.DEFAULT_TYPE) -> Runtime:
    """Fetch the :class:`Runtime` stored in ``bot_data``."""
    runtime = context.application.bot_data.get(RUNTIME_KEY)
    if runtime is None:  # pragma: no cover - misconfiguration guard
        raise RuntimeError("runtime is not initialised in bot_data")
    return runtime


__all__ = ["Integrations", "Runtime", "Services", "build_runtime", "get_runtime"]
