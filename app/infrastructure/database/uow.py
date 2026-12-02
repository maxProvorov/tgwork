"""Unit of work backed by one SQLAlchemy ``AsyncSession``."""

from __future__ import annotations

from types import TracebackType

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.interfaces.repositories import (
    CollectionRunRepository,
    JobRepository,
    KeywordRepository,
    SettingsRepository,
    SourceRepository,
    UnitOfWork,
)
from app.infrastructure.database.repositories.jobs import SqlAlchemyJobRepository
from app.infrastructure.database.repositories.keywords import (
    SqlAlchemyKeywordRepository,
)
from app.infrastructure.database.repositories.runs import (
    SqlAlchemyCollectionRunRepository,
)
from app.infrastructure.database.repositories.settings import (
    SqlAlchemySettingsRepository,
)
from app.infrastructure.database.repositories.sources import (
    SqlAlchemySourceRepository,
)


class SqlAlchemyUnitOfWork(UnitOfWork):
    """Transaction boundary used by every application use case.

    A new instance is created for every collection step (``Database.uow()``).
    The session is created eagerly but no transaction is opened until the
    first query: SQLAlchemy sessions use "autobegin" on demand.
    """

    sources: SourceRepository
    jobs: JobRepository
    keywords: KeywordRepository
    settings: SettingsRepository
    runs: CollectionRunRepository

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session: AsyncSession = session_factory()
        self.sources = SqlAlchemySourceRepository(self._session)
        self.jobs = SqlAlchemyJobRepository(self._session)
        self.keywords = SqlAlchemyKeywordRepository(self._session)
        self.settings = SqlAlchemySettingsRepository(self._session)
        self.runs = SqlAlchemyCollectionRunRepository(self._session)

    @property
    def session(self) -> AsyncSession:
        return self._session

    async def __aenter__(self) -> SqlAlchemyUnitOfWork:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if exc_type is not None:
                await self.rollback()
        finally:
            await self._session.close()

    async def commit(self) -> None:
        await self._session.commit()

    async def rollback(self) -> None:
        await self._session.rollback()
