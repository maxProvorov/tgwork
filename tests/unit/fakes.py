"""Reusable in-memory fakes for application-layer unit tests.

Nothing here imports SQLAlchemy, aiogram, Telethon or httpx. A ``UnitOfWork``
gets a deep copy of the store on entry and only publishes it on ``commit``;
``__aexit__`` rolls back when the block raises. This mirrors the transactional
behaviour the application layer relies on (one transaction per source) and
makes rollback bugs visible in tests.

Failure injection: ``store.fail_next("jobs.add", RuntimeError(...))`` makes the
next call of that operation raise once. Supported keys include ``commit`` and
``<repository>.<method>`` (``sources.add``, ``jobs.add``,
``sources.record_failure``, ...).
"""

from __future__ import annotations

import copy
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Sequence

from app.domain.entities import (
    AppSettings,
    CollectionRun,
    Job,
    JobStatus,
    Keyword,
    KeywordGroup,
    Source,
    SourceType,
    ensure_utc,
    utcnow,
)
from app.domain.errors import (
    ConflictError,
    NotFoundError,
    SourceUnavailableError,
)
from app.domain.interfaces.notifier import JobNotification
from app.domain.interfaces.source import DialogInfo, FetchResult


def _type_value(source_type: SourceType | str) -> str:
    return source_type.value if isinstance(source_type, SourceType) else str(source_type)


_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


def _job_order(job: Job) -> tuple[datetime, int]:
    return (ensure_utc(job.collected_at) or _EPOCH, job.id or 0)


@dataclass
class _State:
    sources: dict[int, Source] = field(default_factory=dict)
    jobs: dict[int, Job] = field(default_factory=dict)
    groups: dict[int, KeywordGroup] = field(default_factory=dict)
    keywords: dict[int, Keyword] = field(default_factory=dict)
    group_sources: dict[int, list[int]] = field(default_factory=dict)
    runs: list[CollectionRun] = field(default_factory=list)
    settings: AppSettings | None = None
    next_ids: dict[str, int] = field(
        default_factory=lambda: {
            "source": 1,
            "job": 1,
            "group": 1,
            "keyword": 1,
            "run": 1,
        }
    )


class InMemoryStore:
    """Committed state shared by all units of work from one factory."""

    def __init__(self) -> None:
        self.state = _State()
        self.fail_once: dict[str, BaseException] = {}
        self.commit_count = 0
        self.rollback_count = 0
        self.uow_count = 0

    # -- failure injection -------------------------------------------------
    def fail_next(self, operation: str, error: BaseException) -> None:
        self.fail_once[operation] = error

    def maybe_fail(self, operation: str) -> None:
        error = self.fail_once.pop(operation, None)
        if error is not None:
            raise error

    # -- direct seeding (outside a transaction) ----------------------------
    @property
    def settings(self) -> AppSettings | None:
        return self.state.settings

    @settings.setter
    def settings(self, value: AppSettings | None) -> None:
        self.state.settings = copy.deepcopy(value)

    def _next_id(self, kind: str) -> int:
        value = self.state.next_ids[kind]
        self.state.next_ids[kind] = value + 1
        return value

    def _register_id(self, kind: str, value: int | None) -> None:
        if value is not None and value >= self.state.next_ids[kind]:
            self.state.next_ids[kind] = value + 1

    def add_source(self, source: Source) -> Source:
        duplicate = next(
            (
                item
                for item in self.state.sources.values()
                if _type_value(item.source_type) == _type_value(source.source_type)
                and item.identifier == source.identifier
            ),
            None,
        )
        if duplicate is not None:
            raise ConflictError(f"Source {source.identifier!r} already exists")
        if source.id is None:
            source.id = self._next_id("source")
        self._register_id("source", source.id)
        now = utcnow()
        source.created_at = source.created_at or now
        source.updated_at = source.updated_at or now
        self.state.sources[source.id] = copy.deepcopy(source)
        return source

    def add_group(
        self,
        group: KeywordGroup,
        *,
        source_ids: Sequence[int] | None = None,
    ) -> KeywordGroup:
        if group.id is None:
            group.id = self._next_id("group")
        self._register_id("group", group.id)
        now = utcnow()
        group.created_at = group.created_at or now
        group.updated_at = group.updated_at or now
        if source_ids is not None:
            group.source_ids = list(source_ids)
        self.state.group_sources[group.id] = list(group.source_ids)
        self.state.groups[group.id] = copy.deepcopy(group)
        return group

    def add_keyword(self, keyword: Keyword) -> Keyword:
        if keyword.group_id not in self.state.groups:
            raise NotFoundError(f"Keyword group {keyword.group_id} not found")
        if keyword.id is None:
            keyword.id = self._next_id("keyword")
        self._register_id("keyword", keyword.id)
        keyword.created_at = keyword.created_at or utcnow()
        self.state.keywords[keyword.id] = copy.deepcopy(keyword)
        return keyword

    def add_job(self, job: Job) -> Job:
        if job.id is None:
            job.id = self._next_id("job")
        self._register_id("job", job.id)
        now = utcnow()
        job.created_at = job.created_at or now
        job.collected_at = job.collected_at or now
        self.state.jobs[job.id] = copy.deepcopy(job)
        return job

    def add_run(self, run: CollectionRun) -> CollectionRun:
        if run.id is None:
            run.id = self._next_id("run")
        self._register_id("run", run.id)
        self.state.runs.append(copy.deepcopy(run))
        return run


class FakeUnitOfWorkFactory:
    """Callable factory returning a fresh transactional UnitOfWork."""

    def __init__(self, store: InMemoryStore) -> None:
        self.store = store
        self.created = 0

    def __call__(self) -> "FakeUnitOfWork":
        self.created += 1
        self.store.uow_count += 1
        return FakeUnitOfWork(self.store)


class FakeUnitOfWork:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store
        self._state = copy.deepcopy(store.state)
        self._committed = False
        self.rolled_back = False
        self.sources = InMemorySourceRepository(self._state, store)
        self.jobs = InMemoryJobRepository(self._state, store)
        self.keywords = InMemoryKeywordRepository(self._state, store)
        self.settings = InMemorySettingsRepository(self._state, store)
        self.runs = InMemoryCollectionRunRepository(self._state, store)

    async def __aenter__(self) -> "FakeUnitOfWork":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        if exc_type is not None:
            await self.rollback()
        elif not self._committed:
            # Changes without an explicit commit are discarded, like a real
            # session that is closed without committing.
            await self.rollback()

    async def commit(self) -> None:
        self._store.maybe_fail("commit")
        self._store.state = copy.deepcopy(self._state)
        self._store.commit_count += 1
        self._committed = True

    async def rollback(self) -> None:
        self.rolled_back = True
        self._store.rollback_count += 1


class _RepositoryBase:
    def __init__(self, state: _State, store: InMemoryStore | None) -> None:
        self._state = state
        self._store = store

    def _fail(self, operation: str) -> None:
        if self._store is not None:
            self._store.maybe_fail(operation)

    def _next_id(self, kind: str) -> int:
        value = self._state.next_ids[kind]
        self._state.next_ids[kind] = value + 1
        return value


class InMemorySourceRepository(_RepositoryBase):
    async def add(self, source: Source) -> Source:
        self._fail("sources.add")
        existing = await self.get_by_identifier(source.source_type, source.identifier)
        if existing is not None:
            raise ConflictError(f"Source {source.identifier!r} already exists")
        if source.id is None:
            source.id = self._next_id("source")
        now = utcnow()
        source.created_at = source.created_at or now
        source.updated_at = source.updated_at or now
        self._state.sources[source.id] = copy.deepcopy(source)
        return source

    async def get(self, source_id: int) -> Source | None:
        source = self._state.sources.get(source_id)
        return copy.deepcopy(source) if source is not None else None

    async def get_by_identifier(
        self, source_type: SourceType, identifier: str
    ) -> Source | None:
        for source in self._state.sources.values():
            if (
                _type_value(source.source_type) == _type_value(source_type)
                and source.identifier == identifier
            ):
                return copy.deepcopy(source)
        return None

    async def list(self, *, active_only: bool = False) -> list[Source]:
        items = sorted(self._state.sources.values(), key=lambda item: item.id or 0)
        return [
            copy.deepcopy(item)
            for item in items
            if not active_only or item.is_active
        ]

    async def update(self, source: Source) -> Source:
        self._fail("sources.update")
        if source.id is None or source.id not in self._state.sources:
            raise NotFoundError(f"Source {source.id} not found")
        self._state.sources[source.id] = copy.deepcopy(source)
        return copy.deepcopy(source)

    async def delete(self, source_id: int) -> None:
        self._fail("sources.delete")
        if source_id not in self._state.sources:
            raise NotFoundError(f"Source {source_id} not found")
        del self._state.sources[source_id]
        self._state.jobs = {
            job_id: job
            for job_id, job in self._state.jobs.items()
            if job.source_id != source_id
        }
        for group_id, ids in self._state.group_sources.items():
            self._state.group_sources[group_id] = [
                item for item in ids if item != source_id
            ]
            group = self._state.groups.get(group_id)
            if group is not None:
                group.source_ids = list(self._state.group_sources[group_id])

    async def save_progress(
        self,
        source_id: int,
        *,
        last_processed_id: str | None,
        checked_at: datetime,
    ) -> None:
        self._fail("sources.save_progress")
        source = self._state.sources.get(source_id)
        if source is None:
            raise NotFoundError(f"Source {source_id} not found")
        source.last_processed_id = last_processed_id
        source.last_checked_at = ensure_utc(checked_at)
        source.last_error = None
        source.error_count = 0

    async def record_failure(
        self, source_id: int, *, error: str, checked_at: datetime
    ) -> None:
        self._fail("sources.record_failure")
        source = self._state.sources.get(source_id)
        if source is None:
            raise NotFoundError(f"Source {source_id} not found")
        source.last_error = error[:500]
        source.error_count += 1
        source.last_checked_at = ensure_utc(checked_at)


class InMemoryJobRepository(_RepositoryBase):
    async def add(self, job: Job) -> Job | None:
        self._fail("jobs.add")
        for existing in self._state.jobs.values():
            if (
                job.external_id is not None
                and existing.source_id == job.source_id
                and existing.external_id == job.external_id
            ):
                return None
            if existing.content_hash == job.content_hash:
                return None
        if job.id is None:
            job.id = self._next_id("job")
        job.created_at = job.created_at or utcnow()
        if job.collected_at is None:
            job.collected_at = utcnow()
        self._state.jobs[job.id] = copy.deepcopy(job)
        return job

    async def exists(self, source_id: int, external_id: str) -> bool:
        return any(
            job.source_id == source_id and job.external_id == external_id
            for job in self._state.jobs.values()
        )

    async def exists_hash(self, content_hash: str) -> bool:
        return any(
            job.content_hash == content_hash for job in self._state.jobs.values()
        )

    async def get(self, job_id: int) -> Job | None:
        job = self._state.jobs.get(job_id)
        return copy.deepcopy(job) if job is not None else None

    async def list(
        self,
        *,
        status: JobStatus | None = None,
        source_id: int | None = None,
        limit: int = 10,
        offset: int = 0,
    ) -> list[Job]:
        self._fail("jobs.list")
        items = [
            job
            for job in self._state.jobs.values()
            if (status is None or job.status == status)
            and (source_id is None or job.source_id == source_id)
        ]
        items.sort(key=_job_order, reverse=True)
        return [copy.deepcopy(job) for job in items[offset : offset + limit]]

    async def count(
        self, *, status: JobStatus | None = None, source_id: int | None = None
    ) -> int:
        self._fail("jobs.count")
        return sum(
            1
            for job in self._state.jobs.values()
            if (status is None or job.status == status)
            and (source_id is None or job.source_id == source_id)
        )

    async def mark_status(self, job_id: int, status: JobStatus) -> None:
        self._fail("jobs.mark_status")
        job = self._state.jobs.get(job_id)
        if job is None:
            raise NotFoundError(f"Job {job_id} not found")
        job.status = status

    async def mark_notified(self, job_id: int) -> None:
        self._fail("jobs.mark_notified")
        job = self._state.jobs.get(job_id)
        if job is None:
            raise NotFoundError(f"Job {job_id} not found")
        job.is_notified = True

    async def list_unnotified(self, limit: int = 20) -> list[Job]:
        self._fail("jobs.list_unnotified")
        items = sorted(
            (
                job
                for job in self._state.jobs.values()
                if not job.is_notified
            ),
            key=lambda job: job.id or 0,
        )
        return [copy.deepcopy(job) for job in items[:limit]]

    async def delete_by_source(self, source_id: int) -> int:
        self._fail("jobs.delete_by_source")
        ids = [
            job_id
            for job_id, job in self._state.jobs.items()
            if job.source_id == source_id
        ]
        for job_id in ids:
            del self._state.jobs[job_id]
        return len(ids)


class InMemoryKeywordRepository(_RepositoryBase):
    def _group_with_sources(self, group: KeywordGroup) -> KeywordGroup:
        result = copy.deepcopy(group)
        result.source_ids = list(self._state.group_sources.get(group.id or 0, []))
        return result

    async def add_group(self, group: KeywordGroup) -> KeywordGroup:
        self._fail("keywords.add_group")
        for existing in self._state.groups.values():
            if existing.name == group.name:
                raise ConflictError(f"Keyword group {group.name!r} already exists")
        if group.id is None:
            group.id = self._next_id("group")
        now = utcnow()
        group.created_at = group.created_at or now
        group.updated_at = group.updated_at or now
        self._state.groups[group.id] = copy.deepcopy(group)
        self._state.group_sources[group.id] = list(group.source_ids)
        return self._group_with_sources(group)

    async def get_group(self, group_id: int) -> KeywordGroup | None:
        group = self._state.groups.get(group_id)
        return self._group_with_sources(group) if group is not None else None

    async def list_groups(self, *, active_only: bool = False) -> list[KeywordGroup]:
        items = sorted(self._state.groups.values(), key=lambda item: item.id or 0)
        return [
            self._group_with_sources(group)
            for group in items
            if not active_only or group.is_active
        ]

    async def update_group(self, group: KeywordGroup) -> KeywordGroup:
        self._fail("keywords.update_group")
        if group.id is None or group.id not in self._state.groups:
            raise NotFoundError(f"Keyword group {group.id} not found")
        self._state.groups[group.id] = copy.deepcopy(group)
        self._state.group_sources[group.id] = list(group.source_ids)
        return self._group_with_sources(group)

    async def delete_group(self, group_id: int) -> None:
        self._fail("keywords.delete_group")
        if group_id not in self._state.groups:
            raise NotFoundError(f"Keyword group {group_id} not found")
        del self._state.groups[group_id]
        self._state.group_sources.pop(group_id, None)
        self._state.keywords = {
            keyword_id: keyword
            for keyword_id, keyword in self._state.keywords.items()
            if keyword.group_id != group_id
        }

    async def set_group_sources(
        self, group_id: int, source_ids: Sequence[int]
    ) -> None:
        self._fail("keywords.set_group_sources")
        group = self._state.groups.get(group_id)
        if group is None:
            raise NotFoundError(f"Keyword group {group_id} not found")
        cleaned = list(dict.fromkeys(source_ids))
        self._state.group_sources[group_id] = cleaned
        group.source_ids = cleaned
        group.updated_at = utcnow()

    async def add_keyword(self, keyword: Keyword) -> Keyword:
        self._fail("keywords.add_keyword")
        if keyword.group_id not in self._state.groups:
            raise NotFoundError(f"Keyword group {keyword.group_id} not found")
        for existing in self._state.keywords.values():
            if (
                existing.group_id == keyword.group_id
                and existing.value == keyword.value
                and existing.is_excluded == keyword.is_excluded
            ):
                raise ConflictError(f"Keyword {keyword.value!r} already exists")
        if keyword.id is None:
            keyword.id = self._next_id("keyword")
        keyword.created_at = keyword.created_at or utcnow()
        self._state.keywords[keyword.id] = copy.deepcopy(keyword)
        return copy.deepcopy(keyword)

    async def get_keyword(self, keyword_id: int) -> Keyword | None:
        keyword = self._state.keywords.get(keyword_id)
        return copy.deepcopy(keyword) if keyword is not None else None

    async def list_keywords(
        self, group_id: int, *, active_only: bool = False
    ) -> list[Keyword]:
        items = sorted(
            (
                keyword
                for keyword in self._state.keywords.values()
                if keyword.group_id == group_id
                and (not active_only or keyword.is_active)
            ),
            key=lambda keyword: keyword.id or 0,
        )
        return [copy.deepcopy(keyword) for keyword in items]

    async def update_keyword(self, keyword: Keyword) -> Keyword:
        self._fail("keywords.update_keyword")
        if keyword.id is None or keyword.id not in self._state.keywords:
            raise NotFoundError(f"Keyword {keyword.id} not found")
        self._state.keywords[keyword.id] = copy.deepcopy(keyword)
        return copy.deepcopy(keyword)

    async def delete_keyword(self, keyword_id: int) -> None:
        self._fail("keywords.delete_keyword")
        if keyword_id not in self._state.keywords:
            raise NotFoundError(f"Keyword {keyword_id} not found")
        del self._state.keywords[keyword_id]


class InMemorySettingsRepository(_RepositoryBase):
    async def get(self) -> AppSettings | None:
        self._fail("settings.get")
        return copy.deepcopy(self._state.settings)

    async def update(self, settings: AppSettings) -> AppSettings:
        self._fail("settings.update")
        self._state.settings = copy.deepcopy(settings)
        return copy.deepcopy(settings)


class InMemoryCollectionRunRepository(_RepositoryBase):
    async def add(self, run: CollectionRun) -> CollectionRun:
        self._fail("runs.add")
        if run.id is None:
            run.id = self._next_id("run")
        self._state.runs.append(copy.deepcopy(run))
        return run

    async def list_recent(
        self, *, limit: int = 10, source_id: int | None = None
    ) -> list[CollectionRun]:
        items = [
            run
            for run in self._state.runs
            if source_id is None or run.source_id == source_id
        ]
        items.sort(key=lambda run: (run.started_at, run.id or 0), reverse=True)
        return [copy.deepcopy(run) for run in items[:limit]]


# ----------------------------------------------------------------------
# Adapters / notifier / dialog provider
# ----------------------------------------------------------------------
class FakeJobSource:
    """Configurable ``JobSource``.

    ``results`` is indexed by call number and the last entry is reused, which
    keeps repeated runs deterministic. ``fetch_impl`` (sync or async) receives
    ``(source, limit, call_index)`` and can raise or return a result.
    """

    def __init__(
        self,
        source_type: SourceType = SourceType.TELEGRAM,
        display_name: str = "Fake source",
        results: Iterable[FetchResult] | None = None,
        *,
        fetch_impl: Callable[[Source, int, int], Any] | None = None,
        fetch_error: BaseException | None = None,
        validate_error: BaseException | None = None,
    ) -> None:
        self.source_type = source_type
        self.display_name = display_name
        self.results = list(results or [])
        self.fetch_impl = fetch_impl
        self.fetch_error = fetch_error
        self.validate_error = validate_error
        self.fetch_calls: list[tuple[Source, int]] = []
        self.validate_calls: list[Source] = []
        self.fetch_started = None
        self.fetch_gate = None

    async def fetch(self, source: Source, *, limit: int = 50) -> FetchResult:
        index = len(self.fetch_calls)
        self.fetch_calls.append((source, limit))
        if self.fetch_started is not None:
            self.fetch_started.set()
        if self.fetch_gate is not None:
            await self.fetch_gate.wait()
        if self.fetch_error is not None:
            raise self.fetch_error
        if self.fetch_impl is not None:
            outcome = self.fetch_impl(source, limit, index)
            if hasattr(outcome, "__await__"):
                return await outcome
            return outcome
        if not self.results:
            return FetchResult(items=[])
        return self.results[min(index, len(self.results) - 1)]

    async def validate(self, source: Source) -> None:
        self.validate_calls.append(source)
        if self.validate_error is not None:
            raise self.validate_error


class FakeSourceRegistry:
    def __init__(self, sources: Iterable[Any] = ()) -> None:
        self._sources: dict[str, Any] = {}
        for source in sources:
            self.register(source)

    def register(self, source: Any) -> None:
        self._sources[_type_value(source.source_type)] = source

    def get(self, source_type: SourceType | str) -> Any:
        key = _type_value(source_type)
        try:
            return self._sources[key]
        except KeyError as exc:
            raise SourceUnavailableError(
                f"No adapter registered for source type {key!r}"
            ) from exc

    def has(self, source_type: SourceType | str) -> bool:
        return _type_value(source_type) in self._sources

    @property
    def source_types(self) -> list[SourceType]:
        result: list[SourceType] = []
        for key in self._sources:
            try:
                result.append(SourceType(key))
            except ValueError:
                continue
        return result


class FakeNotifier:
    def __init__(
        self,
        *,
        result: bool = True,
        error: BaseException | None = None,
        responses: Iterable[bool] | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.responses: deque[bool] = deque(responses or ())
        self.notifications: list[JobNotification] = []
        self.texts: list[str] = []

    async def notify_job(self, notification: JobNotification) -> bool:
        self.notifications.append(notification)
        if self.error is not None:
            raise self.error
        if self.responses:
            return self.responses.popleft()
        return self.result

    async def notify_text(self, text: str) -> bool:
        self.texts.append(text)
        return True


def _dialog_key(value: str) -> str:
    text = (value or "").strip().lower()
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
            break
    return text.lstrip("@")


class FakeDialogProvider:
    def __init__(
        self,
        dialogs: Iterable[DialogInfo] = (),
        *,
        authorized: bool = True,
        me: Any = None,
        list_error: BaseException | None = None,
        resolve_error: BaseException | None = None,
        authorize_error: BaseException | None = None,
        me_error: BaseException | None = None,
    ) -> None:
        self.dialogs = list(dialogs)
        self.authorized = authorized
        self.me = me
        self.list_error = list_error
        self.resolve_error = resolve_error
        self.authorize_error = authorize_error
        self.me_error = me_error
        self.list_calls: list[tuple[int, str | None]] = []
        self.resolve_calls: list[str] = []

    async def list_dialogs(
        self, *, limit: int = 200, query: str | None = None
    ) -> list[DialogInfo]:
        self.list_calls.append((limit, query))
        if self.list_error is not None:
            raise self.list_error
        dialogs = self.dialogs
        if query:
            needle = query.casefold()
            dialogs = [
                dialog
                for dialog in dialogs
                if needle in dialog.title.casefold()
                or needle in dialog.identifier.casefold()
                or (dialog.username is not None and needle in dialog.username.casefold())
            ]
        return list(dialogs[:limit])

    async def resolve_dialog(self, identifier: str) -> DialogInfo:
        self.resolve_calls.append(identifier)
        if self.resolve_error is not None:
            raise self.resolve_error
        key = _dialog_key(identifier)
        for dialog in self.dialogs:
            candidates = {
                _dialog_key(dialog.identifier),
                _dialog_key(dialog.username or ""),
            }
            if key in candidates:
                return dialog
        raise SourceUnavailableError(f"Dialog {identifier!r} not found")

    async def is_authorized(self) -> bool:
        if self.authorize_error is not None:
            raise self.authorize_error
        return self.authorized

    async def get_me(self) -> Any:
        if self.me_error is not None:
            raise self.me_error
        return self.me


__all__ = [
    "FakeDialogProvider",
    "FakeJobSource",
    "FakeNotifier",
    "FakeSourceRegistry",
    "FakeUnitOfWork",
    "FakeUnitOfWorkFactory",
    "InMemoryCollectionRunRepository",
    "InMemoryJobRepository",
    "InMemoryKeywordRepository",
    "InMemorySettingsRepository",
    "InMemorySourceRepository",
    "InMemoryStore",
]
