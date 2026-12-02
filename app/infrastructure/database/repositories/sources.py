"""SQLAlchemy implementation of ``SourceRepository``."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from app.domain.entities import Source, SourceType, ensure_utc, utcnow
from app.domain.errors import ConflictError, NotFoundError
from app.infrastructure.database.models.common import enum_value
from app.infrastructure.database.models.source import SourceModel
from app.infrastructure.database.repositories.base import SqlAlchemyRepository

_ERROR_MAX_CHARS = 500


class SqlAlchemySourceRepository(SqlAlchemyRepository):
    """CRUD and collection progress for sources."""

    async def add(self, source: Source) -> Source:
        model = SourceModel.from_entity(source)
        try:
            async with self._session.begin_nested():
                self._session.add(model)
                await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError(
                f"Source {source.source_type!s}:{source.identifier} already exists"
            ) from exc
        return model.to_entity()

    async def get(self, source_id: int) -> Source | None:
        model = await self._session.get(SourceModel, source_id)
        return model.to_entity() if model is not None else None

    async def get_by_identifier(
        self, source_type: SourceType, identifier: str
    ) -> Source | None:
        statement = select(SourceModel).where(
            SourceModel.source_type == enum_value(source_type),
            SourceModel.identifier == identifier,
        )
        model = await self._session.scalar(statement)
        return model.to_entity() if model is not None else None

    async def list(self, *, active_only: bool = False) -> list[Source]:
        statement = select(SourceModel).order_by(SourceModel.id)
        if active_only:
            statement = statement.where(SourceModel.is_active.is_(True))
        models = (await self._session.scalars(statement)).all()
        return [model.to_entity() for model in models]

    async def update(self, source: Source) -> Source:
        if source.id is None:
            raise NotFoundError("Cannot update a source without an id")
        model = await self._session.get(SourceModel, source.id)
        if model is None:
            raise NotFoundError(f"Source {source.id} does not exist")
        try:
            async with self._session.begin_nested():
                model.name = source.name
                model.source_type = enum_value(source.source_type)
                model.identifier = source.identifier
                model.is_active = source.is_active
                model.last_processed_id = source.last_processed_id
                model.last_checked_at = ensure_utc(source.last_checked_at)
                model.job_type = enum_value(source.job_type)
                model.config = dict(source.config or {})
                model.last_error = source.last_error
                model.error_count = source.error_count
                model.updated_at = utcnow()
                await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError(
                f"Source {source.source_type!s}:{source.identifier} already exists"
            ) from exc
        return model.to_entity()

    async def delete(self, source_id: int) -> None:
        await self._session.execute(
            delete(SourceModel).where(SourceModel.id == source_id)
        )

    async def save_progress(
        self,
        source_id: int,
        *,
        last_processed_id: str | None,
        checked_at: datetime,
    ) -> None:
        await self._session.execute(
            update(SourceModel)
            .where(SourceModel.id == source_id)
            .values(
                last_processed_id=last_processed_id,
                last_error=None,
                error_count=0,
                last_checked_at=ensure_utc(checked_at),
                updated_at=utcnow(),
            )
        )

    async def record_failure(
        self, source_id: int, *, error: str, checked_at: datetime
    ) -> None:
        await self._session.execute(
            update(SourceModel)
            .where(SourceModel.id == source_id)
            .values(
                last_error=error[:_ERROR_MAX_CHARS],
                error_count=SourceModel.error_count + 1,
                last_checked_at=ensure_utc(checked_at),
                updated_at=utcnow(),
            )
        )
