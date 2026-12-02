"""Periodic collection with APScheduler.

The scheduler is deliberately thin: it owns the APScheduler instance, the
interval trigger and the persisted pause flag, while all collection logic
(locking, error isolation, notifications) lives in ``CollectionService``.

Design notes:

* one job with the stable id ``collect-jobs``; ``max_instances=1`` and
  ``coalesce=True`` prevent overlapping/stampeding runs at the jobstore level;
* the first run happens after the configured interval, never immediately, so a
  restart does not hammer every source;
* exceptions raised by the collection or by the summary callback are logged
  and never reach APScheduler's thread/event loop;
* ``pause()``/``resume()`` persist ``collection_enabled`` in ``app_settings``,
  matching what the bot displays.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, tzinfo
from typing import TYPE_CHECKING

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.schedulers.base import SchedulerNotRunningError

from app.domain.entities import ensure_utc
from app.domain.errors import CollectionBusyError

if TYPE_CHECKING:  # pragma: no cover - imports are for type checkers only
    from app.application.dto import CollectionSummary
    from app.application.use_cases import CollectionService, SettingsService

#: Stable APScheduler job id; the bot/tests may rely on it.
JOB_ID = "collect-jobs"

MIN_INTERVAL_MINUTES = 5
MAX_INTERVAL_MINUTES = 1440

#: A run that is late by more than this many seconds is considered missed.
MISFIRE_GRACE_SECONDS = 300


class CollectionScheduler:
    """Runs ``CollectionService.collect_all`` on an interval.

    ``app_settings`` is the application ``SettingsService`` (not the env
    ``Settings`` dataclass): the interval and the enabled flag are persisted in
    the database and shared with the bot.
    """

    def __init__(
        self,
        collection: "CollectionService",
        app_settings: "SettingsService",
        *,
        default_interval_minutes: int = 30,
        on_summary: Callable[["CollectionSummary"], Awaitable[None]] | None = None,
        logger: logging.Logger | None = None,
        apscheduler: AsyncIOScheduler | None = None,
        timezone: tzinfo | str | None = None,
    ) -> None:
        if (
            isinstance(default_interval_minutes, bool)
            or not isinstance(default_interval_minutes, int)
            or not MIN_INTERVAL_MINUTES
            <= default_interval_minutes
            <= MAX_INTERVAL_MINUTES
        ):
            raise ValueError(
                "default_interval_minutes must be an integer between "
                f"{MIN_INTERVAL_MINUTES} and {MAX_INTERVAL_MINUTES}"
            )

        self._collection = collection
        self._app_settings = app_settings
        self._default_interval_minutes = default_interval_minutes
        self._interval_minutes = default_interval_minutes
        self._on_summary = on_summary
        self._logger = logger or logging.getLogger(__name__)

        if apscheduler is not None:
            self._scheduler = apscheduler
        elif timezone is not None:
            self._scheduler = AsyncIOScheduler(timezone=timezone)
        else:
            self._scheduler = AsyncIOScheduler()

        self._paused = True
        self._started = False

    # ------------------------------------------------------------------
    # Public state
    # ------------------------------------------------------------------
    @property
    def is_paused(self) -> bool:
        """Whether scheduled collection is currently disabled."""

        return self._paused

    @property
    def interval_minutes(self) -> int:
        """Interval currently used by the job (also persisted)."""

        return self._interval_minutes

    @property
    def next_run_time(self) -> datetime | None:
        """Aware datetime of the next scheduled run, or ``None``."""

        if not self._scheduler.running:
            return None
        job = self._scheduler.get_job(JOB_ID)
        if job is None:
            return None
        value = getattr(job, "next_run_time", None)
        if not isinstance(value, datetime):
            return None
        return ensure_utc(value)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        """Start the scheduler and schedule collection when enabled.

        Idempotent.  The job is only added when ``collection_enabled`` is true;
        a disabled setting leaves the scheduler running but paused so the bot
        can still resume it later.
        """

        if self._started:
            return

        if not self._scheduler.running:
            self._scheduler.start()

        settings = await self._app_settings.get()
        self._interval_minutes = self._valid_interval(settings.interval_minutes)

        if settings.collection_enabled:
            self._paused = False
            self._add_job(self._interval_minutes)
            self._logger.info(
                "Планировщик сбора запущен: каждые %s мин.", self._interval_minutes
            )
        else:
            self._paused = True
            self._remove_job()
            self._logger.info(
                "Сбор отключён в настройках; планировщик остаётся на паузе."
            )

        self._started = True

    async def shutdown(self) -> None:
        """Remove the job and stop APScheduler.  Safe to call repeatedly."""

        self._remove_job()
        if self._scheduler.running:
            try:
                # Never wait for a long collection run during shutdown.
                self._scheduler.shutdown(wait=False)
            except SchedulerNotRunningError:  # pragma: no cover - defensive race
                pass
            else:
                # AsyncIOScheduler.shutdown() only *schedules* the real
                # shutdown on the event loop.  Yield until it has run so a
                # repeated call is a true no-op and next_run_time is None.
                for _ in range(5):
                    if not self._scheduler.running:
                        break
                    await asyncio.sleep(0)
        self._started = False
        self._logger.debug("Планировщик сбора остановлен.")

    # ------------------------------------------------------------------
    # Controls used by the bot
    # ------------------------------------------------------------------
    async def pause(self) -> None:
        """Persist ``collection_enabled=False`` and remove the job.

        The APScheduler instance keeps running; ``resume()`` re-creates the
        job.  Safe to call when already paused.
        """

        await self._app_settings.set_collection(False)
        self._paused = True
        self._remove_job()
        self._logger.info("Сбор приостановлен, задание планировщика удалено.")

    async def resume(self) -> None:
        """Persist ``collection_enabled=True`` and schedule the job again."""

        settings = await self._app_settings.set_collection(True)
        self._interval_minutes = self._valid_interval(settings.interval_minutes)
        self._paused = False
        self._add_job(self._interval_minutes)
        self._logger.info(
            "Сбор возобновлён: каждые %s мин.", self._interval_minutes
        )

    async def reschedule(self, minutes: int) -> None:
        """Validate and persist a new interval, updating the job in place.

        Does not start a collection run.  When collection is paused only the
        setting is stored; the job appears on ``resume()``.
        """

        settings = await self._app_settings.set_interval(minutes)
        self._interval_minutes = self._valid_interval(settings.interval_minutes)

        if self._paused:
            return

        if self._scheduler.get_job(JOB_ID) is None:
            self._add_job(self._interval_minutes)
        else:
            self._scheduler.reschedule_job(
                JOB_ID,
                trigger="interval",
                minutes=self._interval_minutes,
            )
        self._logger.info(
            "Интервал сбора изменён: каждые %s мин.", self._interval_minutes
        )

    async def run_now(self, trigger: str = "manual") -> "CollectionSummary":
        """Run one collection cycle immediately.

        The schedule is untouched, no summary callback is invoked and errors
        (including ``CollectionBusyError``) are propagated to the caller.
        """

        return await self._collection.collect_all(trigger=trigger)

    # ------------------------------------------------------------------
    # Scheduled execution
    # ------------------------------------------------------------------
    async def _scheduled_run(self) -> None:
        """Job body: run a collection cycle, never raising into APScheduler."""

        if self._paused:
            self._logger.debug("Плановый сбор пропущен: планировщик на паузе.")
            return

        if bool(getattr(self._collection, "is_running", False)):
            self._logger.info(
                "Плановый сбор пропущен: предыдущий сбор ещё выполняется."
            )
            return

        try:
            summary = await self._collection.collect_all(trigger="schedule")
        except CollectionBusyError:
            self._logger.info(
                "Плановый сбор пропущен: предыдущий сбор ещё выполняется."
            )
            return
        except asyncio.CancelledError:
            self._logger.info("Плановый сбор отменён при остановке приложения.")
            raise
        except Exception:  # noqa: BLE001 - the scheduler must survive any run
            self._logger.exception(
                "Плановый сбор завершился ошибкой; планировщик продолжает работу."
            )
            return

        await self._emit_summary(summary)

    async def _emit_summary(self, summary: "CollectionSummary") -> None:
        """Deliver the summary, swallowing callback failures."""

        if self._on_summary is None:
            return
        try:
            result = self._on_summary(summary)
            if inspect.isawaitable(result):
                await result
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a failed notification is not fatal
            self._logger.exception("Не удалось отправить сводку сбора.")

    # ------------------------------------------------------------------
    # APScheduler helpers
    # ------------------------------------------------------------------
    def _add_job(self, minutes: int) -> None:
        self._scheduler.add_job(
            self._scheduled_run,
            trigger="interval",
            minutes=minutes,
            id=JOB_ID,
            name=JOB_ID,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=MISFIRE_GRACE_SECONDS,
            replace_existing=True,
        )

    def _remove_job(self) -> None:
        try:
            self._scheduler.remove_job(JOB_ID)
        except JobLookupError:
            pass

    def _valid_interval(self, value: object) -> int:
        """Return a safe interval, falling back to the configured default."""

        if isinstance(value, bool):
            return self._default_interval_minutes
        try:
            minutes = int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return self._default_interval_minutes
        if MIN_INTERVAL_MINUTES <= minutes <= MAX_INTERVAL_MINUTES:
            return minutes
        return self._default_interval_minutes


__all__ = [
    "CollectionScheduler",
    "JOB_ID",
    "MAX_INTERVAL_MINUTES",
    "MIN_INTERVAL_MINUTES",
    "MISFIRE_GRACE_SECONDS",
]
