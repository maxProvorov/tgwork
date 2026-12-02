"""Statistics use cases."""

from __future__ import annotations

from typing import Callable

from app.application.dto import SourceStats, StatsOverview
from app.domain.entities import AppSettings, CollectionRun, JobStatus
from app.domain.interfaces import UnitOfWork


class StatsService:
    """Builds the overview shown by the bot."""

    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def overview(self) -> StatsOverview:
        async with self._uow_factory() as uow:
            settings = await uow.settings.get() or AppSettings()
            sources = await uow.sources.list()

            total_jobs = await uow.jobs.count()
            new_jobs = await uow.jobs.count(status=JobStatus.NEW)
            viewed_jobs = await uow.jobs.count(status=JobStatus.VIEWED)

            runs = await uow.runs.list_recent(limit=1)
            last_run = runs[0] if runs else None

            per_source: list[SourceStats] = []
            for source in sources:
                per_source.append(
                    SourceStats(
                        source_id=source.id or 0,
                        name=source.name,
                        source_type=source.source_type,
                        is_active=source.is_active,
                        job_count=await uow.jobs.count(source_id=source.id),
                        new_job_count=await uow.jobs.count(
                            source_id=source.id, status=JobStatus.NEW
                        ),
                        last_checked_at=source.last_checked_at,
                        last_error=source.last_error,
                    )
                )

            return StatsOverview(
                total_jobs=total_jobs,
                new_jobs=new_jobs,
                viewed_jobs=viewed_jobs,
                total_sources=len(sources),
                active_sources=sum(1 for source in sources if source.is_active),
                interval_minutes=settings.interval_minutes,
                collection_enabled=settings.collection_enabled,
                notifications_enabled=settings.notifications_enabled,
                last_run=last_run,
                per_source=per_source,
            )

    async def recent_runs(self, *, limit: int = 10) -> list[CollectionRun]:
        if limit <= 0:
            return []
        async with self._uow_factory() as uow:
            return await uow.runs.list_recent(limit=limit)
