"""Dependency container injected into every bot handler."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.application.use_cases import (
    CollectionService,
    JobService,
    KeywordService,
    SettingsService,
    SourceService,
    StatsService,
)
from app.core.config import Settings
from app.domain.interfaces import DialogProvider

if TYPE_CHECKING:  # pragma: no cover - runtime import would couple bot to core
    from app.bot.notifier import BotNotifier
    from app.core.scheduler import CollectionScheduler


@dataclass
class BotServices:
    """Everything the bot needs, assembled by the composition root.

    ``scheduler`` and ``notifier`` are only imported for type checking.  Tests
    can build this dataclass before ``app.core.scheduler`` exists and can pass
    lightweight fakes with the same duck-typed API.
    """

    env: Settings
    sources: SourceService
    keywords: KeywordService
    jobs: JobService
    app_settings: SettingsService
    stats: StatsService
    collection: CollectionService
    scheduler: "CollectionScheduler"
    notifier: "BotNotifier"
    telegram: DialogProvider | None = None


__all__ = ["BotServices"]
