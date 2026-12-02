"""Unit tests for JobService using in-memory fakes."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.application.use_cases.jobs import JobService
from app.domain.entities import Job, JobStatus, JobType, Source, SourceType
from app.domain.errors import NotFoundError
from tests.unit.fakes import FakeUnitOfWorkFactory, InMemoryStore

UTC = timezone.utc


def build(store: InMemoryStore) -> JobService:
    return JobService(FakeUnitOfWorkFactory(store))


def add_source(
    store: InMemoryStore,
    *,
    source_id: int = 1,
    name: str = "Channel",
    source_type: SourceType = SourceType.TELEGRAM,
    identifier: str = "@channel",
) -> Source:
    return store.add_source(
        Source(
            id=source_id,
            name=name,
            source_type=source_type,
            identifier=identifier,
        )
    )


def add_job(
    store: InMemoryStore,
    *,
    source_id: int = 1,
    title: str = "Job",
    status: JobStatus = JobStatus.NEW,
    collected_at: datetime | None = None,
    job_type: JobType = JobType.VACANCY,
) -> Job:
    return store.add_job(
        Job(
            source_id=source_id,
            title=title,
            description=f"{title} description",
            content_hash=f"hash-{title}-{collected_at}",
            status=status,
            collected_at=collected_at or datetime(2026, 1, 1, tzinfo=UTC),
            job_type=job_type,
        )
    )


# ----------------------------------------------------------------------
# New jobs
# ----------------------------------------------------------------------
async def test_list_new_orders_by_collected_at_desc_with_pagination():
    store = InMemoryStore()
    add_source(store, name="Channel", source_type=SourceType.TELEGRAM)
    oldest = add_job(
        store, title="Oldest", collected_at=datetime(2026, 1, 1, tzinfo=UTC)
    )
    middle = add_job(
        store, title="Middle", collected_at=datetime(2026, 1, 1, 12, tzinfo=UTC)
    )
    newest = add_job(
        store, title="Newest", collected_at=datetime(2026, 1, 2, tzinfo=UTC)
    )
    add_job(
        store,
        title="Viewed",
        status=JobStatus.VIEWED,
        collected_at=datetime(2026, 1, 3, tzinfo=UTC),
    )
    service = build(store)

    page = await service.list_new(limit=2, offset=1)

    assert [item.job.id for item in page] == [middle.id, oldest.id]
    assert page[0].job.title == "Middle"
    assert page[0].source_name == "Channel"
    assert page[0].source_type == SourceType.TELEGRAM
    assert page[0].job_type == JobType.VACANCY

    everything = await service.list_new(limit=10)
    assert [item.job.id for item in everything] == [newest.id, middle.id, oldest.id]


async def test_list_new_returns_empty_for_empty_store_and_zero_limit():
    store = InMemoryStore()
    add_source(store)
    service = build(store)

    assert await service.list_new() == []
    assert await service.list_new(limit=0) == []


async def test_count_new():
    store = InMemoryStore()
    add_source(store)
    add_job(store, title="One")
    add_job(store, title="Two")
    add_job(store, title="Viewed", status=JobStatus.VIEWED)
    service = build(store)

    assert await service.count_new() == 2


# ----------------------------------------------------------------------
# History
# ----------------------------------------------------------------------
async def test_list_history_merges_viewed_and_archived():
    store = InMemoryStore()
    add_source(store)
    archived_old = add_job(
        store,
        title="Archived old",
        status=JobStatus.ARCHIVED,
        collected_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    archived_mid = add_job(
        store,
        title="Archived mid",
        status=JobStatus.ARCHIVED,
        collected_at=datetime(2026, 1, 3, tzinfo=UTC),
    )
    viewed_new = add_job(
        store,
        title="Viewed new",
        status=JobStatus.VIEWED,
        collected_at=datetime(2026, 1, 5, tzinfo=UTC),
    )
    viewed_mid = add_job(
        store,
        title="Viewed mid",
        status=JobStatus.VIEWED,
        collected_at=datetime(2026, 1, 4, tzinfo=UTC),
    )
    add_job(
        store,
        title="New",
        status=JobStatus.NEW,
        collected_at=datetime(2026, 1, 9, tzinfo=UTC),
    )
    service = build(store)

    history = await service.list_history(limit=10)
    assert [item.job.id for item in history] == [
        viewed_new.id,
        viewed_mid.id,
        archived_mid.id,
        archived_old.id,
    ]

    page = await service.list_history(limit=2, offset=1)
    assert [item.job.id for item in page] == [viewed_mid.id, archived_mid.id]


async def test_list_history_is_empty_without_processed_jobs():
    store = InMemoryStore()
    add_source(store)
    add_job(store, title="New only", status=JobStatus.NEW)
    service = build(store)

    assert await service.list_history() == []


# ----------------------------------------------------------------------
# Get / status changes
# ----------------------------------------------------------------------
async def test_get_returns_job_with_source():
    store = InMemoryStore()
    add_source(store, name="Feed", source_type=SourceType.RSS)
    job = add_job(store, title="Python", job_type=JobType.ORDER)
    service = build(store)

    result = await service.get(job.id)

    assert result.job.id == job.id
    assert result.source_name == "Feed"
    assert result.source_type == SourceType.RSS
    assert result.job_type == JobType.ORDER


async def test_get_missing_job_raises():
    store = InMemoryStore()
    service = build(store)

    with pytest.raises(NotFoundError):
        await service.get(999)


async def test_get_job_with_missing_source_raises():
    store = InMemoryStore()
    job = add_job(store, source_id=999)
    service = build(store)

    with pytest.raises(NotFoundError):
        await service.get(job.id)


async def test_mark_viewed_and_archived():
    store = InMemoryStore()
    add_source(store)
    job = add_job(store, title="Python")
    service = build(store)

    await service.mark_viewed(job.id)
    assert store.state.jobs[job.id].status == JobStatus.VIEWED

    await service.mark_archived(job.id)
    assert store.state.jobs[job.id].status == JobStatus.ARCHIVED

    with pytest.raises(NotFoundError):
        await service.mark_viewed(999)
    with pytest.raises(NotFoundError):
        await service.mark_archived(999)
