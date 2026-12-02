"""Unit tests for SourceService using in-memory fakes."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.application.dto import TelegramAuthStatus
from app.application.use_cases.sources import REMOTEOK_API_URL, SourceService
from app.domain.entities import (
    CollectionRun,
    Job,
    JobType,
    RunStatus,
    Source,
    SourceType,
    utcnow,
)
from app.domain.errors import (
    ConflictError,
    NotFoundError,
    SourceAuthError,
    SourceUnavailableError,
    ValidationError,
)
from app.domain.interfaces.source import DialogInfo
from tests.unit.fakes import (
    FakeDialogProvider,
    FakeJobSource,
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
) -> Source:
    return Source(
        id=source_id,
        name=name,
        source_type=source_type,
        identifier=identifier,
        is_active=active,
    )


def build(
    store: InMemoryStore,
    adapters=(),
    provider: FakeDialogProvider | None = None,
) -> SourceService:
    factory = FakeUnitOfWorkFactory(store)
    registry = FakeSourceRegistry(adapters)
    return SourceService(factory, registry, provider)


DIALOG = DialogInfo(
    identifier="@python_jobs",
    title="Python Jobs",
    dialog_type="channel",
    entity_id=555,
    username="python_jobs",
)


# ----------------------------------------------------------------------
# Reading
# ----------------------------------------------------------------------
async def test_list_sources_and_active_only():
    store = InMemoryStore()
    store.add_source(make_source(source_id=1, identifier="@one", active=True))
    store.add_source(make_source(source_id=2, identifier="@two", active=False))
    service = build(store)

    all_sources = await service.list_sources()
    active = await service.list_sources(active_only=True)

    assert [source.id for source in all_sources] == [1, 2]
    assert [source.id for source in active] == [1]


async def test_get_source_returns_entity_or_raises():
    store = InMemoryStore()
    source = store.add_source(make_source())
    service = build(store)

    loaded = await service.get_source(source.id)
    assert loaded.identifier == source.identifier

    with pytest.raises(NotFoundError):
        await service.get_source(999)


async def test_source_statuses_include_last_run_and_job_count():
    store = InMemoryStore()
    first = store.add_source(make_source(source_id=1, identifier="@one"))
    second = store.add_source(make_source(source_id=2, identifier="@two"))
    older = store.add_run(
        CollectionRun(
            source_id=first.id,
            trigger="manual",
            started_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            status=RunStatus.SUCCESS,
        )
    )
    newer = store.add_run(
        CollectionRun(
            source_id=first.id,
            trigger="schedule",
            started_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
            status=RunStatus.ERROR,
        )
    )
    store.add_job(
        Job(
            source_id=first.id,
            title="One",
            description="",
            content_hash="hash-1",
            collected_at=utcnow(),
        )
    )
    store.add_job(
        Job(
            source_id=first.id,
            title="Two",
            description="",
            content_hash="hash-2",
            collected_at=utcnow(),
        )
    )
    service = build(store)

    statuses = await service.source_statuses()

    by_id = {status.source.id: status for status in statuses}
    assert by_id[first.id].job_count == 2
    assert by_id[first.id].last_run.id == newer.id
    assert by_id[second.id].job_count == 0
    assert by_id[second.id].last_run is None


# ----------------------------------------------------------------------
# Telegram sources
# ----------------------------------------------------------------------
async def test_add_telegram_resolves_and_stores_canonical_identity():
    store = InMemoryStore()
    provider = FakeDialogProvider([DIALOG])
    service = build(store, provider=provider)

    source = await service.add_telegram("python_jobs", job_type=JobType.ORDER)

    assert provider.resolve_calls == ["python_jobs"]
    assert source.source_type == SourceType.TELEGRAM
    assert source.identifier == "@python_jobs"
    assert source.name == "Python Jobs"
    assert source.job_type == JobType.ORDER
    assert source.config == {
        "entity_id": 555,
        "username": "python_jobs",
        "dialog_type": "channel",
    }
    stored = await service.get_source(source.id)
    assert stored.identifier == "@python_jobs"


async def test_add_telegram_accepts_explicit_name():
    store = InMemoryStore()
    service = build(store, provider=FakeDialogProvider([DIALOG]))

    source = await service.add_telegram("@python_jobs", name="  Custom  ")

    assert source.name == "Custom"


async def test_add_telegram_duplicate_raises_conflict():
    store = InMemoryStore()
    service = build(store, provider=FakeDialogProvider([DIALOG]))
    await service.add_telegram("python_jobs")

    with pytest.raises(ConflictError):
        await service.add_telegram("python_jobs")


async def test_add_telegram_without_provider_raises_validation_error():
    store = InMemoryStore()
    service = build(store)

    with pytest.raises(ValidationError):
        await service.add_telegram("@python_jobs")


async def test_add_telegram_wraps_unexpected_resolve_errors():
    store = InMemoryStore()
    provider = FakeDialogProvider([DIALOG], resolve_error=RuntimeError("boom"))
    service = build(store, provider=provider)

    with pytest.raises(SourceUnavailableError):
        await service.add_telegram("python_jobs")
    assert store.state.sources == {}


async def test_add_telegram_propagates_source_errors():
    store = InMemoryStore()
    provider = FakeDialogProvider([DIALOG], resolve_error=SourceAuthError("login"))
    service = build(store, provider=provider)

    with pytest.raises(SourceAuthError):
        await service.add_telegram("python_jobs")


async def test_add_telegram_propagates_validation_errors():
    store = InMemoryStore()
    provider = FakeDialogProvider(
        [DIALOG], resolve_error=ValidationError("private chats are unsupported")
    )
    service = build(store, provider=provider)

    with pytest.raises(ValidationError):
        await service.add_telegram("python_jobs")


async def test_add_dialog_creates_telegram_source():
    store = InMemoryStore()
    service = build(store, provider=FakeDialogProvider([DIALOG]))

    source = await service.add_dialog(DIALOG, job_type=JobType.VACANCY)

    assert source.identifier == "@python_jobs"
    assert source.name == "Python Jobs"
    assert source.config["entity_id"] == 555
    assert source.source_type == SourceType.TELEGRAM

    with pytest.raises(ConflictError):
        await service.add_dialog(DIALOG)


# ----------------------------------------------------------------------
# RSS / Remote OK
# ----------------------------------------------------------------------
async def test_add_rss_uses_host_as_default_name_and_validates():
    store = InMemoryStore()
    adapter = FakeJobSource(SourceType.RSS)
    service = build(store, [adapter])

    source = await service.add_rss(" https://Feeds.Example.COM/vacancies?q=python ")

    assert source.source_type == SourceType.RSS
    assert source.identifier == "https://Feeds.Example.COM/vacancies?q=python"
    assert source.name == "feeds.example.com"
    assert source.job_type == JobType.VACANCY
    assert len(adapter.validate_calls) == 1
    assert adapter.validate_calls[0].identifier == source.identifier


async def test_add_rss_accepts_custom_name():
    store = InMemoryStore()
    service = build(store, [FakeJobSource(SourceType.RSS)])

    source = await service.add_rss("https://example.com/feed", name="My feed")

    assert source.name == "My feed"


@pytest.mark.parametrize(
    "url",
    ["", "   ", "ftp://example.com/feed", "example.com/feed", "https:///feed"],
)
async def test_add_rss_rejects_non_http_urls(url: str):
    store = InMemoryStore()
    adapter = FakeJobSource(SourceType.RSS)
    service = build(store, [adapter])

    with pytest.raises(ValidationError):
        await service.add_rss(url)
    assert adapter.validate_calls == []
    assert store.state.sources == {}


async def test_add_rss_validation_failure_is_not_persisted():
    store = InMemoryStore()
    adapter = FakeJobSource(
        SourceType.RSS, validate_error=SourceUnavailableError("bad feed")
    )
    service = build(store, [adapter])

    with pytest.raises(SourceUnavailableError):
        await service.add_rss("https://example.com/feed")
    assert store.state.sources == {}


async def test_add_rss_duplicate_is_detected_before_validation():
    store = InMemoryStore()
    adapter = FakeJobSource(SourceType.RSS)
    service = build(store, [adapter])
    await service.add_rss("https://example.com/feed")

    with pytest.raises(ConflictError):
        await service.add_rss("https://example.com/feed")
    assert len(adapter.validate_calls) == 1


async def test_add_rss_translates_repository_conflict():
    store = InMemoryStore()
    service = build(store, [FakeJobSource(SourceType.RSS)])
    store.fail_next("sources.add", ConflictError("unique constraint"))

    with pytest.raises(ConflictError):
        await service.add_rss("https://example.com/feed")


async def test_add_remoteok_uses_official_api_identifier():
    store = InMemoryStore()
    adapter = FakeJobSource(SourceType.REMOTEOK)
    service = build(store, [adapter])

    source = await service.add_remoteok(name="Remote OK jobs", job_type=JobType.VACANCY)

    assert source.source_type == SourceType.REMOTEOK
    assert source.identifier == REMOTEOK_API_URL
    assert source.name == "Remote OK jobs"
    assert len(adapter.validate_calls) == 1

    with pytest.raises(ConflictError):
        await service.add_remoteok()


# ----------------------------------------------------------------------
# Toggle / delete
# ----------------------------------------------------------------------
async def test_toggle_source_flips_active_flag():
    store = InMemoryStore()
    source = store.add_source(make_source(active=True))
    service = build(store)

    disabled = await service.toggle_source(source.id)
    assert disabled.is_active is False
    assert store.state.sources[source.id].is_active is False

    enabled = await service.toggle_source(source.id)
    assert enabled.is_active is True

    with pytest.raises(NotFoundError):
        await service.toggle_source(999)


async def test_set_job_type_updates_source():
    store = InMemoryStore()
    source = store.add_source(make_source(active=True))
    service = build(store)

    updated = await service.set_job_type(source.id, JobType.ORDER)
    assert updated.job_type is JobType.ORDER
    assert store.state.sources[source.id].job_type is JobType.ORDER

    with pytest.raises(NotFoundError):
        await service.set_job_type(999, JobType.VACANCY)


async def test_set_scan_range_stores_window_and_resets_cursor():
    store = InMemoryStore()
    source = store.add_source(make_source(active=True))
    stored = store.state.sources[source.id]
    stored.last_processed_id = "100"
    stored.last_error = "old error"
    stored.error_count = 2
    stored.last_checked_at = utcnow()
    service = build(store)

    since = datetime(2026, 12, 1, tzinfo=timezone.utc)
    until = datetime(2026, 12, 2, 23, 59, 59, tzinfo=timezone.utc)
    updated = await service.set_scan_range(source.id, since=since, until=until)

    assert updated.last_processed_id is None
    assert updated.last_checked_at is None
    assert updated.last_error is None
    assert updated.error_count == 0
    assert updated.config["scan_since"] == since.isoformat()
    assert updated.config["scan_until"] == until.isoformat()
    assert store.state.sources[source.id].config == updated.config

    cleared = await service.set_scan_range(source.id, since=None, until=None)
    assert "scan_since" not in cleared.config
    assert "scan_until" not in cleared.config


async def test_set_scan_range_rejects_inverted_window():
    store = InMemoryStore()
    source = store.add_source(make_source(active=True))
    service = build(store)

    with pytest.raises(ValidationError):
        await service.set_scan_range(
            source.id,
            since=datetime(2026, 12, 2, tzinfo=timezone.utc),
            until=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )

    with pytest.raises(NotFoundError):
        await service.set_scan_range(
            999, since=None, until=None
        )


async def test_reset_context_clears_cursor_and_optionally_jobs():
    store = InMemoryStore()
    source = store.add_source(make_source(active=True))
    stored = store.state.sources[source.id]
    stored.last_processed_id = "42"
    stored.config = {"scan_since": "2026-12-01T00:00:00+00:00"}
    store.add_job(
        Job(
            source_id=source.id,
            title="Python developer",
            description="Remote role",
            content_hash="hash-1",
            external_id="1",
        )
    )
    service = build(store)

    updated = await service.reset_context(source.id, delete_jobs=False)
    assert updated.last_processed_id is None
    assert len(store.state.jobs) == 1
    assert updated.config["scan_since"] == "2026-12-01T00:00:00+00:00"

    await service.reset_context(source.id, delete_jobs=True)
    assert store.state.jobs == {}


async def test_delete_source_removes_it_and_raises_when_missing():
    store = InMemoryStore()
    source = store.add_source(make_source())
    service = build(store)

    await service.delete_source(source.id)
    assert store.state.sources == {}

    with pytest.raises(NotFoundError):
        await service.delete_source(source.id)


# ----------------------------------------------------------------------
# Validation
# ----------------------------------------------------------------------
async def test_validate_source_success_clears_error_and_keeps_cursor():
    store = InMemoryStore()
    source = store.add_source(make_source())
    stored = store.state.sources[source.id]
    stored.last_error = "old error"
    stored.error_count = 2
    stored.last_processed_id = "cursor-1"
    adapter = FakeJobSource(SourceType.TELEGRAM)
    service = build(store, [adapter])

    await service.validate_source(source.id)

    assert len(adapter.validate_calls) == 1
    row = store.state.sources[source.id]
    assert row.last_error is None
    assert row.error_count == 0
    assert row.last_processed_id == "cursor-1"
    assert row.last_checked_at is not None
    assert row.last_checked_at.tzinfo is not None


async def test_validate_source_failure_records_error_and_reraises():
    store = InMemoryStore()
    source = store.add_source(make_source())
    stored = store.state.sources[source.id]
    stored.error_count = 2
    stored.last_processed_id = "cursor-1"
    adapter = FakeJobSource(
        SourceType.TELEGRAM,
        validate_error=SourceUnavailableError("feed is broken"),
    )
    service = build(store, [adapter])

    with pytest.raises(SourceUnavailableError):
        await service.validate_source(source.id)

    row = store.state.sources[source.id]
    assert row.last_error == "feed is broken"
    assert row.error_count == 3
    assert row.last_processed_id == "cursor-1"
    assert row.last_checked_at is not None


async def test_validate_source_missing_raises_not_found():
    store = InMemoryStore()
    adapter = FakeJobSource()
    service = build(store, [adapter])

    with pytest.raises(NotFoundError):
        await service.validate_source(999)
    assert adapter.validate_calls == []


# ----------------------------------------------------------------------
# Dialogs and auth status
# ----------------------------------------------------------------------
async def test_list_dialogs_passes_query_and_limit():
    store = InMemoryStore()
    provider = FakeDialogProvider([DIALOG])
    service = build(store, provider=provider)

    dialogs = await service.list_dialogs(query="  python  ", limit=10)

    assert provider.list_calls == [(10, "python")]
    assert dialogs == [DIALOG]


async def test_list_dialogs_requires_provider():
    store = InMemoryStore()
    service = build(store)

    with pytest.raises(ValidationError):
        await service.list_dialogs()


async def test_list_dialogs_propagates_source_errors():
    store = InMemoryStore()
    provider = FakeDialogProvider(list_error=SourceAuthError("session expired"))
    service = build(store, provider=provider)

    with pytest.raises(SourceAuthError):
        await service.list_dialogs()


async def test_list_dialogs_wraps_unexpected_errors():
    store = InMemoryStore()
    provider = FakeDialogProvider(list_error=RuntimeError("boom"))
    service = build(store, provider=provider)

    with pytest.raises(SourceUnavailableError):
        await service.list_dialogs()


async def test_telegram_auth_status_without_provider():
    store = InMemoryStore()
    service = build(store)

    status = await service.telegram_auth_status()

    assert isinstance(status, TelegramAuthStatus)
    assert status.authorized is False
    assert status.error is not None


async def test_telegram_auth_status_reads_user_from_dict():
    store = InMemoryStore()
    provider = FakeDialogProvider(
        authorized=True,
        me={"id": 42, "first_name": "Max", "last_name": "Power", "username": "max"},
    )
    service = build(store, provider=provider)

    status = await service.telegram_auth_status()

    assert status.authorized is True
    assert status.user_id == 42
    assert status.user_name == "Max Power"
    assert status.error is None


async def test_telegram_auth_status_reads_user_from_object():
    class Me:
        id = 7
        first_name = None
        last_name = None
        username = "tester"

    store = InMemoryStore()
    provider = FakeDialogProvider(authorized=True, me=Me())
    service = build(store, provider=provider)

    status = await service.telegram_auth_status()

    assert status.authorized is True
    assert status.user_id == 7
    assert status.user_name == "tester"


async def test_telegram_auth_status_unauthorized():
    store = InMemoryStore()
    provider = FakeDialogProvider(authorized=False)
    service = build(store, provider=provider)

    status = await service.telegram_auth_status()

    assert status.authorized is False
    assert status.error is None


async def test_telegram_auth_status_catches_provider_errors():
    store = InMemoryStore()
    provider = FakeDialogProvider(authorize_error=RuntimeError("session lost"))
    service = build(store, provider=provider)

    status = await service.telegram_auth_status()

    assert status.authorized is False
    assert status.error == "session lost"


async def test_telegram_auth_status_reports_missing_capability():
    store = InMemoryStore()

    class ProviderWithoutAuth:
        pass

    factory = FakeUnitOfWorkFactory(store)
    service = SourceService(factory, FakeSourceRegistry(), ProviderWithoutAuth())

    status = await service.telegram_auth_status()

    assert status.authorized is False
    assert status.error is not None


async def test_telegram_auth_status_uses_get_me_without_is_authorized():
    store = InMemoryStore()

    class ProviderWithMe:
        async def get_me(self):
            return {"id": 5, "first_name": "Solo"}

    service = SourceService(FakeUnitOfWorkFactory(store), FakeSourceRegistry(), ProviderWithMe())

    status = await service.telegram_auth_status()

    assert status.authorized is True
    assert status.user_id == 5
    assert status.user_name == "Solo"
