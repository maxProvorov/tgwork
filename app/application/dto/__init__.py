"""Data transfer objects shared by use cases and the bot."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.domain.entities import (
    CollectionRun,
    Job,
    JobType,
    RunStatus,
    Source,
    SourceType,
)


@dataclass
class SourceFailure:
    source_id: int
    source_name: str
    error: str


@dataclass
class CollectionSummary:
    trigger: str
    started_at: datetime
    finished_at: datetime
    sources_total: int = 0
    sources_ok: int = 0
    sources_failed: int = 0
    sources_skipped: int = 0
    items_fetched: int = 0
    items_new: int = 0
    notifications_sent: int = 0
    failures: list[SourceFailure] = field(default_factory=list)

    @property
    def duration_seconds(self) -> float:
        return max(0.0, (self.finished_at - self.started_at).total_seconds())


@dataclass
class JobWithSource:
    job: Job
    source_name: str
    source_type: SourceType

    @property
    def job_type(self) -> JobType:
        return self.job.job_type


@dataclass
class SourceStatus:
    source: Source
    last_run: CollectionRun | None = None
    job_count: int = 0


@dataclass
class SourceStats:
    source_id: int
    name: str
    source_type: SourceType
    is_active: bool
    job_count: int
    new_job_count: int
    last_checked_at: datetime | None = None
    last_error: str | None = None


@dataclass
class StatsOverview:
    total_jobs: int = 0
    new_jobs: int = 0
    viewed_jobs: int = 0
    total_sources: int = 0
    active_sources: int = 0
    interval_minutes: int = 30
    collection_enabled: bool = True
    notifications_enabled: bool = True
    last_run: CollectionRun | None = None
    per_source: list[SourceStats] = field(default_factory=list)


@dataclass
class TelegramAuthStatus:
    authorized: bool
    user_name: str | None = None
    user_id: int | None = None
    error: str | None = None


@dataclass
class RunOutcome:
    """Internal result for one source, before aggregation."""

    source: Source
    run: CollectionRun
    status: RunStatus
