"""Integration tests for the SQLAlchemy repositories and unit of work."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.domain.entities import (
    AppSettings,
    CollectionRun,
    Job,
    JobStatus,
    JobType,
    Keyword,
    KeywordGroup,
    MatchType,
    RunStatus,
    Source,
    SourceType,
    utcnow,
)
from app.domain.errors import ConflictError, NotFoundError
from app.domain.interfaces.repositories import UnitOfWork
from app.infrastructure.database import Database
from app.infrastructure.database.models import (
    AppSettingsModel,
    JobModel,
    KeywordGroupSourceModel,
    KeywordModel,
    SourceModel,
)

UTC = timezone.utc


async def _create_source(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
    **kwargs: Any,
) -> Source:
    async with uow_factory() as uow:
        source = await uow.sources.add(source_factory(**kwargs))
        await uow.commit()
    return source


async def _count_rows(database: Database, model: type[Any]) -> int:
    async with database.session_factory() as session:
        return int(
            await session.scalar(select(func.count()).select_from(model)) or 0
        )


# --- sources ------------------------------------------------------------
async def test_source_crud_and_unique_conflict(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
) -> None:
    async with uow_factory() as uow:
        source = await uow.sources.add(
            source_factory(
                name="RSS feed",
                source_type=SourceType.RSS,
                identifier="https://example.test/feed.xml",
                job_type=JobType.ORDER,
                config={"username": "jobs", "initial_limit": 10},
            )
        )
        await uow.commit()

    assert source.id is not None
    assert source.created_at is not None and source.created_at.tzinfo is not None
    assert source.updated_at is not None and source.updated_at.tzinfo is not None

    async with uow_factory() as uow:
        loaded = await uow.sources.get(source.id)
        assert loaded is not None
        assert loaded.name == "RSS feed"
        assert loaded.source_type is SourceType.RSS
        assert loaded.job_type is JobType.ORDER
        assert loaded.config == {"username": "jobs", "initial_limit": 10}
        assert loaded.error_count == 0

        by_identifier = await uow.sources.get_by_identifier(
            SourceType.RSS, "https://example.test/feed.xml"
        )
        assert by_identifier is not None and by_identifier.id == source.id
        assert await uow.sources.get_by_identifier(SourceType.RSS, "missing") is None

        with pytest.raises(ConflictError):
            await uow.sources.add(
                source_factory(identifier="https://example.test/feed.xml")
            )

    async with uow_factory() as uow:
        assert len(await uow.sources.list()) == 1

        updated = await uow.sources.update(
            Source(
                id=source.id,
                name="Renamed feed",
                source_type=SourceType.RSS,
                identifier="https://example.test/feed.xml",
                is_active=False,
            )
        )
        assert updated.name == "Renamed feed"
        assert updated.is_active is False
        await uow.commit()

    async with uow_factory() as uow:
        assert await uow.sources.list(active_only=True) == []
        assert len(await uow.sources.list(active_only=False)) == 1
        with pytest.raises(NotFoundError):
            await uow.sources.update(
                Source(id=9999, name="x", source_type=SourceType.RSS, identifier="x")
            )

    async with uow_factory() as uow:
        await uow.sources.delete(source.id)
        await uow.commit()
    async with uow_factory() as uow:
        assert await uow.sources.get(source.id) is None
        # Deleting a missing row is a no-op, not an error.
        await uow.sources.delete(source.id)
        await uow.commit()


async def test_source_progress_and_failure_counters(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
) -> None:
    source = await _create_source(uow_factory, source_factory)
    first = utcnow()
    second = first + timedelta(minutes=1)
    third = second + timedelta(minutes=1)
    fourth = third + timedelta(minutes=1)

    async with uow_factory() as uow:
        await uow.sources.record_failure(
            source.id, error="boom " * 200, checked_at=first
        )
        await uow.commit()

    async with uow_factory() as uow:
        loaded = await uow.sources.get(source.id)
        assert loaded is not None
        assert loaded.last_error is not None
        assert len(loaded.last_error) == 500
        assert loaded.error_count == 1
        assert loaded.last_checked_at == first

        await uow.sources.record_failure(
            source.id, error="second failure", checked_at=second
        )
        await uow.commit()

    async with uow_factory() as uow:
        loaded = await uow.sources.get(source.id)
        assert loaded is not None
        assert loaded.last_error == "second failure"
        assert loaded.error_count == 2

        await uow.sources.save_progress(
            source.id, last_processed_id="cursor-1", checked_at=third
        )
        await uow.commit()

    async with uow_factory() as uow:
        loaded = await uow.sources.get(source.id)
        assert loaded is not None
        assert loaded.last_processed_id == "cursor-1"
        assert loaded.last_error is None
        assert loaded.error_count == 0
        assert loaded.last_checked_at == third
        assert loaded.updated_at is not None

        await uow.sources.save_progress(
            source.id, last_processed_id=None, checked_at=fourth
        )
        await uow.commit()

    async with uow_factory() as uow:
        loaded = await uow.sources.get(source.id)
        assert loaded is not None
        assert loaded.last_processed_id is None
        assert loaded.last_checked_at == fourth

        # Progress updates for missing sources must not raise.
        await uow.sources.save_progress(
            9999, last_processed_id="x", checked_at=fourth
        )
        await uow.sources.record_failure(9999, error="x", checked_at=fourth)
        await uow.commit()


# --- jobs ---------------------------------------------------------------
async def test_job_deduplication_by_external_id(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
    job_factory: Callable[..., Job],
) -> None:
    source = await _create_source(uow_factory, source_factory)

    async with uow_factory() as uow:
        first = await uow.jobs.add(
            job_factory(source.id, external_id="message-1", title="First job")
        )
        assert first is not None and first.id is not None

        duplicate = await uow.jobs.add(
            job_factory(source.id, external_id="message-1", title="Different text")
        )
        assert duplicate is None
        assert await uow.jobs.exists(source.id, "message-1") is True
        assert await uow.jobs.exists(source.id, "message-2") is False
        await uow.commit()

    async with uow_factory() as uow:
        assert await uow.jobs.count() == 1
        assert await uow.jobs.count(source_id=source.id, status=JobStatus.NEW) == 1


async def test_job_deduplication_by_content_hash_across_sources(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
    job_factory: Callable[..., Job],
) -> None:
    first_source = await _create_source(uow_factory, source_factory)
    second_source = await _create_source(uow_factory, source_factory)

    async with uow_factory() as uow:
        first = await uow.jobs.add(
            job_factory(
                first_source.id,
                title="Same vacancy",
                description="Same description",
                url="https://example.test/jobs/same",
            )
        )
        assert first is not None

        duplicate = await uow.jobs.add(
            job_factory(
                second_source.id,
                title="Same vacancy",
                description="Same description",
                url="https://example.test/jobs/same",
                external_id="other-id",
            )
        )
        assert duplicate is None
        assert await uow.jobs.exists_hash(first.content_hash) is True
        await uow.commit()

    async with uow_factory() as uow:
        assert await uow.jobs.count() == 1


async def test_job_batch_duplicates_inside_one_uow(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
    job_factory: Callable[..., Job],
) -> None:
    source = await _create_source(uow_factory, source_factory)

    async with uow_factory() as uow:
        first = await uow.jobs.add(
            job_factory(source.id, external_id="same", title="One")
        )
        assert first is not None
        assert (
            await uow.jobs.add(
                job_factory(source.id, external_id="same", title="One")
            )
            is None
        )
        # Same content hash, different external id.
        assert (
            await uow.jobs.add(
                job_factory(source.id, external_id="different", title="One")
            )
            is None
        )
        second = await uow.jobs.add(
            job_factory(source.id, external_id="third", title="Two")
        )
        assert second is not None
        await uow.commit()

    async with uow_factory() as uow:
        assert await uow.jobs.count() == 2


async def test_job_add_handles_integrity_error_without_poisoning_uow(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
    job_factory: Callable[..., Job],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = await _create_source(uow_factory, source_factory)

    async with uow_factory() as uow:
        first = await uow.jobs.add(
            job_factory(source.id, external_id="dup", title="Original")
        )
        assert first is not None
        await uow.commit()

    async def always_false(*_args: Any, **_kwargs: Any) -> bool:
        return False

    async with uow_factory() as uow:
        # Simulate a race: the pre-check misses a row inserted concurrently.
        monkeypatch.setattr(uow.jobs, "exists", always_false)
        monkeypatch.setattr(uow.jobs, "exists_hash", always_false)

        duplicate = await uow.jobs.add(
            job_factory(source.id, external_id="dup", title="Original")
        )
        assert duplicate is None

        # The savepoint rollback must leave the session usable.
        fresh = await uow.jobs.add(
            job_factory(source.id, external_id="fresh", title="Fresh")
        )
        assert fresh is not None and fresh.id is not None
        await uow.commit()

    async with uow_factory() as uow:
        assert await uow.jobs.count() == 2


async def test_job_ordering_and_pagination(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
    job_factory: Callable[..., Job],
) -> None:
    source = await _create_source(uow_factory, source_factory)
    base = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    created: dict[str, Job] = {}

    async with uow_factory() as uow:
        created["old"] = await uow.jobs.add(
            job_factory(
                source.id, title="Old", collected_at=base, external_id="old"
            )
        )
        created["new"] = await uow.jobs.add(
            job_factory(
                source.id,
                title="New",
                collected_at=base + timedelta(hours=2),
                external_id="new",
            )
        )
        created["mid"] = await uow.jobs.add(
            job_factory(
                source.id,
                title="Mid",
                collected_at=base + timedelta(hours=1),
                external_id="mid",
            )
        )
        # Same timestamp as "new"; the higher id must come first.
        created["newest"] = await uow.jobs.add(
            job_factory(
                source.id,
                title="Newest",
                collected_at=base + timedelta(hours=2),
                external_id="newest",
            )
        )
        await uow.commit()

    async with uow_factory() as uow:
        ordered = await uow.jobs.list(limit=10)
        assert [job.title for job in ordered] == ["Newest", "New", "Mid", "Old"]

        page = await uow.jobs.list(limit=2, offset=2)
        assert [job.title for job in page] == ["Mid", "Old"]

        assert await uow.jobs.list(limit=0) == []
        assert await uow.jobs.list(source_id=9999) == []
        assert await uow.jobs.count() == 4
        assert await uow.jobs.count(source_id=source.id) == 4


async def test_job_status_and_notification_flags(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
    job_factory: Callable[..., Job],
) -> None:
    source = await _create_source(uow_factory, source_factory)
    base = datetime(2026, 2, 1, 9, 0, tzinfo=UTC)

    async with uow_factory() as uow:
        first = await uow.jobs.add(
            job_factory(
                source.id,
                title="First",
                collected_at=base,
                external_id="1",
            )
        )
        second = await uow.jobs.add(
            job_factory(
                source.id,
                title="Second",
                collected_at=base + timedelta(minutes=5),
                external_id="2",
            )
        )
        await uow.commit()

    assert first is not None and second is not None

    async with uow_factory() as uow:
        unnotified = await uow.jobs.list_unnotified()
        assert [job.title for job in unnotified] == ["First", "Second"]

        await uow.jobs.mark_notified(first.id)
        await uow.jobs.mark_status(second.id, JobStatus.VIEWED)
        await uow.commit()

    async with uow_factory() as uow:
        unnotified = await uow.jobs.list_unnotified()
        assert [job.title for job in unnotified] == ["Second"]
        viewed = await uow.jobs.list(status=JobStatus.VIEWED)
        assert [job.title for job in viewed] == ["Second"]

        loaded = await uow.jobs.get(second.id)
        assert loaded is not None and loaded.status is JobStatus.VIEWED
        assert loaded.is_notified is False

        # Missing ids are silent no-ops.
        await uow.jobs.mark_notified(9999)
        await uow.jobs.mark_status(9999, JobStatus.ARCHIVED)
        await uow.commit()


async def test_delete_jobs_by_source(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
    job_factory: Callable[..., Job],
) -> None:
    first_source = await _create_source(uow_factory, source_factory)
    second_source = await _create_source(uow_factory, source_factory)

    async with uow_factory() as uow:
        await uow.jobs.add(job_factory(first_source.id, external_id="a"))
        await uow.jobs.add(job_factory(first_source.id, external_id="b"))
        await uow.jobs.add(job_factory(second_source.id, external_id="c"))
        await uow.commit()

    async with uow_factory() as uow:
        deleted = await uow.jobs.delete_by_source(first_source.id)
        await uow.commit()

    assert deleted == 2
    async with uow_factory() as uow:
        assert await uow.jobs.count(source_id=first_source.id) == 0
        assert await uow.jobs.count(source_id=second_source.id) == 1


async def test_job_timestamps_are_aware_utc(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
    job_factory: Callable[..., Job],
) -> None:
    source = await _create_source(uow_factory, source_factory)
    local = datetime(2026, 3, 1, 15, 30, tzinfo=timezone(timedelta(hours=3)))

    async with uow_factory() as uow:
        job = await uow.jobs.add(
            job_factory(
                source.id,
                title="Tz job",
                collected_at=local,
                published_at=local,
                external_id="tz",
            )
        )
        await uow.commit()

    assert job is not None
    expected = local.astimezone(UTC)
    assert job.collected_at == expected
    assert job.published_at == expected
    assert job.collected_at is not None and job.collected_at.tzinfo == UTC

    async with uow_factory() as uow:
        loaded = await uow.jobs.get(job.id)
        assert loaded is not None
        assert loaded.collected_at == expected
        assert loaded.published_at == expected
        assert loaded.matched_keywords == []


# --- keyword groups -----------------------------------------------------
async def test_keyword_groups_keywords_and_scope(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
    group_factory: Callable[..., KeywordGroup],
    keyword_factory: Callable[..., Keyword],
) -> None:
    first_source = await _create_source(uow_factory, source_factory)
    second_source = await _create_source(uow_factory, source_factory)

    async with uow_factory() as uow:
        group = await uow.keywords.add_group(
            group_factory(
                name="Python",
                source_ids=[first_source.id, second_source.id],
            )
        )
        assert group.id is not None
        assert group.source_ids == sorted([first_source.id, second_source.id])

        with pytest.raises(ConflictError):
            await uow.keywords.add_group(group_factory(name="Python"))

        await uow.keywords.set_group_sources(
            group.id, [second_source.id, first_source.id, second_source.id]
        )
        await uow.keywords.set_group_sources(group.id, [first_source.id])
        await uow.commit()

    async with uow_factory() as uow:
        loaded = await uow.keywords.get_group(group.id)
        assert loaded is not None
        assert loaded.source_ids == [first_source.id]

        second_group = await uow.keywords.add_group(
            group_factory(name="All sources")
        )
        assert second_group.source_ids == []
        await uow.commit()

    async with uow_factory() as uow:
        groups = await uow.keywords.list_groups()
        assert [group.name for group in groups] == ["Python", "All sources"]
        assert groups[0].source_ids == [first_source.id]
        assert groups[1].source_ids == []

        await uow.keywords.set_group_sources(group.id, [])
        with pytest.raises(NotFoundError):
            await uow.keywords.set_group_sources(9999, [first_source.id])
        with pytest.raises(ConflictError):
            await uow.keywords.set_group_sources(group.id, [9999])
        await uow.commit()

    async with uow_factory() as uow:
        loaded = await uow.keywords.get_group(group.id)
        assert loaded is not None and loaded.source_ids == []

        first_keyword = await uow.keywords.add_keyword(
            keyword_factory(
                group.id, value="python", match_type=MatchType.WORD
            )
        )
        second_keyword = await uow.keywords.add_keyword(
            keyword_factory(group.id, value="django", match_type=MatchType.PHRASE)
        )
        excluded_keyword = await uow.keywords.add_keyword(
            keyword_factory(group.id, value="python", is_excluded=True)
        )
        assert first_keyword.id is not None
        assert excluded_keyword.id != first_keyword.id

        with pytest.raises(ConflictError):
            await uow.keywords.add_keyword(
                keyword_factory(group.id, value="python")
            )
        await uow.commit()

    async with uow_factory() as uow:
        keywords = await uow.keywords.list_keywords(group.id)
        assert [keyword.value for keyword in keywords] == [
            "python",
            "django",
            "python",
        ]
        assert keywords[0].is_excluded is False
        assert keywords[2].is_excluded is True

        keyword = await uow.keywords.get_keyword(second_keyword.id)
        assert keyword is not None and keyword.match_type is MatchType.PHRASE

        keyword.is_active = False
        keyword.match_type = MatchType.SUBSTRING
        updated = await uow.keywords.update_keyword(keyword)
        assert updated.is_active is False
        assert updated.match_type is MatchType.SUBSTRING
        await uow.commit()

    async with uow_factory() as uow:
        active = await uow.keywords.list_keywords(group.id, active_only=True)
        assert [keyword.value for keyword in active] == ["python", "python"]

        await uow.keywords.delete_keyword(first_keyword.id)
        await uow.commit()

    async with uow_factory() as uow:
        assert await uow.keywords.get_keyword(first_keyword.id) is None
        with pytest.raises(NotFoundError):
            await uow.keywords.add_keyword(
                keyword_factory(9999, value="orphan")
            )


async def test_keyword_group_update_and_cascade_delete(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
    group_factory: Callable[..., KeywordGroup],
    keyword_factory: Callable[..., Keyword],
    database: Database,
) -> None:
    source = await _create_source(uow_factory, source_factory)

    async with uow_factory() as uow:
        group = await uow.keywords.add_group(group_factory(name="Backend"))
        keyword = await uow.keywords.add_keyword(
            keyword_factory(group.id, value="fastapi")
        )
        await uow.keywords.set_group_sources(group.id, [source.id])
        await uow.commit()

    assert keyword.id is not None

    async with uow_factory() as uow:
        loaded = await uow.keywords.get_group(group.id)
        assert loaded is not None
        loaded.name = "Backend jobs"
        loaded.is_active = False
        updated = await uow.keywords.update_group(loaded)
        assert updated.name == "Backend jobs"
        assert updated.is_active is False
        assert updated.source_ids == [source.id]
        await uow.commit()

    async with uow_factory() as uow:
        assert await uow.keywords.list_groups(active_only=True) == []
        assert len(await uow.keywords.list_groups()) == 1
        with pytest.raises(NotFoundError):
            await uow.keywords.update_group(KeywordGroup(id=9999, name="missing"))

    async with uow_factory() as uow:
        await uow.keywords.delete_group(group.id)
        await uow.commit()

    assert await _count_rows(database, KeywordModel) == 0
    assert await _count_rows(database, KeywordGroupSourceModel) == 0
    assert await _count_rows(database, SourceModel) == 1

    async with uow_factory() as uow:
        assert await uow.keywords.get_group(group.id) is None
        await uow.keywords.delete_group(group.id)
        await uow.commit()


# --- settings -----------------------------------------------------------
async def test_settings_defaults_and_update(
    uow_factory: Callable[[], UnitOfWork],
) -> None:
    async with uow_factory() as uow:
        settings = await uow.settings.get()
        await uow.commit()

    assert settings.interval_minutes == 30
    assert settings.notifications_enabled is True
    assert settings.collection_enabled is True
    assert settings.notification_chat_id is None
    assert settings.updated_at is not None and settings.updated_at.tzinfo == UTC

    updated = AppSettings(
        interval_minutes=45,
        notifications_enabled=False,
        collection_enabled=False,
        notification_chat_id=123456789,
    )

    async with uow_factory() as uow:
        result = await uow.settings.update(updated)
        await uow.commit()

    assert result.interval_minutes == 45
    assert result.notifications_enabled is False
    assert result.collection_enabled is False
    assert result.notification_chat_id == 123456789

    async with uow_factory() as uow:
        loaded = await uow.settings.get()
        assert loaded.interval_minutes == 45
        assert loaded.notifications_enabled is False
        assert loaded.collection_enabled is False
        assert loaded.notification_chat_id == 123456789
        await uow.commit()


async def test_settings_singleton_is_created_once(
    uow_factory: Callable[[], UnitOfWork],
    database: Database,
) -> None:
    async with uow_factory() as uow:
        await uow.settings.get()
        await uow.settings.get()
        await uow.commit()

    async with database.session_factory() as session:
        ids = (await session.scalars(select(AppSettingsModel.id))).all()
    assert ids == [1]


# --- collection runs ----------------------------------------------------
async def test_collection_runs_list_and_filter(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
) -> None:
    first_source = await _create_source(uow_factory, source_factory)
    second_source = await _create_source(uow_factory, source_factory)
    base = datetime(2026, 4, 1, 8, 0, tzinfo=UTC)

    async with uow_factory() as uow:
        run_a = await uow.runs.add(
            CollectionRun(
                source_id=first_source.id,
                trigger="schedule",
                started_at=base,
                finished_at=base + timedelta(seconds=5),
                status=RunStatus.SUCCESS,
                items_fetched=10,
                items_new=4,
            )
        )
        run_b = await uow.runs.add(
            CollectionRun(
                source_id=second_source.id,
                trigger="manual",
                started_at=base + timedelta(minutes=1),
                status=RunStatus.ERROR,
                items_fetched=0,
                items_new=0,
                error_message="timeout",
            )
        )
        run_c = await uow.runs.add(
            CollectionRun(
                source_id=first_source.id,
                trigger="manual",
                started_at=base + timedelta(minutes=2),
                status=RunStatus.PARTIAL,
                items_fetched=3,
                items_new=1,
            )
        )
        assert run_a.id is not None
        assert run_b.id is not None
        assert run_c.id is not None
        await uow.commit()

    async with uow_factory() as uow:
        recent = await uow.runs.list_recent()
        assert [run.id for run in recent] == [run_c.id, run_b.id, run_a.id]

        only_first = await uow.runs.list_recent(source_id=first_source.id)
        assert [run.id for run in only_first] == [run_c.id, run_a.id]

        limited = await uow.runs.list_recent(limit=1)
        assert [run.id for run in limited] == [run_c.id]

        assert await uow.runs.list_recent(limit=0) == []
        assert await uow.runs.list_recent(source_id=9999) == []


async def test_collection_run_for_missing_source_is_rejected(
    uow_factory: Callable[[], UnitOfWork],
) -> None:
    async with uow_factory() as uow:
        with pytest.raises(ConflictError):
            await uow.runs.add(
                CollectionRun(
                    source_id=9999,
                    trigger="manual",
                    started_at=utcnow(),
                )
            )


# --- cascades and foreign keys -----------------------------------------
async def test_source_delete_cascades_jobs_runs_and_keyword_links(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
    job_factory: Callable[..., Job],
    group_factory: Callable[..., KeywordGroup],
    database: Database,
) -> None:
    source = await _create_source(uow_factory, source_factory)

    async with uow_factory() as uow:
        await uow.jobs.add(job_factory(source.id, external_id="cascade"))
        await uow.runs.add(
            CollectionRun(
                source_id=source.id,
                trigger="manual",
                started_at=utcnow(),
            )
        )
        group = await uow.keywords.add_group(group_factory(name="Cascade"))
        await uow.keywords.set_group_sources(group.id, [source.id])
        await uow.commit()

    assert await _count_rows(database, JobModel) == 1
    assert await _count_rows(database, KeywordGroupSourceModel) == 1

    async with uow_factory() as uow:
        await uow.sources.delete(source.id)
        await uow.commit()

    assert await _count_rows(database, JobModel) == 0
    assert await _count_rows(database, SourceModel) == 0
    assert await _count_rows(database, KeywordGroupSourceModel) == 0
    # The group itself is not owned by the source and must survive.
    async with uow_factory() as uow:
        assert await uow.keywords.get_group(group.id) is not None


async def test_foreign_key_enforcement_is_enabled(database: Database) -> None:
    async with database.session_factory() as session:
        session.add(
            JobModel(
                source_id=12345,
                title="Orphan",
                description="No source",
                content_hash="a" * 64,
                status="new",
                job_type="vacancy",
                matched_keywords=[],
                is_notified=False,
                collected_at=utcnow(),
                created_at=utcnow(),
            )
        )
        with pytest.raises(IntegrityError):
            await session.flush()


# --- unit of work -------------------------------------------------------
async def test_uow_lifecycle_commit_rollback_and_no_eager_transaction(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
) -> None:
    first = uow_factory()
    second = uow_factory()
    assert first is not second
    assert first.session.in_transaction() is False

    async with first:
        source = await first.sources.add(source_factory(name="Uncommitted"))
        assert source.id is not None  # repositories flush
        # No commit: closing the context must discard the row.
    async with uow_factory() as uow:
        assert await uow.sources.get(source.id) is None

    async with uow_factory() as uow:
        committed = await uow.sources.add(source_factory(name="Committed"))
        await uow.commit()

    async with uow_factory() as uow:
        assert await uow.sources.get(committed.id) is not None

    with pytest.raises(RuntimeError):
        async with uow_factory() as uow:
            await uow.sources.add(source_factory(name="Rolled back"))
            raise RuntimeError("boom")

    async with uow_factory() as uow:
        assert len(await uow.sources.list()) == 1


async def test_uow_explicit_rollback(
    uow_factory: Callable[[], UnitOfWork],
    source_factory: Callable[..., Source],
) -> None:
    async with uow_factory() as uow:
        await uow.sources.add(source_factory(name="Will rollback"))
        await uow.rollback()
        await uow.commit()

    async with uow_factory() as uow:
        assert await uow.sources.list() == []
