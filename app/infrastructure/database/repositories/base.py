"""Shared plumbing for SQLAlchemy repositories."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession


class SqlAlchemyRepository:
    """Base class holding the session used by the current unit of work.

    Repositories only ``flush()``; ``commit()``/``rollback()`` belong to the
    unit of work so a failure in one source never discards another source's
    progress.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @property
    def session(self) -> AsyncSession:
        return self._session
