"""Unit tests for StatsService using in-memory fakes."""

from __future__ import annotations

from datetime import datetime, timezone

from app.application.use_cases.stats import StatsService
from app.domain.entities import (
    AppSettings,
    CollectionRun,
    Job,
    JobStatus,
    RunStatus,
    Source,
    SourceType,
)
from tests.unit.fakes import FakeUnitOfWorkFactory, InMemoryStore

UTC = timezone.utc


def build(store: InMemoryStore) -> StatsService:
    return StatsService(FakeUnitOfWorkFactory(store))


def add_source(
    store: InMemoryStore,
    *,
    source_id: int,
    name: str,
    source_type: SourceType = SourceType.TELEGRAM,
    active: bool = True,
    last_error: str | None = None,
) -> Source:
    source = Source(
        id=source_id,
        name=name,
        source_type=source_type,
        identifier=f"@{name}",
        is_active=active,
        last_error=last_error,
        last_checked_at=datetime(2026, 1, 5, tzinfo=UTC),
    )
    store.add_source(source)
    return source


def add_job(
    store: InMemoryStore,
    *,
    source_id: int,
    number: int,
    status: JobStatus,
) -> Job:
    return store.add_job(
        Job(
            source_id=source_id,
            title=f"Job {number}",
            description="",
            content_hash=f"hash-{number}",
            status=status,
            collected_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )


def seed_populated_store() -> tuple[InMemoryStore, dict[str, int]]:
    store = InMemoryStore()
    store.settings = AppSettings(
        interval_minutes=45,
        notifications_enabled=False,
        collection_enabled=False,
    )
    first = add_source(store, source_id=1, name="First")
    second = add_source(
        store,
        source_id=2,
        name="Second",
        source_type=SourceType.RSS,
        active=False,
        last_error="feed down",
    )

    add_job(store, source_id=first.id, number=1, status=JobStatus.NEW)
    add_job(store, source_id=first.id, number=2, status=JobStatus.NEW)
    add_job(store, source_id=first.id, number=3, status=JobStatus.VIEWED)
    add_job(store, source_id=first.id, number=4, status=JobStatus.ARCHIVED)
    add_job(store, source_id=second.id, number=5, status=JobStatus.NEW)
    add_job(store, source_id=second.id, number=6, status=JobStatus.VIEWED)

    first_run = store.add_run(
        CollectionRun(
            source_id=first.id,
            trigger="schedule",
            started_at=datetime(2026, 1, 1, tzinfo=UTC),
            status=RunStatus.SUCCESS,
        )
    )
    first_newer = store.add_run(
        CollectionRun(
            source_id=first.id,
            trigger="schedule",
            started_at=datetime(2026, 1, 2, tzinfo=UTC),
            status=RunStatus.ERROR,
        )
    )
    second_run = store.add_run(
        CollectionRun(
            source_id=second.id,
            trigger="manual",
            started_at=datetime(2026, 1, 3, tzinfo=UTC),
            status=RunStatus.SUCCESS,
        )
    )
    return store, {
        "first_run": first_run.id,
        "first_newer": first_newer.id,
        "second_run": second_run.id,
    }


async def test_overview_aggregates_jobs_sources_settings_and_runs():
    store, run_ids = seed_populated_store()
    service = build(store)

    overview = await service.overview()

    assert overview.total_jobs == 6
    assert overview.new_jobs == 3
    assert overview.viewed_jobs == 2
    assert overview.total_sources == 2
    assert overview.active_sources == 1
    assert overview.interval_minutes == 45
    assert overview.collection_enabled is False
    assert overview.notifications_enabled is False
    assert overview.last_run is not None
    assert overview.last_run.id == run_ids["second_run"]

    by_id = {item.source_id: item for item in overview.per_source}
    assert by_id[1].name == "First"
    assert by_id[1].source_type == SourceType.TELEGRAM
    assert by_id[1].is_active is True
    assert by_id[1].job_count == 4
    assert by_id[1].new_job_count == 2
    assert by_id[1].last_checked_at is not None
    assert by_id[1].last_error is None

    assert by_id[2].name == "Second"
    assert by_id[2].source_type == SourceType.RSS
    assert by_id[2].is_active is False
    assert by_id[2].job_count == 2
    assert by_id[2].new_job_count == 1
    assert by_id[2].last_error == "feed down"


async def test_overview_defaults_for_empty_store():
    store = InMemoryStore()
    service = build(store)

    overview = await service.overview()

    assert overview.total_jobs == 0
    assert overview.new_jobs == 0
    assert overview.viewed_jobs == 0
    assert overview.total_sources == 0
    assert overview.active_sources == 0
    assert overview.interval_minutes == 30
    assert overview.collection_enabled is True
    assert overview.notifications_enabled is True
    assert overview.last_run is None
    assert overview.per_source == []


async def test_recent_runs_returns_newest_first_and_respects_limit():
    store, run_ids = seed_populated_store()
    service = build(store)

    runs = await service.recent_runs(limit=2)

    assert [run.id for run in runs] == [run_ids["second_run"], run_ids["first_newer"]]
    assert await service.recent_runs(limit=0) == []


async def test_recent_runs_can_be_limited_to_one():
    store, run_ids = seed_populated_store()
    service = build(store)

    runs = await service.recent_runs(limit=1)

    assert len(runs) == 1
    assert runs[0].id == run_ids["second_run"]
