"""Shared pytest fixtures and factory helpers.

Every database fixture uses a temporary SQLite file, never
``data/aggregator.db``, and no test performs network calls.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from itertools import count
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from app.domain.entities import (
    Job,
    Keyword,
    KeywordGroup,
    Source,
    SourceType,
)
from app.domain.interfaces.repositories import UnitOfWork
from app.domain.services import compute_content_hash
from app.infrastructure.database import Database


def _sqlite_url(path: Path) -> str:
    return f"sqlite+aiosqlite:///{path}"


@pytest_asyncio.fixture
async def tmp_database(tmp_path: Path) -> AsyncIterator[Database]:
    """Fresh file-backed SQLite database with the schema created from models."""
    database = Database(_sqlite_url(tmp_path / "test.db"))
    await database.create_all()
    try:
        yield database
    finally:
        await database.dispose()


@pytest_asyncio.fixture
async def database(tmp_database: Database) -> Database:
    """Alias for ``tmp_database`` (the database is ready to use)."""
    return tmp_database


@pytest_asyncio.fixture
async def migrated_database(tmp_path: Path) -> AsyncIterator[Database]:
    """Fresh SQLite database created by running all Alembic migrations."""
    database = Database(_sqlite_url(tmp_path / "migrated.db"))
    await database.migrate()
    try:
        yield database
    finally:
        await database.dispose()


@pytest.fixture
def uow_factory(database: Database) -> Callable[[], UnitOfWork]:
    """Factory returning a new unit of work for the test database."""
    return database.uow


@pytest.fixture
def source_factory() -> Callable[..., Source]:
    counter = count(1)

    def make_source(
        *,
        name: str | None = None,
        source_type: SourceType = SourceType.RSS,
        identifier: str | None = None,
        **overrides: Any,
    ) -> Source:
        index = next(counter)
        return Source(
            name=name or f"Test source {index}",
            source_type=source_type,
            identifier=identifier or f"https://example.test/feed/{index}.xml",
            **overrides,
        )

    return make_source


@pytest.fixture
def job_factory() -> Callable[..., Job]:
    counter = count(1)

    def make_job(
        source_id: int,
        *,
        title: str | None = None,
        description: str = "Remote Python developer position",
        external_id: str | None = None,
        content_hash: str | None = None,
        **overrides: Any,
    ) -> Job:
        index = next(counter)
        title = title or f"Python developer {index}"
        url = overrides.pop("url", f"https://example.test/jobs/{index}")
        return Job(
            source_id=source_id,
            title=title,
            description=description,
            url=url,
            external_id=external_id,
            content_hash=content_hash
            or compute_content_hash(title, description, url),
            **overrides,
        )

    return make_job


@pytest.fixture
def group_factory() -> Callable[..., KeywordGroup]:
    counter = count(1)

    def make_group(
        *,
        name: str | None = None,
        **overrides: Any,
    ) -> KeywordGroup:
        index = next(counter)
        return KeywordGroup(name=name or f"Test group {index}", **overrides)

    return make_group


@pytest.fixture
def keyword_factory() -> Callable[..., Keyword]:
    counter = count(1)

    def make_keyword(
        group_id: int,
        *,
        value: str | None = None,
        **overrides: Any,
    ) -> Keyword:
        index = next(counter)
        return Keyword(
            group_id=group_id,
            value=value or f"keyword-{index}",
            **overrides,
        )

    return make_keyword
