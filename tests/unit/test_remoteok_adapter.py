"""Offline tests for the Remote OK adapter (httpx.MockTransport only)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import httpx
import pytest

from app.domain.entities import Source, SourceType
from app.domain.errors import (
    SourceParseError,
    SourceRateLimitError,
    SourceUnavailableError,
)
from app.infrastructure.sources.remoteok import RemoteOkSource

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
API_URL = "https://remoteok.com/api"
SAMPLE = (FIXTURES / "remoteok_sample.json").read_bytes()


def _source(cursor: str | None = None) -> Source:
    return Source(
        name="Remote OK",
        source_type=SourceType.REMOTEOK,
        identifier="remoteok",
        last_processed_id=cursor,
    )


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        headers={"User-Agent": "adapter-test/1.0"},
    )


def _fixture_handler(
    requests: list[httpx.Request] | None = None,
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        return httpx.Response(
            200,
            content=SAMPLE,
            headers={"Content-Type": "application/json"},
        )

    return handler


def _json_handler(payload: object) -> Callable[[httpx.Request], httpx.Response]:
    content = json.dumps(payload).encode("utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=content, headers={"Content-Type": "application/json"}
        )

    return handler


async def test_fetch_maps_full_response_and_skips_legal_notice() -> None:
    requests: list[httpx.Request] = []
    async with _client(_fixture_handler(requests)) as client:
        result = await RemoteOkSource(client).fetch(_source(), limit=50)

    assert len(requests) == 1
    assert requests[0].method == "GET"
    assert str(requests[0].url) == API_URL
    assert requests[0].headers["User-Agent"] == "adapter-test/1.0"

    assert [item.external_id for item in result.items] == [
        "1001",
        "1002",
        "1003",
        "1004",
        "1005",
    ]
    assert result.next_cursor == "1005"
    assert all(item.title != "" for item in result.items)
    assert all(item.description != "" for item in result.items)

    by_id = {item.external_id: item for item in result.items}
    first = by_id["1001"]
    assert first.title == "Python Backend Engineer"
    assert "<" not in first.description
    assert "Django" in first.description
    assert "Remote within Europe." in first.description
    assert first.url == (
        "https://remoteok.com/remote-jobs/remote-python-backend-engineer-northwind-1001"
    )
    assert first.published_at == datetime(2025, 11, 20, 8, 0, tzinfo=timezone.utc)
    assert first.published_at.tzinfo is not None
    assert first.raw["company"] == "Northwind Labs"
    assert first.raw["location"] == "Europe"
    assert first.raw["tags"] == ["python", "django", "postgresql"]
    assert "description" not in first.raw

    epoch_job = by_id["1002"]
    assert epoch_job.published_at == datetime(2025, 11, 22, 9, 15, tzinfo=timezone.utc)

    zulu_job = by_id["1003"]
    assert zulu_job.published_at == datetime(2025, 11, 24, 10, 30, tzinfo=timezone.utc)

    offset_job = by_id["1004"]
    assert offset_job.url == "https://acme.example/jobs/1004"
    assert offset_job.published_at == datetime(
        2025, 11, 26, 10, 0, tzinfo=timezone.utc
    )

    undated_job = by_id["1005"]
    assert undated_job.published_at is None

    assert result.warnings == []


async def test_initial_run_returns_newest_limit_in_ascending_order() -> None:
    async with _client(_fixture_handler()) as client:
        result = await RemoteOkSource(client).fetch(_source(), limit=2)

    assert [item.external_id for item in result.items] == ["1004", "1005"]
    assert result.next_cursor == "1005"


async def test_cursor_continuation_never_jumps_over_unreturned_jobs() -> None:
    requests: list[httpx.Request] = []
    source = _source("1002")

    async with _client(_fixture_handler(requests)) as client:
        adapter = RemoteOkSource(client)

        first = await adapter.fetch(source, limit=2)
        assert [item.external_id for item in first.items] == ["1003", "1004"]
        assert first.next_cursor == "1004"

        source.last_processed_id = first.next_cursor
        second = await adapter.fetch(source, limit=2)
        assert [item.external_id for item in second.items] == ["1005"]
        assert second.next_cursor == "1005"

        source.last_processed_id = second.next_cursor
        third = await adapter.fetch(source, limit=2)
        assert third.items == []
        assert third.next_cursor is None

    assert len(requests) == 3


async def test_invalid_cursor_performs_full_scan_with_warning() -> None:
    async with _client(_fixture_handler()) as client:
        result = await RemoteOkSource(client).fetch(_source("not-an-id"), limit=50)

    assert len(result.items) == 5
    assert result.next_cursor == "1005"
    assert any("Invalid Remote OK cursor" in warning for warning in result.warnings)


async def test_malformed_json_raises_parse_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{not valid json")

    async with _client(handler) as client:
        with pytest.raises(SourceParseError):
            await RemoteOkSource(client).fetch(_source())


async def test_non_list_payload_raises_parse_error() -> None:
    async with _client(_json_handler({"jobs": []})) as client:
        with pytest.raises(SourceParseError):
            await RemoteOkSource(client).fetch(_source())


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (429, SourceRateLimitError),
        (401, SourceUnavailableError),
        (403, SourceUnavailableError),
        (404, SourceUnavailableError),
        (500, SourceUnavailableError),
        (503, SourceUnavailableError),
    ],
)
async def test_http_errors_are_translated(
    status: int, expected: type[Exception]
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    async with _client(handler) as client:
        with pytest.raises(expected):
            await RemoteOkSource(client).fetch(_source())


async def test_network_error_is_translated() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    async with _client(handler) as client:
        with pytest.raises(SourceUnavailableError, match="connection refused"):
            await RemoteOkSource(client).fetch(_source())


async def test_malformed_entries_are_skipped_with_warnings() -> None:
    payload = [
        {"legal": "Legal notice"},
        "noise",
        {"id": 1},
        {"position": "Missing id"},
        {
            "id": "3",
            "position": "Bad date job",
            "description": "Text",
            "date": "yesterday",
        },
        {"id": "4", "position": "Valid job", "description": "Valid text"},
    ]

    async with _client(_json_handler(payload)) as client:
        result = await RemoteOkSource(client).fetch(_source(), limit=50)

    assert [item.external_id for item in result.items] == ["3", "4"]
    assert result.items[0].published_at is None
    assert result.next_cursor == "4"
    assert any("Skipped 3 malformed" in warning for warning in result.warnings)
    assert any("publication date" in warning for warning in result.warnings)


async def test_limit_is_clamped_to_supported_range() -> None:
    async with _client(_fixture_handler()) as client:
        adapter = RemoteOkSource(client)

        smallest = await adapter.fetch(_source(), limit=0)
        assert [item.external_id for item in smallest.items] == ["1005"]

        largest = await adapter.fetch(_source(), limit=9999)
        assert len(largest.items) == 5


async def test_validate_accepts_fixture_and_empty_api() -> None:
    async with _client(_fixture_handler()) as client:
        await RemoteOkSource(client).validate(_source())

    empty_payloads = [[], [{"legal": "No jobs right now"}]]
    for payload in empty_payloads:
        async with _client(_json_handler(payload)) as client:
            await RemoteOkSource(client).validate(_source())


async def test_validate_rejects_payload_without_usable_jobs() -> None:
    async with _client(_json_handler([{"foo": "bar"}])) as client:
        with pytest.raises(SourceParseError):
            await RemoteOkSource(client).validate(_source())


async def test_validate_propagates_transport_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429)

    async with _client(handler) as client:
        with pytest.raises(SourceRateLimitError):
            await RemoteOkSource(client).validate(_source())
