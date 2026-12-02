"""Collection orchestration use case.

The service implements the algorithm from ``ARCHITECTURE.md`` §8:

* only one run at a time (``asyncio.Lock``);
* active sources are processed sequentially, each in its own transaction;
* a failure of one source never stops the other ones;
* notifications are sent strictly after a successful commit;
* every successful source saves its cursor and a ``CollectionRun`` record,
  even when it returned no matching jobs.

``items_fetched`` is the number of raw items returned by the adapter (including
duplicates and items rejected by the keyword filter); ``items_new`` is the
number of jobs actually inserted. ``sources_skipped`` is always zero here
because inactive sources are simply not loaded; it exists in the summary for
the scheduler/bot display.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from app.application.dto import CollectionSummary, SourceFailure
from app.domain.entities import (
    AppSettings,
    CollectionRun,
    Job,
    Keyword,
    RunStatus,
    Source,
    Trigger,
    ensure_utc,
    utcnow,
)
from app.domain.errors import CollectionBusyError
from app.domain.interfaces import (
    JobNotification,
    Notifier,
    SourceRegistry,
    UnitOfWork,
)
from app.domain.services import (
    KeywordFilter,
    build_filter,
    compute_content_hash,
    make_title,
    scan_window_from_config,
)

_ERROR_LIMIT = 500
_RETRY_LIMIT = 20


@dataclass
class _SourceOutcome:
    fetched: int
    new: int
    notified: int


def _trigger_value(trigger: str | Trigger) -> str:
    value = getattr(trigger, "value", trigger)
    return str(value)


def _error_message(exc: BaseException) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    return text[:_ERROR_LIMIT]


class CollectionService:
    """Runs a collection cycle over all active sources."""

    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        registry: SourceRegistry,
        notifier: Notifier | None = None,
        *,
        limit_per_source: int = 50,
        logger: logging.Logger | None = None,
        pause_between_sources_seconds: float = 0.0,
    ) -> None:
        if limit_per_source < 1:
            raise ValueError("limit_per_source must be positive")
        if pause_between_sources_seconds < 0:
            raise ValueError("pause_between_sources_seconds must not be negative")
        self._uow_factory = uow_factory
        self._registry = registry
        self._notifier = notifier
        self._limit_per_source = limit_per_source
        self._logger = logger or logging.getLogger(__name__)
        self._pause_between_sources_seconds = pause_between_sources_seconds
        self._lock = asyncio.Lock()
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    async def collect_all(self, trigger: str = "manual") -> CollectionSummary:
        trigger_value = _trigger_value(trigger)
        # The flag is checked and set before the first ``await``, which makes
        # the guard atomic on a single event loop.  The lock is kept as a
        # second line of defence for code paths that call the internal methods.
        if self._running or self._lock.locked():
            raise CollectionBusyError("A collection run is already in progress")

        self._running = True
        try:
            async with self._lock:
                summary = CollectionSummary(
                    trigger=trigger_value,
                    started_at=utcnow(),
                    finished_at=utcnow(),
                )
                try:
                    async with self._uow_factory() as uow:
                        sources = await uow.sources.list(active_only=True)
                    summary.sources_total = len(sources)

                    for source in sources:
                        if (
                            summary.sources_ok + summary.sources_failed > 0
                            and self._pause_between_sources_seconds > 0
                        ):
                            # Be polite between sources (especially Telegram):
                            # a short pause avoids a burst of API calls when many
                            # sources are active.  The first source starts
                            # immediately.
                            await asyncio.sleep(
                                self._pause_between_sources_seconds
                            )
                        attempt_started_at = utcnow()
                        try:
                            outcome = await self._collect_source(source, trigger_value)
                        except Exception as exc:  # noqa: BLE001 - isolation is the point
                            message = _error_message(exc)
                            self._logger.exception(
                                "Source %s (%s) failed: %s",
                                source.name,
                                source.source_type,
                                message,
                            )
                            summary.sources_failed += 1
                            summary.failures.append(
                                SourceFailure(
                                    source_id=source.id or 0,
                                    source_name=source.name,
                                    error=message,
                                )
                            )
                            await self._record_failure(
                                source, trigger_value, message, attempt_started_at
                            )
                            continue

                        summary.sources_ok += 1
                        summary.items_fetched += outcome.fetched
                        summary.items_new += outcome.new
                        summary.notifications_sent += outcome.notified

                    summary.notifications_sent += await self._retry_unnotified()
                finally:
                    summary.finished_at = utcnow()

                return summary
        finally:
            self._running = False

    # ------------------------------------------------------------------
    # One source
    # ------------------------------------------------------------------
    async def _collect_source(self, source: Source, trigger: str) -> _SourceOutcome:
        started_at = utcnow()
        if source.id is None:
            raise ValueError("Source must be persisted before collection")

        adapter = self._registry.get(source.source_type)
        result = await adapter.fetch(source, limit=self._limit_per_source)
        items = list(result.items or [])
        collected_at = utcnow()
        new_jobs: list[Job] = []

        async with self._uow_factory() as uow:
            keyword_filter = await self._build_filter(uow, source.id)
            window = scan_window_from_config(source.config)
            for item in items:
                if not window.contains(item.published_at):
                    continue
                decision = keyword_filter.evaluate(item.title, item.description)
                if not decision.matched:
                    continue

                job = Job(
                    source_id=source.id,
                    title=(item.title or "").strip() or make_title(item.description),
                    description=item.description or "",
                    content_hash=compute_content_hash(
                        item.title, item.description, item.url
                    ),
                    external_id=item.external_id,
                    url=item.url,
                    published_at=ensure_utc(item.published_at),
                    collected_at=collected_at,
                    job_type=source.job_type,
                    matched_keywords=list(decision.matched_keywords),
                )
                stored = await uow.jobs.add(job)
                if stored is not None:
                    new_jobs.append(stored)

            cursor = (
                result.next_cursor
                if result.next_cursor is not None
                else source.last_processed_id
            )
            await uow.sources.save_progress(
                source.id,
                last_processed_id=cursor,
                checked_at=collected_at,
            )
            run = CollectionRun(
                source_id=source.id,
                trigger=trigger,
                started_at=started_at,
                finished_at=utcnow(),
                status=RunStatus.SUCCESS,
                items_fetched=len(items),
                items_new=len(new_jobs),
            )
            await uow.runs.add(run)
            await uow.commit()

        notified = await self._notify_new_jobs(source, new_jobs)
        return _SourceOutcome(fetched=len(items), new=len(new_jobs), notified=notified)

    async def _build_filter(
        self, uow: UnitOfWork, source_id: int
    ) -> KeywordFilter:
        groups = await uow.keywords.list_groups(active_only=True)
        keywords: list[Keyword] = []
        for group in groups:
            if group.id is None:
                continue
            keywords.extend(
                await uow.keywords.list_keywords(group.id, active_only=True)
            )
        return build_filter(groups, keywords, source_id=source_id)

    # ------------------------------------------------------------------
    # Notifications
    # ------------------------------------------------------------------
    async def _notify_new_jobs(self, source: Source, jobs: list[Job]) -> int:
        """Send notifications for freshly committed jobs.

        Settings are read and the notification flags are written in short
        transactions; no SQLite transaction is kept open while a network call
        to Telegram is in flight. When notifications are disabled (or no
        notifier is configured) the jobs are still marked as notified: collected
        offers must not be delivered retroactively once the setting is enabled.
        """
        if not jobs:
            return 0

        notifier = self._notifier
        try:
            async with self._uow_factory() as uow:
                settings = await uow.settings.get() or AppSettings()
        except Exception:  # noqa: BLE001 - notification bookkeeping is best effort
            self._logger.exception(
                "Could not read notification settings for source %s", source.name
            )
            return 0

        enabled = bool(settings.notifications_enabled) and notifier is not None
        notified_ids: list[int] = []
        sent = 0
        for job in jobs:
            if job.id is None:
                continue
            if enabled:
                if await self._send(job, source):
                    notified_ids.append(job.id)
                    sent += 1
                # A failed delivery stays unnotified for the bounded retry.
            else:
                notified_ids.append(job.id)

        if notified_ids:
            await self._mark_notified(notified_ids)
        return sent

    async def _retry_unnotified(self) -> int:
        """Deliver a bounded batch of jobs left unnotified by earlier runs."""
        notifier = self._notifier
        if notifier is None:
            return 0

        try:
            async with self._uow_factory() as uow:
                settings = await uow.settings.get() or AppSettings()
                if not settings.notifications_enabled:
                    return 0
                jobs = await uow.jobs.list_unnotified(limit=_RETRY_LIMIT)
                sources = {
                    job.source_id: await uow.sources.get(job.source_id)
                    for job in jobs
                }
        except Exception:  # noqa: BLE001 - retry must never fail the cycle
            self._logger.exception("Could not load unnotified jobs")
            return 0

        sent = 0
        notified_ids: list[int] = []
        suppressed_ids: list[int] = []
        for job in jobs:
            if job.id is None:
                continue
            source = sources.get(job.source_id)
            if source is None:
                # The source was deleted; there is nothing to render. Suppress
                # the job so it does not block the retry batch forever.
                self._logger.warning(
                    "Suppressing notification for job %s: source %s is missing",
                    job.id,
                    job.source_id,
                )
                suppressed_ids.append(job.id)
                continue
            if await self._send(job, source):
                notified_ids.append(job.id)
                sent += 1

        to_mark = notified_ids + suppressed_ids
        if to_mark:
            await self._mark_notified(to_mark)
        return sent

    async def _mark_notified(self, job_ids: list[int]) -> None:
        # A transient SQLite lock must not turn one delivery into a duplicate
        # notification on the next cycle.  Retry briefly; the protocol remains
        # at-least-once (Telegram has no idempotency key), but the common
        # transient case is covered.
        for attempt in range(3):
            try:
                async with self._uow_factory() as uow:
                    for job_id in job_ids:
                        await uow.jobs.mark_notified(job_id)
                    await uow.commit()
                return
            except Exception:  # noqa: BLE001 - notification bookkeeping is best effort
                if attempt == 2:
                    self._logger.exception(
                        "Could not persist notification state for %s job(s)",
                        len(job_ids),
                    )
                    return
                await asyncio.sleep(0.1 * (attempt + 1))

    async def _send(self, job: Job, source: Source) -> bool:
        notifier = self._notifier
        if notifier is None:
            return False
        notification = JobNotification(
            job=job,
            source_name=source.name,
            source_type=source.source_type,
            job_type=job.job_type,
        )
        try:
            return bool(await notifier.notify_job(notification))
        except Exception:  # noqa: BLE001 - one failed notification is not fatal
            self._logger.exception(
                "Notification for job %s failed; it will be retried later", job.id
            )
            return False

    # ------------------------------------------------------------------
    # Failure bookkeeping
    # ------------------------------------------------------------------
    async def _record_failure(
        self,
        source: Source,
        trigger: str,
        message: str,
        started_at: datetime,
    ) -> None:
        """Persist the error state in a *separate* transaction.

        If this bookkeeping itself fails, the original source error is already
        reflected in the summary and the remaining sources still run.
        """
        try:
            async with self._uow_factory() as uow:
                if source.id is not None:
                    await uow.sources.record_failure(
                        source.id, error=message, checked_at=utcnow()
                    )
                    await uow.runs.add(
                        CollectionRun(
                            source_id=source.id,
                            trigger=trigger,
                            started_at=started_at,
                            finished_at=utcnow(),
                            status=RunStatus.ERROR,
                            error_message=message,
                        )
                    )
                await uow.commit()
        except Exception:  # noqa: BLE001 - never mask the original error
            self._logger.exception(
                "Could not record failure state for source %s", source.name
            )
