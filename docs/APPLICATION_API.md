# Application API contract

This file is the contract between the application/bot/scheduler subagents.
The final implementation must match these signatures. If a signature needs to
change, update this file and report the change to the orchestrator instead of
silently diverging.

Project root: `/home/max/projects/tgwork`
Python: `.venv/bin/python` (3.12). All application code is async.

## Domain foundation (already implemented, do not change without reporting)

* `app.domain.entities`: `Source`, `Job`, `KeywordGroup`, `Keyword`,
  `AppSettings`, `CollectionRun`, enums (`SourceType`, `JobType`, `JobStatus`,
  `MatchType`, `RunStatus`, `Trigger`), `utcnow`, `ensure_utc`.
* `app.domain.interfaces.repositories`: `SourceRepository`, `JobRepository`,
  `KeywordRepository`, `SettingsRepository`, `CollectionRunRepository`,
  `UnitOfWork`.
* `app.domain.interfaces.source`: `RawJob`, `FetchResult`, `JobSource`,
  `DialogInfo`, `DialogProvider`, `SourceRegistry`.
* `app.domain.interfaces.notifier`: `Notifier`, `JobNotification`.
* `app.domain.services`: `build_filter`, `KeywordFilter`, `compute_content_hash`,
  `make_title`, `normalize_text`, `strip_html`.
* `app.domain.errors`: `ValidationError`, `NotFoundError`, `ConflictError`,
  `SourceError`, `SourceAuthError`, `SourceRateLimitError`,
  `SourceUnavailableError`, `SourceParseError`, `CollectionBusyError`.
* `app.application.dto`: `CollectionSummary`, `SourceFailure`, `JobWithSource`,
  `SourceStatus`, `SourceStats`, `StatsOverview`, `TelegramAuthStatus`.
* `app.core.config.Settings`: env configuration. `get_settings()` returns the
  cached instance. `Settings()` can be constructed in tests without a bot token
  or Telegram credentials.
* `app.infrastructure.sources.registry.SourceRegistryImpl`:
  `SourceRegistryImpl([adapter, ...])`, `get(type)`, `has(type)`, `source_types`.

## Persistence (owned by subagent A)

`app/infrastructure/database/database.py`:

```python
class Database:
    def __init__(self, database_url: str) -> None: ...
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    def uow(self) -> UnitOfWork: ...              # returns a NEW UnitOfWork
    async def migrate(self) -> None: ...          # alembic upgrade head
    async def create_all(self) -> None: ...       # tests / bootstrap fallback
    async def dispose(self) -> None: ...
```

`app/infrastructure/database/models/base.py`: `Base`.
Table names: `sources`, `jobs`, `keyword_groups`, `keywords`,
`keyword_group_sources`, `app_settings`, `collection_runs`.
`app/infrastructure/database/uow.py`: `SqlAlchemyUnitOfWork` implementing the
protocol; repositories are available as `.sources`, `.jobs`, `.keywords`,
`.settings`, `.runs`; `commit()`/`rollback()`; `__aexit__` rolls back on
exception and closes the session.

`Database.migrate()` uses Alembic (`alembic.ini`, `alembic/`), with the URL
passed programmatically. The initial migration must create the full schema.
Tests must use a temporary SQLite file, never `data/aggregator.db`.
The Alembic CLI falls back to `Settings.resolved_database_url` when no URL is
passed, so `alembic upgrade head` honours `.env`/`DATABASE_URL`.

## Application use cases (owned by subagent D)

All constructors take `uow_factory: Callable[[], UnitOfWork]` unless stated.
All methods raise domain errors for invalid input / missing entities.

### `app/application/use_cases/collection.py`

```python
class CollectionService:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        registry: SourceRegistry,
        notifier: Notifier | None = None,
        *,
        limit_per_source: int = 50,
        logger: logging.Logger | None = None,
        pause_between_sources_seconds: float = 0.0,
    ) -> None: ...

    @property
    def is_running(self) -> bool: ...

    async def collect_all(self, trigger: str = "manual") -> CollectionSummary: ...
```

Behaviour is specified in ARCHITECTURE.md §8. Additional requirements:

* an `asyncio.Lock` guarantees one run at a time; a second call raises
  `CollectionBusyError`;
* `pause_between_sources_seconds` (container sets `COLLECTOR_PAUSE_SECONDS`,
  default 1 s) is awaited before every source after the first; tests use 0 so
  they never sleep;
* one `UnitOfWork` per source, commit after results + cursor + run record;
* fetch errors are isolated and recorded via `SourceRepository.record_failure`
  and a `CollectionRun` with `RunStatus.ERROR`; processing continues;
* `next_cursor` is persisted only when provided (not `None`); use the previous
  cursor otherwise; `save_progress` also updates `last_checked_at`;
* duplicate jobs (`JobRepository.add` returns `None`) are counted in
  `items_fetched` but not `items_new`;
* notifications are sent after commit, only for new jobs, only when
  `AppSettings.notifications_enabled` and a notifier exists; `is_notified` is
  then set (including when notifications are disabled, so old jobs are not
  delivered later);
* a failed notification must not fail the source; the job stays unnotified;
  bounded retry of unnotified jobs is allowed;
* `CollectionSummary.trigger` is the string passed in; timestamps are aware UTC;
* filter per source is built from all active groups + their active keywords,
  using `build_filter(groups, keywords, source_id=source.id)`.

### `app/application/use_cases/sources.py`

```python
class SourceService:
    def __init__(self, uow_factory, registry: SourceRegistry,
                 dialog_provider: DialogProvider | None = None) -> None: ...
    async def list_sources(self, *, active_only: bool = False) -> list[Source]: ...
    async def get_source(self, source_id: int) -> Source: ...
    async def source_statuses(self) -> list[SourceStatus]: ...
    async def add_telegram(self, identifier: str, *, name: str | None = None,
                           job_type: JobType = JobType.VACANCY) -> Source: ...
    async def add_dialog(self, dialog: DialogInfo, *,
                         job_type: JobType = JobType.VACANCY) -> Source: ...
    async def add_rss(self, url: str, *, name: str | None = None,
                      job_type: JobType = JobType.VACANCY) -> Source: ...
    async def add_remoteok(self, *, name: str = "Remote OK",
                           job_type: JobType = JobType.VACANCY) -> Source: ...
    async def toggle_source(self, source_id: int) -> Source: ...
    async def set_job_type(self, source_id: int, job_type: JobType) -> Source: ...
    async def set_scan_range(self, source_id: int, *, since: object | None,
                             until: object | None) -> Source: ...
    async def reset_context(self, source_id: int, *,
                            delete_jobs: bool = False) -> Source: ...
    async def delete_source(self, source_id: int) -> None: ...
    async def validate_source(self, source_id: int) -> None: ...
    async def list_dialogs(self, *, query: str | None = None,
                           limit: int = 200) -> list[DialogInfo]: ...
    async def telegram_auth_status(self) -> TelegramAuthStatus: ...
```

* duplicates raise `ConflictError` (same type+identifier);
* `add_telegram` resolves the identifier through the dialog provider, uses the
  canonical identifier/name, and stores `entity_id`, `dialog_type`, `username`
  in `Source.config`;
* `add_rss` validates `http(s)` URL and calls `adapter.validate` before insert;
* `add_remoteok` validates the API via `adapter.validate`;
* `set_scan_range` stores `scan_since`/`scan_until` ISO UTC values in
  `Source.config`, resets the cursor/last check/errors, and lets the next run
  re-read the window; `None` for both clears the window;
* `reset_context(delete_jobs=True)` deletes only that source's jobs and resets
  the cursor, allowing repeat notifications; the scan window is preserved;
* `validate_source` calls the adapter, clears the error on success, stores the
  error and re-raises on failure (truncated message);
* `list_dialogs` without a provider raises `ValidationError`; auth errors are
  translated to `SourceAuthError`;
* deleting a missing source raises `NotFoundError`.

### `app/application/use_cases/keywords.py`

```python
class KeywordService:
    def __init__(self, uow_factory) -> None: ...
    async def list_groups(self, *, active_only: bool = False) -> list[KeywordGroup]: ...
    async def get_group(self, group_id: int) -> KeywordGroup: ...
    async def create_group(self, name: str) -> KeywordGroup: ...
    async def rename_group(self, group_id: int, name: str) -> KeywordGroup: ...
    async def delete_group(self, group_id: int) -> None: ...
    async def toggle_group(self, group_id: int) -> KeywordGroup: ...
    async def add_keyword(self, group_id: int, value: str, *,
                          match_type: MatchType = MatchType.WORD,
                          is_excluded: bool = False) -> Keyword: ...
    async def list_keywords(self, group_id: int, *,
                            active_only: bool = False) -> list[Keyword]: ...
    async def delete_keyword(self, keyword_id: int) -> None: ...
    async def set_group_sources(self, group_id: int,
                                source_ids: Sequence[int]) -> None: ...
```

* names/values are stripped, 1..200 chars, otherwise `ValidationError`;
* duplicate group name → `ConflictError`; duplicate keyword in the same group
  with the same `is_excluded` → `ConflictError`;
* deleting a group requires `KeywordRepository.delete_group` (cascades words);
* source scoping is stored via `set_group_sources`; empty list = all sources.

### `app/application/use_cases/jobs.py`

```python
class JobService:
    def __init__(self, uow_factory) -> None: ...
    async def list_new(self, *, limit: int = 10, offset: int = 0) -> list[JobWithSource]: ...
    async def count_new(self) -> int: ...
    async def list_history(self, *, limit: int = 10, offset: int = 0) -> list[JobWithSource]: ...
    async def get(self, job_id: int) -> JobWithSource: ...
    async def mark_viewed(self, job_id: int) -> None: ...
    async def mark_archived(self, job_id: int) -> None: ...
```

* lists are ordered by `collected_at DESC` (repository contract);
* history = everything not `NEW`;
* `JobWithSource` carries the source name/type; missing source is `NotFoundError`.

### `app/application/use_cases/settings.py`

```python
class SettingsService:
    def __init__(self, uow_factory, *, default_interval_minutes: int = 30) -> None: ...
    async def get(self) -> AppSettings: ...
    async def set_interval(self, minutes: int) -> AppSettings: ...
    async def set_notifications(self, enabled: bool) -> AppSettings: ...
    async def set_collection(self, enabled: bool) -> AppSettings: ...
    async def set_notification_chat(self, chat_id: int | None) -> AppSettings: ...
```

### `app/application/use_cases/stats.py`

```python
class StatsService:
    def __init__(self, uow_factory) -> None: ...
    async def overview(self) -> StatsOverview: ...
    async def recent_runs(self, *, limit: int = 10) -> list[CollectionRun]: ...
```

## Bot layer (owned by subagent E)

`app/bot/services.py`:

```python
@dataclass
class BotServices:
    env: Settings
    sources: SourceService
    keywords: KeywordService
    jobs: JobService
    app_settings: SettingsService
    stats: StatsService
    collection: CollectionService
    scheduler: "CollectionScheduler"
    notifier: "BotNotifier"
    telegram: DialogProvider | None = None
```

`app/bot/notifier.py`:

```python
class BotNotifier:  # implements Notifier
    def __init__(self, bot: Bot, chat_id: int, *, max_description_chars: int = 700) -> None: ...
    async def notify_job(self, notification: JobNotification) -> bool: ...
    async def notify_text(self, text: str) -> bool: ...
```

`app/bot/app.py`:

```python
def create_bot_app(
    services: BotServices, *, bot: Bot | None = None
) -> tuple[Bot, Dispatcher]: ...
```

If `bot` is provided (the container creates it early to bind the notifier), it must be
reused, not replaced.

`app/bot/formatting.py`: `format_job_notification(notification, *,
max_description_chars=700) -> str`, `format_collection_summary(summary) -> str`.
Both return Telegram HTML; all user content is escaped.

Owner check: middleware compares `message.from_user.id` / `callback.from_user.id`
with `services.env.owner_user_id`; non-owner updates are ignored (optionally a
short refusal) and logged. No real bot token is needed in tests (use a dummy
token like `123456:TEST`); do not call Telegram.

## Scheduler / composition (owned by subagent F)

`app/core/scheduler.py`:

```python
class CollectionScheduler:
    def __init__(self, collection: CollectionService, app_settings: SettingsService, *,
                 default_interval_minutes: int = 30,
                 on_summary: Callable[[CollectionSummary], Awaitable[None]] | None = None,
                 logger: logging.Logger | None = None,
                 apscheduler: AsyncIOScheduler | None = None,
                 timezone: tzinfo | str | None = None) -> None: ...
    async def start(self) -> None: ...       # reads settings, schedules if enabled
    async def shutdown(self) -> None: ...
    async def pause(self) -> None: ...       # persists collection_enabled=False
    async def resume(self) -> None: ...      # persists True and schedules
    async def reschedule(self, minutes: int) -> None: ...
    async def run_now(self, trigger: str = "manual") -> CollectionSummary: ...
    @property
    def is_paused(self) -> bool: ...
    @property
    def next_run_time(self) -> datetime | None: ...
```

APScheduler job id `collect-jobs`, `max_instances=1`, `coalesce=True`,
`misfire_grace_time=300`, `replace_existing=True`; scheduled errors are logged
and never crash the loop.

`app/core/container.py`: `AppContainer` wiring Database, HTTP client, adapters,
services, bot, scheduler, notifier; `async def start()`, `async def stop()`.
`app/main.py`: async entrypoint with signal handling; uses
`create_bot_app`, `CollectionScheduler`, applies migrations, starts bot polling,
stops everything gracefully.

## Rules for all subagents

* Only create/edit files in your ownership list. Do not touch domain foundation,
  `ARCHITECTURE.md`, `docs/APPLICATION_API.md`, other subagents' folders, or
  `tests/conftest.py` (owned by subagent A).
* No real Telegram session, bot token, or network access in tests. Mock HTTP
  with `httpx.MockTransport`; mock Telethon with a fake client.
* Use `UTC` aware datetimes (`app.domain.entities.utcnow`, `ensure_utc`).
* Run only your own tests with `.venv/bin/python -m pytest <paths> -q`; do not
  run the whole suite (other modules may still be in progress).
* Report: files created/changed, tests run + result, any deviations or needed
  foundation changes. Do not silently change a contract.
