"""Repository interfaces (ports).

The application layer depends on these protocols only.  Concrete SQLAlchemy
implementations live in ``app.infrastructure.database``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, Sequence, runtime_checkable

from app.domain.entities import (
    AppSettings,
    CollectionRun,
    Job,
    JobStatus,
    Keyword,
    KeywordGroup,
    Source,
    SourceType,
)


@runtime_checkable
class SourceRepository(Protocol):
    async def add(self, source: Source) -> Source: ...

    async def get(self, source_id: int) -> Source | None: ...

    async def get_by_identifier(
        self, source_type: SourceType, identifier: str
    ) -> Source | None: ...

    async def list(self, *, active_only: bool = False) -> list[Source]: ...

    async def update(self, source: Source) -> Source: ...

    async def delete(self, source_id: int) -> None: ...

    async def save_progress(
        self,
        source_id: int,
        *,
        last_processed_id: str | None,
        checked_at: datetime,
    ) -> None:
        """Persist the adapter cursor and clear the error state."""

    async def record_failure(
        self, source_id: int, *, error: str, checked_at: datetime
    ) -> None:
        """Store a truncated error message and bump the error counter."""


@runtime_checkable
class JobRepository(Protocol):
    async def add(self, job: Job) -> Job | None:
        """Insert a job, returning ``None`` when it is a duplicate."""

    async def exists(self, source_id: int, external_id: str) -> bool: ...

    async def exists_hash(self, content_hash: str) -> bool: ...

    async def get(self, job_id: int) -> Job | None: ...

    async def list(
        self,
        *,
        status: JobStatus | None = None,
        source_id: int | None = None,
        limit: int = 10,
        offset: int = 0,
    ) -> list[Job]: ...

    async def count(
        self, *, status: JobStatus | None = None, source_id: int | None = None
    ) -> int: ...

    async def mark_status(self, job_id: int, status: JobStatus) -> None: ...

    async def mark_notified(self, job_id: int) -> None: ...

    async def list_unnotified(self, limit: int = 20) -> list[Job]: ...

    async def delete_by_source(self, source_id: int) -> int:
        """Delete all stored jobs of one source; return the number removed."""


@runtime_checkable
class KeywordRepository(Protocol):
    async def add_group(self, group: KeywordGroup) -> KeywordGroup: ...

    async def get_group(self, group_id: int) -> KeywordGroup | None: ...

    async def list_groups(self, *, active_only: bool = False) -> list[KeywordGroup]: ...

    async def update_group(self, group: KeywordGroup) -> KeywordGroup: ...

    async def delete_group(self, group_id: int) -> None: ...

    async def set_group_sources(
        self, group_id: int, source_ids: Sequence[int]
    ) -> None: ...

    async def add_keyword(self, keyword: Keyword) -> Keyword: ...

    async def get_keyword(self, keyword_id: int) -> Keyword | None: ...

    async def list_keywords(
        self, group_id: int, *, active_only: bool = False
    ) -> list[Keyword]: ...

    async def update_keyword(self, keyword: Keyword) -> Keyword: ...

    async def delete_keyword(self, keyword_id: int) -> None: ...


@runtime_checkable
class SettingsRepository(Protocol):
    async def get(self) -> AppSettings: ...

    async def update(self, settings: AppSettings) -> AppSettings: ...


@runtime_checkable
class CollectionRunRepository(Protocol):
    async def add(self, run: CollectionRun) -> CollectionRun: ...

    async def list_recent(
        self, *, limit: int = 10, source_id: int | None = None
    ) -> list[CollectionRun]: ...


@runtime_checkable
class UnitOfWork(Protocol):
    """Transaction boundary.

    Repositories flush but do not commit.  The caller commits explicitly, so
    one failing source never loses the progress of previously processed ones.
    """

    sources: SourceRepository
    jobs: JobRepository
    keywords: KeywordRepository
    settings: SettingsRepository
    runs: CollectionRunRepository

    async def __aenter__(self) -> "UnitOfWork": ...

    async def __aexit__(self, exc_type, exc, tb) -> None: ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...
