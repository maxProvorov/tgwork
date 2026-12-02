"""SQLAlchemy implementation of ``JobRepository``."""

from __future__ import annotations

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from app.domain.entities import Job, JobStatus
from app.infrastructure.database.models.common import enum_value
from app.infrastructure.database.models.job import JobModel
from app.infrastructure.database.repositories.base import SqlAlchemyRepository


class SqlAlchemyJobRepository(SqlAlchemyRepository):
    """Job storage with two-level deduplication.

    A job is a duplicate when ``(source_id, external_id)`` already exists or
    when its global ``content_hash`` was seen before.  The pre-check keeps the
    common path cheap; a savepoint around the insert catches concurrent/batch
    duplicates without poisoning the surrounding transaction.
    """

    async def add(self, job: Job) -> Job | None:
        if job.external_id is not None and await self.exists(
            job.source_id, job.external_id
        ):
            return None
        if await self.exists_hash(job.content_hash):
            return None

        model = JobModel.from_entity(job)
        try:
            async with self._session.begin_nested():
                self._session.add(model)
                await self._session.flush()
        except IntegrityError:
            return None
        return model.to_entity()

    async def exists(self, source_id: int, external_id: str) -> bool:
        statement = (
            select(JobModel.id)
            .where(
                JobModel.source_id == source_id,
                JobModel.external_id == external_id,
            )
            .limit(1)
        )
        return await self._session.scalar(statement) is not None

    async def exists_hash(self, content_hash: str) -> bool:
        statement = (
            select(JobModel.id)
            .where(JobModel.content_hash == content_hash)
            .limit(1)
        )
        return await self._session.scalar(statement) is not None

    async def get(self, job_id: int) -> Job | None:
        model = await self._session.get(JobModel, job_id)
        return model.to_entity() if model is not None else None

    async def list(
        self,
        *,
        status: JobStatus | None = None,
        source_id: int | None = None,
        limit: int = 10,
        offset: int = 0,
    ) -> list[Job]:
        statement = select(JobModel)
        if status is not None:
            statement = statement.where(JobModel.status == enum_value(status))
        if source_id is not None:
            statement = statement.where(JobModel.source_id == source_id)
        statement = (
            statement.order_by(JobModel.collected_at.desc(), JobModel.id.desc())
            .limit(max(0, limit))
            .offset(max(0, offset))
        )
        models = (await self._session.scalars(statement)).all()
        return [model.to_entity() for model in models]

    async def count(
        self, *, status: JobStatus | None = None, source_id: int | None = None
    ) -> int:
        statement = select(func.count()).select_from(JobModel)
        if status is not None:
            statement = statement.where(JobModel.status == enum_value(status))
        if source_id is not None:
            statement = statement.where(JobModel.source_id == source_id)
        return int(await self._session.scalar(statement) or 0)

    async def mark_status(self, job_id: int, status: JobStatus) -> None:
        await self._session.execute(
            update(JobModel)
            .where(JobModel.id == job_id)
            .values(status=enum_value(status))
        )

    async def mark_notified(self, job_id: int) -> None:
        await self._session.execute(
            update(JobModel).where(JobModel.id == job_id).values(is_notified=True)
        )

    async def list_unnotified(self, limit: int = 20) -> list[Job]:
        statement = (
            select(JobModel)
            .where(JobModel.is_notified.is_(False))
            .order_by(JobModel.collected_at.asc(), JobModel.id.asc())
            .limit(max(0, limit))
        )
        models = (await self._session.scalars(statement)).all()
        return [model.to_entity() for model in models]

    async def delete_by_source(self, source_id: int) -> int:
        result = await self._session.execute(
            delete(JobModel).where(JobModel.source_id == source_id)
        )
        return int(result.rowcount or 0)
