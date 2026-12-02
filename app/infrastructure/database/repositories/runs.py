"""SQLAlchemy implementation of ``CollectionRunRepository``."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.domain.entities import CollectionRun
from app.domain.errors import ConflictError
from app.infrastructure.database.models.collection_run import CollectionRunModel
from app.infrastructure.database.repositories.base import SqlAlchemyRepository


class SqlAlchemyCollectionRunRepository(SqlAlchemyRepository):
    """Append-only collection history."""

    async def add(self, run: CollectionRun) -> CollectionRun:
        model = CollectionRunModel.from_entity(run)
        try:
            async with self._session.begin_nested():
                self._session.add(model)
                await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError(
                f"Collection run references missing source {run.source_id}"
            ) from exc
        return model.to_entity()

    async def list_recent(
        self, *, limit: int = 10, source_id: int | None = None
    ) -> list[CollectionRun]:
        statement = select(CollectionRunModel)
        if source_id is not None:
            statement = statement.where(CollectionRunModel.source_id == source_id)
        statement = statement.order_by(
            CollectionRunModel.started_at.desc(),
            CollectionRunModel.id.desc(),
        ).limit(max(0, limit))
        models = (await self._session.scalars(statement)).all()
        return [model.to_entity() for model in models]
