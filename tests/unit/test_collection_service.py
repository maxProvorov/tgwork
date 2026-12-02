"""Unit tests for CollectionService using in-memory fakes."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from app.application.dto import CollectionSummary
from app.application.use_cases.collection import CollectionService
from app.domain.entities import (
    AppSettings,
    Job,
    JobType,
    Keyword,
    KeywordGroup,
    MatchType,
    RunStatus,
    Source,
    SourceType,
    Trigger,
    utcnow,
)
from app.domain.errors import CollectionBusyError, SourceParseError, SourceUnavailableError
from app.domain.interfaces.source import FetchResult, RawJob
from app.domain.services import compute_content_hash
from tests.unit.fakes import (
    FakeJobSource,
    FakeNotifier,
    FakeSourceRegistry,
    FakeUnitOfWorkFactory,
    InMemoryStore,
)


def make_source(
    *,
    source_id: int | None = None,
    source_type: SourceType = SourceType.TELEGRAM,
    name: str = "Source",
    identifier: str = "@source",
    active: bool = True,
    job_type: JobType = JobType.VACANCY,
    last_processed_id: str | None = None,
) -> Source:
    return Source(
        id=source_id,
        name=name,
        source_type=source_type,
        identifier=identifier,
        is_active=active,
        job_type=job_type,
        last_processed_id=last_processed_id,
    )


def seed_keywords(
    store: InMemoryStore,
    *,
    values: tuple[tuple[str, bool], ...] = (("python", False),),
    source_ids: list[int] | None = None,
    active: bool = True,
) -> KeywordGroup:
    group = store.add_group(
        KeywordGroup(name="Group", is_active=active), source_ids=source_ids
    )
    for index, (value, excluded) in enumerate(values, start=1):
        store.add_keyword(
            Keyword(
                id=index,
                group_id=group.id,
                value=value,
                match_type=MatchType.WORD,
                is_excluded=excluded,
            )
        )
    return group


def raw(
    title: str,
    description: str = "",
    *,
    external_id: str | None = None,
    url: str | None = None,
    published_at: datetime | None = None,
) -> RawJob:
    return RawJob(
        title=title,
        description=description,
        external_id=external_id,
        url=url,
        published_at=published_at,
    )


def build(
    store: InMemoryStore,
    adapters: list[FakeJobSource],
    notifier: FakeNotifier | None = None,
    *,
    limit: int = 50,
) -> tuple[CollectionService, FakeUnitOfWorkFactory]:
    factory = FakeUnitOfWorkFactory(store)
    service = CollectionService(
        factory,
        FakeSourceRegistry(adapters),
        notifier,
        limit_per_source=limit,
    )
    return service, factory


# ----------------------------------------------------------------------
# Happy path
# ----------------------------------------------------------------------
async def test_pause_between_sources(monkeypatch):
    store = InMemoryStore()
    store.add_source(make_source(source_id=1, identifier="@one"))
    store.add_source(make_source(source_id=2, identifier="@two"))
    adapter = FakeJobSource(SourceType.TELEGRAM)
    factory = FakeUnitOfWorkFactory(store)
    service = CollectionService(
        factory,
        FakeSourceRegistry([adapter]),
        None,
        pause_between_sources_seconds=1.5,
    )
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    summary = await service.collect_all("manual")

    assert summary.sources_total == 2
    assert sleeps == [1.5]


async def test_scan_window_filters_messages_outside_dates():
    store = InMemoryStore()
    source = make_source()
    source.config = {"scan_since": "2026-01-02T00:00:00+00:00"}
    store.add_source(source)
    seed_keywords(store)
    adapter = FakeJobSource(
        results=[
            FetchResult(
                items=[
                    raw(
                        "Python old",
                        external_id="old",
                        published_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    ),
                    raw(
                        "Python new",
                        external_id="new",
                        published_at=datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc),
                    ),
                ]
            )
        ]
    )
    service, _ = build(store, [adapter])

    summary = await service.collect_all("manual")

    assert summary.items_fetched == 2
    assert summary.items_new == 1
    assert [job.title for job in store.state.jobs.values()] == ["Python new"]


async def test_success_filters_and_persists_jobs_cursor_and_run():
    store = InMemoryStore()
    source = store.add_source(make_source(last_processed_id="old"))
    seed_keywords(store)
    published = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    adapter = FakeJobSource(
        results=[
            FetchResult(
                items=[
                    raw(
                        "Python developer",
                        "Remote role",
                        external_id="10",
                        url="https://example.com/10",
                        published_at=published,
                    ),
                    raw("Java developer", "Not relevant", external_id="11"),
                    raw("Python analyst", "Also relevant", external_id="12"),
                ],
                next_cursor="42",
            )
        ]
    )
    service, _ = build(store, [adapter], limit=25)

    summary = await service.collect_all()

    assert isinstance(summary, CollectionSummary)
    assert summary.trigger == "manual"
    assert summary.sources_total == 1
    assert summary.sources_ok == 1
    assert summary.sources_failed == 0
    assert summary.sources_skipped == 0
    assert summary.items_fetched == 3
    assert summary.items_new == 2
    assert summary.failures == []
    assert summary.started_at.tzinfo is not None
    assert summary.finished_at.tzinfo is not None

    assert adapter.fetch_calls[0][0].id == source.id
    assert adapter.fetch_calls[0][1] == 25

    stored_source = store.state.sources[source.id]
    assert stored_source.last_processed_id == "42"
    assert stored_source.last_checked_at is not None
    assert stored_source.last_checked_at.tzinfo is not None
    assert stored_source.last_error is None

    jobs = list(store.state.jobs.values())
    assert len(jobs) == 2
    python_job = next(job for job in jobs if job.external_id == "10")
    assert python_job.title == "Python developer"
    assert python_job.description == "Remote role"
    assert python_job.source_id == source.id
    assert python_job.status.value == "new"
    assert python_job.job_type == JobType.VACANCY
    assert python_job.matched_keywords == ["python"]
    assert python_job.url == "https://example.com/10"
    assert python_job.published_at == published
    assert python_job.collected_at is not None
    assert python_job.collected_at.tzinfo is not None
    assert python_job.content_hash == compute_content_hash(
        "Python developer", "Remote role", "https://example.com/10"
    )
    assert len(python_job.content_hash) == 64

    runs = store.state.runs
    assert len(runs) == 1
    assert runs[0].status == RunStatus.SUCCESS
    assert runs[0].items_fetched == 3
    assert runs[0].items_new == 2
    assert runs[0].trigger == "manual"
    assert runs[0].finished_at is not None


async def test_naive_published_at_is_normalised_to_utc():
    store = InMemoryStore()
    store.add_source(make_source())
    seed_keywords(store)
    adapter = FakeJobSource(
        results=[
            FetchResult(
                items=[
                    raw(
                        "Python developer",
                        external_id="1",
                        published_at=datetime(2026, 1, 2, 3, 4, 5),
                    )
                ]
            )
        ]
    )
    service, _ = build(store, [adapter])

    await service.collect_all()

    job = next(iter(store.state.jobs.values()))
    assert job.published_at is not None
    assert job.published_at.tzinfo is not None
    assert job.published_at.utcoffset().total_seconds() == 0


async def test_job_type_is_inherited_from_source():
    store = InMemoryStore()
    source = store.add_source(make_source(job_type=JobType.ORDER))
    seed_keywords(store)
    adapter = FakeJobSource(
        results=[FetchResult(items=[raw("Python order", external_id="1")])]
    )
    service, _ = build(store, [adapter])

    summary = await service.collect_all()

    assert summary.items_new == 1
    job = next(iter(store.state.jobs.values()))
    assert job.job_type == JobType.ORDER
    assert job.source_id == source.id


async def test_trigger_enum_is_normalised_to_string():
    store = InMemoryStore()
    store.add_source(make_source())
    seed_keywords(store)
    adapter = FakeJobSource()
    service, _ = build(store, [adapter])

    summary = await service.collect_all(Trigger.SCHEDULE)

    assert summary.trigger == "schedule"
    assert store.state.runs[0].trigger == "schedule"


async def test_source_scoped_group_is_not_applied_to_another_source():
    store = InMemoryStore()
    first = store.add_source(make_source(source_id=1, identifier="@one"))
    store.add_source(
        make_source(source_id=2, identifier="@two", source_type=SourceType.RSS)
    )
    # The group only applies to source 2, so source 1 must reject the item.
    seed_keywords(store, source_ids=[2])
    first_adapter = FakeJobSource(
        SourceType.TELEGRAM,
        results=[FetchResult(items=[raw("Python developer", external_id="1")])],
    )
    second_adapter = FakeJobSource(
        SourceType.RSS,
        results=[FetchResult(items=[raw("Python developer", external_id="2")])],
    )
    service, _ = build(store, [first_adapter, second_adapter])

    summary = await service.collect_all()

    assert summary.items_fetched == 2
    assert summary.items_new == 1
    jobs = list(store.state.jobs.values())
    assert len(jobs) == 1
    assert jobs[0].source_id == 2
    # Source 1 still saves progress and a successful run.
    assert store.state.sources[first.id].last_checked_at is not None
    assert len(store.state.runs) == 2


# ----------------------------------------------------------------------
# Deduplication and cursors
# ----------------------------------------------------------------------
async def test_second_run_inserts_no_duplicates_but_still_counts_fetched():
    store = InMemoryStore()
    store.add_source(make_source())
    seed_keywords(store)
    adapter = FakeJobSource(
        results=[
            FetchResult(
                items=[
                    raw("Python developer", external_id="1"),
                    raw("Python analyst", external_id="2"),
                ]
            )
        ]
    )
    notifier = FakeNotifier()
    service, _ = build(store, [adapter], notifier)

    first = await service.collect_all()
    second = await service.collect_all()

    assert first.items_new == 2
    assert second.items_fetched == 2
    assert second.items_new == 0
    assert len(store.state.jobs) == 2
    assert len(notifier.notifications) == 2
    assert len(store.state.runs) == 2


async def test_zero_items_still_saves_progress_and_success_run():
    store = InMemoryStore()
    source = store.add_source(make_source(last_processed_id="cursor-7"))
    adapter = FakeJobSource(results=[FetchResult(items=[], next_cursor=None)])
    service, _ = build(store, [adapter])

    summary = await service.collect_all()

    assert summary.items_fetched == 0
    assert summary.items_new == 0
    assert summary.sources_ok == 1
    stored = store.state.sources[source.id]
    assert stored.last_processed_id == "cursor-7"
    assert stored.last_checked_at is not None
    assert len(store.state.runs) == 1
    assert store.state.runs[0].status == RunStatus.SUCCESS
    assert store.state.runs[0].items_fetched == 0


async def test_next_cursor_is_saved_even_without_items():
    store = InMemoryStore()
    source = store.add_source(make_source(last_processed_id="old"))
    adapter = FakeJobSource(results=[FetchResult(items=[], next_cursor="new")])
    service, _ = build(store, [adapter])

    await service.collect_all()

    assert store.state.sources[source.id].last_processed_id == "new"


# ----------------------------------------------------------------------
# Failure isolation
# ----------------------------------------------------------------------
async def test_source_failure_is_recorded_and_does_not_stop_next_source():
    store = InMemoryStore()
    broken = store.add_source(
        make_source(
            source_id=1,
            identifier="@broken",
            name="Broken",
            last_processed_id="cursor-1",
        )
    )
    healthy = store.add_source(
        make_source(
            source_id=2,
            source_type=SourceType.RSS,
            identifier="https://example.com/feed",
            name="Healthy",
            last_processed_id="old",
        )
    )
    seed_keywords(store)
    broken_adapter = FakeJobSource(
        SourceType.TELEGRAM, fetch_error=SourceUnavailableError("telegram is down")
    )
    healthy_adapter = FakeJobSource(
        SourceType.RSS,
        results=[
            FetchResult(items=[raw("Python developer", external_id="1")], next_cursor="2")
        ],
    )
    service, _ = build(store, [broken_adapter, healthy_adapter])

    summary = await service.collect_all()

    assert summary.sources_total == 2
    assert summary.sources_ok == 1
    assert summary.sources_failed == 1
    assert summary.items_fetched == 1
    assert summary.items_new == 1
    assert len(summary.failures) == 1
    assert summary.failures[0].source_id == broken.id
    assert summary.failures[0].source_name == "Broken"
    assert "telegram is down" in summary.failures[0].error

    broken_row = store.state.sources[broken.id]
    assert broken_row.last_error == "telegram is down"
    assert broken_row.error_count == 1
    assert broken_row.last_processed_id == "cursor-1"  # cursor is not advanced
    assert broken_row.last_checked_at is not None

    healthy_row = store.state.sources[healthy.id]
    assert healthy_row.last_processed_id == "2"
    assert healthy_row.last_error is None
    assert len(store.state.jobs) == 1
    assert next(iter(store.state.jobs.values())).source_id == healthy.id

    runs_by_source = {run.source_id: run for run in store.state.runs}
    assert runs_by_source[broken.id].status == RunStatus.ERROR
    assert runs_by_source[broken.id].error_message == "telegram is down"
    assert runs_by_source[healthy.id].status == RunStatus.SUCCESS


async def test_persist_error_rolls_back_source_and_continues():
    store = InMemoryStore()
    failing = store.add_source(
        make_source(source_id=1, identifier="@one", last_processed_id="cursor-1")
    )
    healthy = store.add_source(
        make_source(
            source_id=2,
            source_type=SourceType.RSS,
            identifier="https://example.com/feed",
            last_processed_id="old",
        )
    )
    seed_keywords(store)
    first_adapter = FakeJobSource(
        SourceType.TELEGRAM,
        results=[
            FetchResult(items=[raw("Python developer", external_id="1")], next_cursor="9")
        ],
    )
    second_adapter = FakeJobSource(
        SourceType.RSS,
        results=[FetchResult(items=[raw("Python analyst", external_id="2")])],
    )
    store.fail_next("jobs.add", RuntimeError("insert failed"))
    service, _ = build(store, [first_adapter, second_adapter])

    summary = await service.collect_all()

    assert summary.sources_failed == 1
    assert summary.sources_ok == 1
    assert summary.items_new == 1
    assert summary.failures[0].source_id == failing.id
    assert store.state.sources[failing.id].last_processed_id == "cursor-1"
    assert store.state.sources[failing.id].last_error == "insert failed"
    assert store.state.sources[healthy.id].last_processed_id == "old"

    jobs = list(store.state.jobs.values())
    assert len(jobs) == 1
    assert jobs[0].source_id == healthy.id

    runs_by_source = {run.source_id: run for run in store.state.runs}
    assert runs_by_source[failing.id].status == RunStatus.ERROR
    assert runs_by_source[healthy.id].status == RunStatus.SUCCESS


async def test_unknown_adapter_is_a_source_failure():
    store = InMemoryStore()
    source = store.add_source(make_source(source_type=SourceType.RSS))
    service, _ = build(store, [])  # registry is empty

    summary = await service.collect_all()

    assert summary.sources_failed == 1
    assert summary.sources_ok == 0
    assert store.state.sources[source.id].error_count == 1
    assert "No adapter" in store.state.sources[source.id].last_error
    assert store.state.runs[0].status == RunStatus.ERROR


async def test_error_message_is_truncated_to_500_characters():
    store = InMemoryStore()
    source = store.add_source(make_source())
    adapter = FakeJobSource(fetch_error=SourceParseError("x" * 700))
    service, _ = build(store, [adapter])

    summary = await service.collect_all()

    assert len(summary.failures[0].error) == 500
    assert len(store.state.sources[source.id].last_error) == 500
    assert len(store.state.runs[0].error_message) == 500


async def test_inactive_sources_are_not_collected():
    store = InMemoryStore()
    store.add_source(make_source(active=False))
    adapter = FakeJobSource()
    service, _ = build(store, [adapter])

    summary = await service.collect_all()

    assert summary.sources_total == 0
    assert summary.sources_skipped == 0
    assert adapter.fetch_calls == []


# ----------------------------------------------------------------------
# Notifications
# ----------------------------------------------------------------------
async def test_notifications_are_sent_and_marked():
    store = InMemoryStore()
    source = store.add_source(make_source(name="Python channel"))
    seed_keywords(store)
    adapter = FakeJobSource(
        results=[
            FetchResult(
                items=[
                    raw("Python developer", external_id="1"),
                    raw("Python analyst", external_id="2"),
                ]
            )
        ]
    )
    notifier = FakeNotifier()
    service, _ = build(store, [adapter], notifier)

    summary = await service.collect_all()

    assert summary.notifications_sent == 2
    assert len(notifier.notifications) == 2
    notification = notifier.notifications[0]
    assert notification.source_name == "Python channel"
    assert notification.source_type == SourceType.TELEGRAM
    assert notification.job_type == JobType.VACANCY
    assert notification.job.id is not None
    assert all(job.is_notified for job in store.state.jobs.values())
    assert summary.sources_ok == 1


async def test_disabled_notifications_mark_jobs_without_sending():
    store = InMemoryStore()
    store.settings = AppSettings(notifications_enabled=False)
    store.add_source(make_source())
    seed_keywords(store)
    adapter = FakeJobSource(
        results=[FetchResult(items=[raw("Python developer", external_id="1")])]
    )
    notifier = FakeNotifier()
    service, _ = build(store, [adapter], notifier)

    summary = await service.collect_all()

    assert summary.notifications_sent == 0
    assert notifier.notifications == []
    assert all(job.is_notified for job in store.state.jobs.values())


async def test_missing_notifier_also_marks_jobs_as_notified():
    store = InMemoryStore()
    store.add_source(make_source())
    seed_keywords(store)
    adapter = FakeJobSource(
        results=[FetchResult(items=[raw("Python developer", external_id="1")])]
    )
    service, _ = build(store, [adapter], None)

    summary = await service.collect_all()

    assert summary.notifications_sent == 0
    assert all(job.is_notified for job in store.state.jobs.values())


async def test_notification_exception_does_not_fail_source_or_mark_job():
    store = InMemoryStore()
    source = store.add_source(make_source())
    seed_keywords(store)
    adapter = FakeJobSource(
        results=[FetchResult(items=[raw("Python developer", external_id="1")])]
    )
    notifier = FakeNotifier(error=RuntimeError("send failed"))
    service, _ = build(store, [adapter], notifier)

    summary = await service.collect_all()

    assert summary.sources_ok == 1
    assert summary.sources_failed == 0
    assert summary.failures == []
    assert summary.notifications_sent == 0
    assert store.state.runs[0].status == RunStatus.SUCCESS
    assert store.state.sources[source.id].last_error is None
    job = next(iter(store.state.jobs.values()))
    assert job.is_notified is False
    # The bounded retry at the end of the cycle tries once more.
    assert len(notifier.notifications) == 2


async def test_notifier_returning_false_leaves_job_unnotified():
    store = InMemoryStore()
    store.add_source(make_source())
    seed_keywords(store)
    adapter = FakeJobSource(
        results=[FetchResult(items=[raw("Python developer", external_id="1")])]
    )
    notifier = FakeNotifier(result=False)
    service, _ = build(store, [adapter], notifier)

    summary = await service.collect_all()

    assert summary.sources_ok == 1
    assert summary.notifications_sent == 0
    assert next(iter(store.state.jobs.values())).is_notified is False


# ----------------------------------------------------------------------
# Bounded retry
# ----------------------------------------------------------------------
def seed_unnotified_jobs(store: InMemoryStore, count: int, source_id: int = 1) -> list[Job]:
    jobs = []
    for index in range(1, count + 1):
        jobs.append(
            store.add_job(
                Job(
                    id=index,
                    source_id=source_id,
                    title=f"Old job {index}",
                    description="python",
                    content_hash=f"hash-{index}",
                    collected_at=utcnow(),
                )
            )
        )
    return jobs


async def test_unnotified_retry_is_bounded_to_twenty():
    store = InMemoryStore()
    store.add_source(make_source(source_id=1))
    seed_unnotified_jobs(store, 25)
    notifier = FakeNotifier()
    service, _ = build(store, [FakeJobSource()], notifier)

    summary = await service.collect_all()

    assert summary.sources_total == 1
    assert summary.notifications_sent == 20
    assert len(notifier.notifications) == 20
    notified = [job for job in store.state.jobs.values() if job.is_notified]
    remaining = [job for job in store.state.jobs.values() if not job.is_notified]
    assert len(notified) == 20
    assert len(remaining) == 5


async def test_unnotified_retry_is_skipped_when_notifications_are_disabled():
    store = InMemoryStore()
    store.settings = AppSettings(notifications_enabled=False)
    store.add_source(make_source(source_id=1))
    seed_unnotified_jobs(store, 3)
    notifier = FakeNotifier()
    service, _ = build(store, [FakeJobSource()], notifier)

    summary = await service.collect_all()

    assert summary.notifications_sent == 0
    assert notifier.notifications == []
    assert all(not job.is_notified for job in store.state.jobs.values())


async def test_unnotified_retry_suppresses_jobs_with_missing_source():
    store = InMemoryStore()
    seed_unnotified_jobs(store, 1, source_id=999)
    notifier = FakeNotifier()
    service, _ = build(store, [FakeJobSource()], notifier)

    summary = await service.collect_all()

    assert summary.notifications_sent == 0
    assert notifier.notifications == []
    assert next(iter(store.state.jobs.values())).is_notified is True


# ----------------------------------------------------------------------
# Concurrency
# ----------------------------------------------------------------------
async def test_concurrent_run_raises_busy_and_releases_the_lock():
    store = InMemoryStore()
    store.add_source(make_source())
    started = asyncio.Event()
    gate = asyncio.Event()

    async def fetch_impl(source, limit, call_index):
        started.set()
        await gate.wait()
        return FetchResult(items=[])

    adapter = FakeJobSource(fetch_impl=fetch_impl)
    service, _ = build(store, [adapter])

    task = asyncio.create_task(service.collect_all())
    await started.wait()
    assert service.is_running is True

    with pytest.raises(CollectionBusyError):
        await service.collect_all()

    gate.set()
    summary = await task
    assert summary.sources_ok == 1
    assert service.is_running is False

    # The lock is released, so another run is possible.
    second = await service.collect_all()
    assert second.sources_ok == 1
