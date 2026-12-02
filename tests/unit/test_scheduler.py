"""Unit tests for :class:`CollectionScheduler`.

The real ``AsyncIOScheduler`` is used (no fake clock and no sleeping): tests
inspect the registered job, trigger and job options directly and invoke the job
callable when a run is needed.
"""

from __future__ import annotations

import copy
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import AsyncIterator

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.application.dto import CollectionSummary
from app.core.scheduler import JOB_ID, CollectionScheduler
from app.domain.entities import AppSettings, utcnow
from app.domain.errors import CollectionBusyError, ValidationError


class FakeSettingsService:
    """In-memory ``SettingsService`` with real interval validation."""

    def __init__(self, settings: AppSettings | None = None) -> None:
        self.settings = copy.deepcopy(settings or AppSettings())
        self.calls: list[tuple[str, object]] = []

    async def get(self) -> AppSettings:
        return copy.deepcopy(self.settings)

    async def set_interval(self, minutes: int) -> AppSettings:
        if (
            isinstance(minutes, bool)
            or not isinstance(minutes, int)
            or not 5 <= minutes <= 1440
        ):
            raise ValidationError("Interval must be an integer between 5 and 1440")
        self.settings.interval_minutes = minutes
        self.calls.append(("set_interval", minutes))
        return copy.deepcopy(self.settings)

    async def set_collection(self, enabled: bool) -> AppSettings:
        self.settings.collection_enabled = bool(enabled)
        self.calls.append(("set_collection", bool(enabled)))
        return copy.deepcopy(self.settings)


class FakeCollectionService:
    """Minimal stand-in for ``CollectionService``."""

    def __init__(self) -> None:
        self.is_running = False
        self.calls: list[str] = []
        self.error: BaseException | None = None
        self.summary = CollectionSummary(
            trigger="schedule",
            started_at=utcnow(),
            finished_at=utcnow(),
            items_new=1,
        )

    async def collect_all(self, trigger: str = "manual") -> CollectionSummary:
        self.calls.append(trigger)
        if self.error is not None:
            raise self.error
        self.summary.trigger = trigger
        return self.summary


def _make_scheduler(
    settings: AppSettings | None = None,
    *,
    callback=None,
) -> tuple[CollectionScheduler, FakeCollectionService, FakeSettingsService, AsyncIOScheduler]:
    collection = FakeCollectionService()
    app_settings = FakeSettingsService(settings)
    apscheduler = AsyncIOScheduler(timezone="UTC")
    scheduler = CollectionScheduler(
        collection,  # type: ignore[arg-type]
        app_settings,  # type: ignore[arg-type]
        default_interval_minutes=30,
        on_summary=callback,
        apscheduler=apscheduler,
    )
    return scheduler, collection, app_settings, apscheduler


@asynccontextmanager
async def _running(
    scheduler: CollectionScheduler,
) -> AsyncIterator[CollectionScheduler]:
    await scheduler.start()
    try:
        yield scheduler
    finally:
        await scheduler.shutdown()


# ----------------------------------------------------------------------
# start / job registration
# ----------------------------------------------------------------------
async def test_start_schedules_job_with_configured_interval():
    scheduler, collection, _, apscheduler = _make_scheduler(
        AppSettings(interval_minutes=15)
    )

    async with _running(scheduler):
        job = apscheduler.get_job(JOB_ID)
        assert job is not None
        assert job.id == JOB_ID
        assert isinstance(job.trigger, IntervalTrigger)
        assert job.trigger.interval == timedelta(minutes=15)
        assert job.max_instances == 1
        assert job.coalesce is True
        assert job.misfire_grace_time == 300
        assert job.func.__self__ is scheduler  # type: ignore[attr-defined]
        assert scheduler.is_paused is False
        assert scheduler.next_run_time is not None
        assert scheduler.next_run_time.tzinfo is not None
        # No immediate run, even though start() was just called.
        assert collection.calls == []


async def test_start_is_idempotent_and_keeps_one_job():
    scheduler, _, _, apscheduler = _make_scheduler()

    async with _running(scheduler):
        await scheduler.start()
        await scheduler.start()
        assert len([job for job in apscheduler.get_jobs() if job.id == JOB_ID]) == 1


async def test_start_replaces_existing_job_with_the_same_id():
    scheduler, _, _, apscheduler = _make_scheduler()

    async def placeholder() -> None:  # pragma: no cover - never executed
        return None

    apscheduler.add_job(placeholder, "interval", minutes=60, id=JOB_ID)
    async with _running(scheduler):
        jobs = [job for job in apscheduler.get_jobs() if job.id == JOB_ID]
        assert len(jobs) == 1
        assert jobs[0].func == scheduler._scheduled_run


async def test_start_when_collection_disabled_stays_paused():
    scheduler, _, app_settings, apscheduler = _make_scheduler(
        AppSettings(collection_enabled=False, interval_minutes=60)
    )

    async with _running(scheduler):
        assert scheduler.is_paused is True
        assert apscheduler.running is True
        assert apscheduler.get_job(JOB_ID) is None
        assert scheduler.next_run_time is None
        # start() must not overwrite the stored "disabled" flag.
        assert app_settings.calls == []


async def test_next_run_time_is_none_before_start():
    scheduler, _, _, _ = _make_scheduler()

    assert scheduler.next_run_time is None
    assert scheduler.is_paused is True


# ----------------------------------------------------------------------
# pause / resume / reschedule
# ----------------------------------------------------------------------
async def test_pause_persists_false_and_removes_job():
    scheduler, _, app_settings, apscheduler = _make_scheduler()

    async with _running(scheduler):
        await scheduler.pause()

        assert app_settings.settings.collection_enabled is False
        assert ("set_collection", False) in app_settings.calls
        assert apscheduler.get_job(JOB_ID) is None
        assert scheduler.is_paused is True
        assert apscheduler.running is True  # scheduler itself keeps running
        assert scheduler.next_run_time is None

        # Idempotent: a second pause changes nothing and does not raise.
        await scheduler.pause()
        assert apscheduler.get_job(JOB_ID) is None
        assert app_settings.settings.collection_enabled is False


async def test_resume_persists_true_and_readds_job_with_current_interval():
    scheduler, _, app_settings, apscheduler = _make_scheduler(
        AppSettings(interval_minutes=45)
    )

    async with _running(scheduler):
        await scheduler.pause()
        await scheduler.resume()

        job = apscheduler.get_job(JOB_ID)
        assert app_settings.settings.collection_enabled is True
        assert ("set_collection", True) in app_settings.calls
        assert job is not None
        assert isinstance(job.trigger, IntervalTrigger)
        assert job.trigger.interval == timedelta(minutes=45)
        assert scheduler.is_paused is False

        # Idempotent: still exactly one job.
        await scheduler.resume()
        assert len([item for item in apscheduler.get_jobs() if item.id == JOB_ID]) == 1


async def test_reschedule_persists_and_updates_job_without_running():
    scheduler, collection, app_settings, apscheduler = _make_scheduler()

    async with _running(scheduler):
        await scheduler.reschedule(20)

        assert app_settings.settings.interval_minutes == 20
        assert ("set_interval", 20) in app_settings.calls
        job = apscheduler.get_job(JOB_ID)
        assert job is not None
        assert isinstance(job.trigger, IntervalTrigger)
        assert job.trigger.interval == timedelta(minutes=20)
        assert collection.calls == []
        assert scheduler.is_paused is False


async def test_reschedule_while_paused_persists_but_adds_no_job():
    scheduler, _, app_settings, apscheduler = _make_scheduler()

    async with _running(scheduler):
        await scheduler.pause()
        await scheduler.reschedule(10)

        assert app_settings.settings.interval_minutes == 10
        assert apscheduler.get_job(JOB_ID) is None
        assert scheduler.is_paused is True


async def test_reschedule_rejects_invalid_interval_and_keeps_job():
    scheduler, _, _, apscheduler = _make_scheduler()

    async with _running(scheduler):
        with pytest.raises(ValidationError):
            await scheduler.reschedule(4)

        job = apscheduler.get_job(JOB_ID)
        assert job is not None
        assert isinstance(job.trigger, IntervalTrigger)
        assert job.trigger.interval == timedelta(minutes=30)


# ----------------------------------------------------------------------
# run_now / scheduled run
# ----------------------------------------------------------------------
async def test_run_now_delegates_to_collection_and_returns_summary():
    scheduler, collection, _, _ = _make_scheduler()

    result = await scheduler.run_now("manual")

    assert result is collection.summary
    assert collection.calls == ["manual"]

    await scheduler.run_now()
    assert collection.calls == ["manual", "manual"]


async def test_run_now_does_not_change_schedule_or_emit_summary():
    received: list[CollectionSummary] = []

    async def on_summary(summary: CollectionSummary) -> None:
        received.append(summary)

    scheduler, _, _, _ = _make_scheduler(callback=on_summary)

    async with _running(scheduler):
        before = scheduler.next_run_time
        summary = await scheduler.run_now("manual")
        after = scheduler.next_run_time

    assert isinstance(summary, CollectionSummary)
    assert before == after
    assert received == []


async def test_scheduled_job_calls_collection_with_schedule_trigger():
    received: list[CollectionSummary] = []

    async def on_summary(summary: CollectionSummary) -> None:
        received.append(summary)

    scheduler, collection, _, apscheduler = _make_scheduler(callback=on_summary)

    async with _running(scheduler):
        job = apscheduler.get_job(JOB_ID)
        assert job is not None
        await job.func()  # type: ignore[misc]

    assert collection.calls == ["schedule"]
    assert received == [collection.summary]
    assert received[0].trigger == "schedule"


async def test_scheduled_run_swallows_collection_exceptions(caplog):
    scheduler, collection, _, _ = _make_scheduler()
    collection.error = RuntimeError("boom")

    async with _running(scheduler):
        with caplog.at_level(logging.ERROR, logger="app.core.scheduler"):
            await scheduler._scheduled_run()

    assert collection.calls == ["schedule"]
    assert "ошиб" in caplog.text.lower()


async def test_scheduled_run_swallows_summary_callback_exceptions():
    async def broken_callback(summary: CollectionSummary) -> None:
        raise RuntimeError("notifier failed")

    scheduler, collection, _, _ = _make_scheduler(callback=broken_callback)

    async with _running(scheduler):
        # Must not raise into APScheduler.
        await scheduler._scheduled_run()

    assert collection.calls == ["schedule"]


async def test_scheduled_run_skips_busy_collection(caplog):
    scheduler, collection, _, _ = _make_scheduler()

    async with _running(scheduler):
        collection.is_running = True
        with caplog.at_level(logging.INFO, logger="app.core.scheduler"):
            await scheduler._scheduled_run()
        assert collection.calls == []

        collection.is_running = False
        collection.error = CollectionBusyError("already running")
        with caplog.at_level(logging.INFO, logger="app.core.scheduler"):
            await scheduler._scheduled_run()
        assert collection.calls == ["schedule"]

    assert "выполняется" in caplog.text.lower()


# ----------------------------------------------------------------------
# shutdown
# ----------------------------------------------------------------------
async def test_shutdown_removes_job_and_stops_scheduler():
    scheduler, _, _, apscheduler = _make_scheduler()

    await scheduler.start()
    await scheduler.shutdown()

    assert apscheduler.running is False
    assert apscheduler.get_job(JOB_ID) is None
    assert scheduler.next_run_time is None


async def test_shutdown_is_idempotent():
    scheduler, _, _, apscheduler = _make_scheduler()

    await scheduler.start()
    await scheduler.shutdown()
    await scheduler.shutdown()
    await scheduler.shutdown()

    assert apscheduler.running is False


async def test_shutdown_before_start_is_safe():
    scheduler, _, _, _ = _make_scheduler()

    await scheduler.shutdown()

    assert scheduler.next_run_time is None
