"""Interfaces exported for the application layer."""

from app.domain.interfaces.notifier import JobNotification, Notifier
from app.domain.interfaces.repositories import (
    CollectionRunRepository,
    JobRepository,
    KeywordRepository,
    SettingsRepository,
    SourceRepository,
    UnitOfWork,
)
from app.domain.interfaces.source import (
    DialogInfo,
    DialogProvider,
    FetchResult,
    JobSource,
    RawJob,
    SourceRegistry,
)

__all__ = [
    "CollectionRunRepository",
    "DialogInfo",
    "DialogProvider",
    "FetchResult",
    "JobNotification",
    "JobRepository",
    "JobSource",
    "KeywordRepository",
    "Notifier",
    "RawJob",
    "SettingsRepository",
    "SourceRegistry",
    "SourceRepository",
    "UnitOfWork",
]
