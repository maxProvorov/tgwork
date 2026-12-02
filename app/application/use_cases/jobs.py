"""Job browsing use cases."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from app.application.dto import JobWithSource
from app.domain.entities import Job, JobStatus, ensure_utc
from app.domain.errors import NotFoundError
from app.domain.interfaces import UnitOfWork

_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


def _order_key(job: Job) -> tuple[datetime, int]:
    return (ensure_utc(job.collected_at) or _EPOCH, job.id or 0)


def _pagination(limit: int, offset: int) -> tuple[int, int]:
    return max(0, int(limit)), max(0, int(offset))


class JobService:
    """Reads collected jobs and changes their status."""

    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def list_new(
        self, *, limit: int = 10, offset: int = 0
    ) -> list[JobWithSource]:
        limit, offset = _pagination(limit, offset)
        if limit == 0:
            return []
        async with self._uow_factory() as uow:
            jobs = await uow.jobs.list(
                status=JobStatus.NEW, limit=limit, offset=offset
            )
            return [await self._enrich(uow, job) for job in jobs]

    async def count_new(self) -> int:
        async with self._uow_factory() as uow:
            return await uow.jobs.count(status=JobStatus.NEW)

    async def list_history(
        self, *, limit: int = 10, offset: int = 0
    ) -> list[JobWithSource]:
        limit, offset = _pagination(limit, offset)
        if limit == 0:
            return []
        fetch_limit = limit + offset
        async with self._uow_factory() as uow:
            viewed = await uow.jobs.list(
                status=JobStatus.VIEWED, limit=fetch_limit
            )
            archived = await uow.jobs.list(
                status=JobStatus.ARCHIVED, limit=fetch_limit
            )
            # Each status list is already sorted by collected_at DESC, so the
            # union only needs the first ``offset + limit`` rows of each side.
            merged = sorted(viewed + archived, key=_order_key, reverse=True)
            selected = merged[offset : offset + limit]
            return [await self._enrich(uow, job) for job in selected]

    async def get(self, job_id: int) -> JobWithSource:
        async with self._uow_factory() as uow:
            job = await uow.jobs.get(job_id)
            if job is None:
                raise NotFoundError(f"Job {job_id} not found")
            return await self._enrich(uow, job)

    async def mark_viewed(self, job_id: int) -> None:
        await self._mark(job_id, JobStatus.VIEWED)

    async def mark_archived(self, job_id: int) -> None:
        await self._mark(job_id, JobStatus.ARCHIVED)

    async def _mark(self, job_id: int, status: JobStatus) -> None:
        async with self._uow_factory() as uow:
            job = await uow.jobs.get(job_id)
            if job is None:
                raise NotFoundError(f"Job {job_id} not found")
            await uow.jobs.mark_status(job_id, status)
            await uow.commit()

    async def _enrich(self, uow: UnitOfWork, job: Job) -> JobWithSource:
        source = await uow.sources.get(job.source_id)
        if source is None:
            raise NotFoundError(
                f"Source {job.source_id} for job {job.id} not found"
            )
        return JobWithSource(
            job=job,
            source_name=source.name,
            source_type=source.source_type,
        )
