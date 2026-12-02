"""Unit tests for the Telethon job source adapter (fake client only)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.domain.entities import Source, SourceType
from app.domain.errors import (
    SourceAuthError,
    SourceRateLimitError,
    SourceUnavailableError,
)
from app.infrastructure.sources.telegram import adapter as adapter_module
from app.infrastructure.sources.telegram.account import TelegramAccount
from app.infrastructure.sources.telegram.adapter import TelegramJobSource
from tests.unit.telegram_fakes import (
    FakeClient,
    entity_map,
    make_channel,
    make_chat,
    make_message,
    make_settings,
    make_user,
)

CHANNEL_ID = 501


def make_source(
    identifier: str = "@jobs",
    *,
    config: dict | None = None,
    cursor: str | None = None,
) -> Source:
    return Source(
        name="Jobs chat",
        source_type=SourceType.TELEGRAM,
        identifier=identifier,
        config=(
            config
            if config is not None
            else {
                "entity_id": CHANNEL_ID,
                "username": "jobs",
                "dialog_type": "channel",
            }
        ),
        last_processed_id=cursor,
    )


def make_adapter(
    tmp_path,
    fake: FakeClient,
    *,
    initial_limit: int = 30,
    flood_sleep_threshold: int = 60,
) -> TelegramJobSource:
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )
    return TelegramJobSource(
        account,
        initial_limit=initial_limit,
        flood_sleep_threshold=flood_sleep_threshold,
    )


def make_jobs_fake(**kwargs) -> tuple[FakeClient, object]:
    channel = make_channel(CHANNEL_ID, "Jobs", username="jobs")
    fake = FakeClient(entities=entity_map(channel), **kwargs)
    return fake, channel


async def test_first_run_reads_newest_messages_and_reverses_them(tmp_path) -> None:
    fake, channel = make_jobs_fake(
        messages=[
            make_message(5, "Job five"),
            make_message(4, "Job four"),
            make_message(3, "Job three"),
        ]
    )
    adapter = make_adapter(tmp_path, fake, initial_limit=2)

    result = await adapter.fetch(make_source(), limit=50)

    assert [item.external_id for item in result.items] == ["4", "5"]
    assert result.next_cursor == "5"
    assert [item.description for item in result.items] == ["Job four", "Job five"]
    assert fake.get_messages_calls[0][0] is channel
    assert fake.get_messages_calls[0][1] == {"limit": 2}
    assert fake.iter_messages_calls == []
    assert result.items[0].url == "https://t.me/jobs/4"
    assert result.items[0].published_at is not None
    assert result.items[0].published_at.utcoffset() == timedelta(0)


async def test_cursor_run_uses_min_id_reverse_and_advances_cursor(tmp_path) -> None:
    fake, channel = make_jobs_fake(
        messages=[make_message(11, "Eleven"), make_message(12, "Twelve")]
    )
    fake.iter_messages_result = [
        make_message(11, "Eleven"),
        make_message(12, "Twelve"),
        make_message(13, "Thirteen"),
    ]
    adapter = make_adapter(tmp_path, fake, initial_limit=30)

    result = await adapter.fetch(make_source(cursor="10"), limit=25)

    assert [item.external_id for item in result.items] == ["11", "12", "13"]
    assert result.next_cursor == "13"
    assert fake.iter_messages_calls[0][0] is channel
    assert fake.iter_messages_calls[0][1] == {
        "min_id": 10,
        "reverse": True,
        "limit": 25,
    }
    assert fake.get_messages_calls == []


async def test_cursor_advances_even_when_messages_are_not_readable(tmp_path) -> None:
    fake, _ = make_jobs_fake()
    fake.iter_messages_result = [
        make_message(11, "", action=object()),
        make_message(12, "My own post", out=True),
        make_message(13, ""),
    ]
    adapter = make_adapter(tmp_path, fake)

    result = await adapter.fetch(make_source(cursor="10"))

    assert result.items == []
    assert result.next_cursor == "13"


async def test_readable_messages_are_returned_in_oldest_to_newest_order(tmp_path) -> None:
    fake, _ = make_jobs_fake()
    fake.iter_messages_result = [
        make_message(11, "Service", action=object()),
        make_message(12, "Outgoing", out=True),
        make_message(13, "Hiring Python developer"),
        make_message(14, "Hiring Go developer"),
    ]
    adapter = make_adapter(tmp_path, fake)

    result = await adapter.fetch(make_source(cursor="10"))

    assert [item.external_id for item in result.items] == ["13", "14"]
    assert [item.title for item in result.items] == [
        "Hiring Python developer",
        "Hiring Go developer",
    ]
    assert result.next_cursor == "14"


async def test_scan_since_starts_history_forward_and_filters_older(tmp_path) -> None:
    since = datetime(2026, 1, 2, 0, 0, tzinfo=timezone.utc)
    fake, _ = make_jobs_fake()
    fake.iter_messages_result = [
        make_message(10, "Too old", date=datetime(2026, 1, 1, 23, 0, tzinfo=timezone.utc)),
        make_message(11, "In range", date=datetime(2026, 1, 2, 9, 0, tzinfo=timezone.utc)),
    ]
    adapter = make_adapter(tmp_path, fake)
    source = make_source(
        config={
            "entity_id": CHANNEL_ID,
            "username": "jobs",
            "dialog_type": "channel",
            "scan_since": since.isoformat(),
        }
    )

    result = await adapter.fetch(source, limit=5)

    assert [item.external_id for item in result.items] == ["11"]
    assert result.next_cursor == "11"
    assert fake.iter_messages_calls[0][1] == {
        "offset_date": since,
        "reverse": True,
        "limit": 5,
    }
    assert fake.get_messages_calls == []


async def test_scan_until_filters_later_messages_and_advances_cursor(tmp_path) -> None:
    until = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
    fake, _ = make_jobs_fake()
    fake.iter_messages_result = [
        make_message(11, "Before", date=datetime(2026, 1, 2, 10, 0, tzinfo=timezone.utc)),
        make_message(12, "After", date=datetime(2026, 1, 2, 13, 0, tzinfo=timezone.utc)),
    ]
    adapter = make_adapter(tmp_path, fake)
    source = make_source(
        cursor="10",
        config={
            "entity_id": CHANNEL_ID,
            "username": "jobs",
            "dialog_type": "channel",
            "scan_until": until.isoformat(),
        },
    )

    result = await adapter.fetch(source, limit=10)

    assert [item.external_id for item in result.items] == ["11"]
    assert result.next_cursor == "12"
    assert fake.iter_messages_calls[0][1]["min_id"] == 10


async def test_scan_until_without_cursor_uses_offset_date(tmp_path) -> None:
    until = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
    fake, _ = make_jobs_fake(
        messages=[
            make_message(11, "Latest before", date=datetime(2026, 1, 2, 11, 0, tzinfo=timezone.utc)),
            make_message(10, "Older", date=datetime(2026, 1, 1, 11, 0, tzinfo=timezone.utc)),
        ]
    )
    adapter = make_adapter(tmp_path, fake, initial_limit=2)
    source = make_source(
        config={
            "entity_id": CHANNEL_ID,
            "username": "jobs",
            "dialog_type": "channel",
            "scan_until": until.isoformat(),
        }
    )

    result = await adapter.fetch(source, limit=10)

    assert [item.external_id for item in result.items] == ["10", "11"]
    assert result.next_cursor == "11"
    assert fake.get_messages_calls[0][1] == {
        "limit": 2,
        "offset_date": until,
    }


async def test_empty_result_has_no_next_cursor(tmp_path) -> None:
    fake, _ = make_jobs_fake(messages=[])
    adapter = make_adapter(tmp_path, fake)

    result = await adapter.fetch(make_source())

    assert result.items == []
    assert result.next_cursor is None
    assert fake.get_messages_calls[0][1] == {"limit": 30}


async def test_malformed_cursor_is_treated_as_first_run(tmp_path) -> None:
    fake, _ = make_jobs_fake(
        messages=[make_message(2, "Two"), make_message(1, "One")]
    )
    adapter = make_adapter(tmp_path, fake, initial_limit=10)

    result = await adapter.fetch(make_source(cursor="not-a-number"))

    assert result.next_cursor == "2"
    assert result.warnings
    assert fake.get_messages_calls[0][1] == {"limit": 10}
    assert fake.iter_messages_calls == []


async def test_zero_cursor_is_treated_as_first_run(tmp_path) -> None:
    fake, _ = make_jobs_fake(messages=[make_message(1, "One")])
    adapter = make_adapter(tmp_path, fake, initial_limit=10)

    result = await adapter.fetch(make_source(cursor="0"))

    assert result.next_cursor == "1"
    assert result.warnings
    assert fake.iter_messages_calls == []


async def test_flood_wait_below_threshold_is_retried(tmp_path, monkeypatch) -> None:
    fake, _ = make_jobs_fake()
    fake.iter_messages_result = [make_message(11, "Job")]
    fake.iter_floods = [3]
    adapter = make_adapter(tmp_path, fake, flood_sleep_threshold=5)

    sleeps: list[int] = []

    async def fake_sleep(seconds: int) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(adapter_module.asyncio, "sleep", fake_sleep)

    result = await adapter.fetch(make_source(cursor="10"), limit=10)

    assert sleeps == [3]
    assert len(fake.iter_messages_calls) == 2
    assert result.next_cursor == "11"
    assert [item.external_id for item in result.items] == ["11"]


async def test_flood_wait_above_threshold_raises_rate_limit(tmp_path, monkeypatch) -> None:
    fake, _ = make_jobs_fake()
    fake.iter_messages_result = [make_message(11, "Job")]
    fake.iter_floods = [11]
    adapter = make_adapter(tmp_path, fake, flood_sleep_threshold=5)

    sleeps: list[int] = []

    async def fake_sleep(seconds: int) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(adapter_module.asyncio, "sleep", fake_sleep)

    with pytest.raises(SourceRateLimitError) as excinfo:
        await adapter.fetch(make_source(cursor="10"), limit=10)

    assert "11" in str(excinfo.value)
    assert getattr(excinfo.value, "retry_after_seconds", None) == 11
    assert sleeps == []
    assert len(fake.iter_messages_calls) == 1


async def test_second_flood_wait_after_retry_raises_rate_limit(
    tmp_path, monkeypatch
) -> None:
    fake, _ = make_jobs_fake()
    fake.iter_messages_result = [make_message(11, "Job")]
    fake.iter_floods = [1, 99]
    adapter = make_adapter(tmp_path, fake, flood_sleep_threshold=5)

    sleeps: list[int] = []

    async def fake_sleep(seconds: int) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(adapter_module.asyncio, "sleep", fake_sleep)

    with pytest.raises(SourceRateLimitError) as excinfo:
        await adapter.fetch(make_source(cursor="10"), limit=10)

    assert sleeps == [1]
    assert "99" in str(excinfo.value)
    assert len(fake.iter_messages_calls) == 2


async def test_flood_wait_on_first_run_is_retried(tmp_path, monkeypatch) -> None:
    fake, _ = make_jobs_fake(messages=[make_message(1, "Job")])
    fake.get_messages_floods = [2]
    adapter = make_adapter(tmp_path, fake, flood_sleep_threshold=5)

    sleeps: list[int] = []

    async def fake_sleep(seconds: int) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(adapter_module.asyncio, "sleep", fake_sleep)

    result = await adapter.fetch(make_source(), limit=10)

    assert sleeps == [2]
    assert len(fake.get_messages_calls) == 2
    assert result.next_cursor == "1"


async def test_limit_is_clamped_to_one_and_two_hundred(tmp_path) -> None:
    fake, _ = make_jobs_fake()
    fake.iter_messages_result = []
    adapter = make_adapter(tmp_path, fake)

    await adapter.fetch(make_source(cursor="10"), limit=0)
    await adapter.fetch(make_source(cursor="10"), limit=999)

    assert [call[1]["limit"] for call in fake.iter_messages_calls] == [1, 200]


async def test_initial_limit_is_clamped(tmp_path) -> None:
    fake, _ = make_jobs_fake(messages=[make_message(1, "Job")])
    adapter = make_adapter(tmp_path, fake, initial_limit=999)

    await adapter.fetch(make_source())

    assert fake.get_messages_calls[0][1] == {"limit": 200}


async def test_private_channel_messages_get_tme_c_links(tmp_path) -> None:
    channel = make_channel(1234567890, "Private jobs")
    fake = FakeClient(
        entities=entity_map(channel),
        messages=[make_message(42, "Hiring Python developer")],
    )
    adapter = make_adapter(tmp_path, fake)
    source = make_source(
        "-1001234567890",
        config={"entity_id": 1234567890, "dialog_type": "supergroup"},
    )

    result = await adapter.fetch(source)

    assert result.items[0].url == "https://t.me/c/1234567890/42"


async def test_basic_group_messages_have_no_message_url(tmp_path) -> None:
    group = make_chat(777, "Basic group")
    fake = FakeClient(
        entities=entity_map(group),
        messages=[make_message(42, "Hiring Python developer")],
    )
    adapter = make_adapter(tmp_path, fake)
    source = make_source("777", config={"entity_id": 777, "dialog_type": "group"})

    result = await adapter.fetch(source)

    assert result.items[0].url is None


async def test_published_at_is_aware_utc_even_for_naive_dates(tmp_path) -> None:
    naive = datetime(2026, 3, 4, 10, 30)
    fake, _ = make_jobs_fake(messages=[make_message(1, "Job", date=naive)])
    adapter = make_adapter(tmp_path, fake)

    result = await adapter.fetch(make_source())

    published_at = result.items[0].published_at
    assert published_at is not None
    assert published_at.tzinfo == timezone.utc
    assert published_at == naive.replace(tzinfo=timezone.utc)


async def test_validate_requires_authorization(tmp_path) -> None:
    fake, _ = make_jobs_fake()
    fake.authorized = False
    adapter = make_adapter(tmp_path, fake)

    with pytest.raises(SourceAuthError, match="login_telegram"):
        await adapter.validate(make_source())


async def test_validate_resolves_the_entity(tmp_path) -> None:
    fake, channel = make_jobs_fake()
    adapter = make_adapter(tmp_path, fake)

    assert await adapter.validate(make_source()) is None
    assert fake.get_entity_calls == [CHANNEL_ID]


async def test_validate_reports_unresolvable_chat(tmp_path) -> None:
    fake = FakeClient(entities=entity_map(make_user(1, "Other")))
    adapter = make_adapter(tmp_path, fake)
    source = make_source("@missing", config={"entity_id": 999})

    with pytest.raises(SourceUnavailableError, match="Не удалось"):
        await adapter.validate(source)


async def test_resolution_error_does_not_read_messages(tmp_path) -> None:
    fake = FakeClient()
    adapter = make_adapter(tmp_path, fake)
    source = make_source("@missing", config={"entity_id": 999})

    with pytest.raises(SourceUnavailableError):
        await adapter.fetch(source)

    assert fake.get_messages_calls == []
    assert fake.iter_messages_calls == []


async def test_adapter_supports_a_minimal_account_double(tmp_path) -> None:
    channel = make_channel(CHANNEL_ID, "Jobs", username="jobs")
    fake = FakeClient(
        entities=entity_map(channel),
        messages=[make_message(1, "Hiring Python developer")],
    )

    class MinimalAccount:
        def __init__(self) -> None:
            self.client = fake
            self.entity = channel

        async def connect(self) -> None:
            self.client.connected = True

        async def is_authorized(self) -> bool:
            return True

        async def get_entity_for(self, source: Source) -> object:
            return self.entity

    adapter = TelegramJobSource(MinimalAccount(), initial_limit=10)

    result = await adapter.fetch(make_source())

    assert result.next_cursor == "1"
    assert [item.external_id for item in result.items] == ["1"]
