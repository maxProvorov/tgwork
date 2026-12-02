"""Offline tests for the RSS/Atom adapter (httpx.MockTransport only)."""

from __future__ import annotations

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
from app.domain.services.text import compute_content_hash
from app.infrastructure.sources.rss import RssSource

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
FEED_URL = "https://jobs.example.org/rss"
RSS_SAMPLE = (FIXTURES / "rss_sample.xml").read_bytes()
ATOM_SAMPLE = (FIXTURES / "atom_sample.xml").read_bytes()


def _source(url: str = FEED_URL, cursor: str | None = None) -> Source:
    return Source(
        name="Test feed",
        source_type=SourceType.RSS,
        identifier=url,
        last_processed_id=cursor,
    )


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        headers={"User-Agent": "adapter-test/1.0"},
    )


def _feed_handler(
    content: bytes,
    status: int = 200,
    requests: list[httpx.Request] | None = None,
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        return httpx.Response(
            status,
            content=content,
            headers={"Content-Type": "application/rss+xml; charset=utf-8"},
        )

    return handler


def _rss_document(items: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel>'
        "<title>Inline Fictional Feed</title>"
        "<link>https://jobs.example.org/</link>"
        "<description>Offline adapter test feed.</description>"
        f"{items}"
        "</channel></rss>"
    ).encode("utf-8")


async def test_rss_fixture_mapping_and_dates() -> None:
    requests: list[httpx.Request] = []
    async with _client(_feed_handler(RSS_SAMPLE, requests=requests)) as client:
        result = await RssSource(client).fetch(_source(), limit=50)

    assert len(requests) == 1
    assert requests[0].method == "GET"
    assert str(requests[0].url) == FEED_URL
    assert requests[0].headers["User-Agent"] == "adapter-test/1.0"

    assert [item.external_id for item in result.items] == [
        "rss-python-001",
        "https://jobs.example.org/jobs/rust-backend-engineer",
        "rss-data-003",
        "rss-frontend-004",
    ]
    assert result.next_cursor == "2025-11-27T09:45:00+00:00"
    assert result.warnings == []

    by_id = {item.external_id: item for item in result.items}

    python_job = by_id["rss-python-001"]
    assert python_job.title == "Senior Python Developer"
    assert "Design and ship Python services." in python_job.description
    assert "Remote in EU." in python_job.description
    assert "<" not in python_job.description
    assert python_job.url == "https://jobs.example.org/jobs/senior-python-developer"
    assert python_job.published_at == datetime(
        2025, 11, 24, 10, 0, tzinfo=timezone.utc
    )

    rust_job = by_id["https://jobs.example.org/jobs/rust-backend-engineer"]
    assert "Own a Rust ingestion pipeline." in rust_job.description
    assert "not displayed" not in rust_job.description
    assert rust_job.published_at == datetime(
        2025, 11, 25, 11, 30, tzinfo=timezone.utc
    )

    data_job = by_id["rss-data-003"]
    assert data_job.title == "Data Engineer (Remote)"
    assert data_job.published_at == datetime(
        2025, 11, 26, 8, 15, tzinfo=timezone.utc
    )

    frontend_job = by_id["rss-frontend-004"]
    assert frontend_job.title == "Frontend Developer"
    assert frontend_job.published_at == datetime(
        2025, 11, 27, 9, 45, tzinfo=timezone.utc
    )


async def test_atom_fixture_mapping_title_fallback_and_updated_date() -> None:
    async with _client(_feed_handler(ATOM_SAMPLE)) as client:
        result = await RssSource(client).fetch(_source(), limit=50)

    assert [item.external_id for item in result.items] == [
        "urn:uuid:atom-004",
        "urn:uuid:atom-001",
        "urn:uuid:atom-002",
    ]
    assert result.next_cursor == "2025-11-27T09:30:00+00:00"
    assert any("Skipped 1" in warning for warning in result.warnings)

    by_id = {item.external_id: item for item in result.items}

    fallback = by_id["urn:uuid:atom-004"]
    assert fallback.title == "QA Automation Engineer for a fictional product team."
    assert fallback.url == "https://atom.example.org/jobs/qa-automation"
    assert fallback.published_at == datetime(
        2025, 11, 24, 6, 0, tzinfo=timezone.utc
    )

    published_job = by_id["urn:uuid:atom-001"]
    assert published_job.published_at == datetime(
        2025, 11, 25, 8, 0, tzinfo=timezone.utc
    )
    assert "Operate Kubernetes and Go services" in published_job.description

    updated_job = by_id["urn:uuid:atom-002"]
    # 2025-11-27T10:30:00+01:00 must be normalised to UTC.
    assert updated_job.published_at == datetime(
        2025, 11, 27, 9, 30, tzinfo=timezone.utc
    )
    assert "Keep the platform observable" in updated_job.description


async def test_initial_run_returns_newest_limit_ascending() -> None:
    async with _client(_feed_handler(RSS_SAMPLE)) as client:
        result = await RssSource(client).fetch(_source(), limit=2)

    assert [item.external_id for item in result.items] == [
        "rss-data-003",
        "rss-frontend-004",
    ]
    assert result.next_cursor == "2025-11-27T09:45:00+00:00"


async def test_cursor_continuation_uses_oldest_new_first() -> None:
    source = _source(cursor="2025-11-25T11:30:00Z")

    async with _client(_feed_handler(RSS_SAMPLE)) as client:
        adapter = RssSource(client)

        first = await adapter.fetch(source, limit=1)
        assert [item.external_id for item in first.items] == ["rss-data-003"]
        assert first.next_cursor == "2025-11-26T08:15:00+00:00"

        source.last_processed_id = first.next_cursor
        second = await adapter.fetch(source, limit=5)
        # The entry at the cursor timestamp is re-emitted as overlap; the core
        # deduplicates it, while a newly appended same-timestamp entry is not
        # lost.
        assert [item.external_id for item in second.items] == [
            "rss-data-003",
            "rss-frontend-004",
        ]
        assert second.next_cursor == "2025-11-27T09:45:00+00:00"

        source.last_processed_id = second.next_cursor
        third = await adapter.fetch(source, limit=5)
        assert [item.external_id for item in third.items] == ["rss-frontend-004"]
        assert third.next_cursor == "2025-11-27T09:45:00+00:00"


async def test_cursor_does_not_skip_new_entry_with_same_timestamp() -> None:
    """A second job published in the same second must not be lost.

    RSS dates are often second- or even minute-resolution.  The adapter
    deliberately re-emits entries at the cursor timestamp; the core
    deduplicates the known one and stores the new one.
    """

    item_a = (
        "<item><title>First role</title>"
        "<link>https://jobs.example.org/first</link>"
        "<guid>first-1</guid>"
        "<pubDate>Mon, 01 Dec 2025 10:05:00 GMT</pubDate>"
        "<description>First description</description></item>"
    )
    item_b = (
        "<item><title>Second role</title>"
        "<link>https://jobs.example.org/second</link>"
        "<guid>second-2</guid>"
        "<pubDate>Mon, 01 Dec 2025 10:05:00 GMT</pubDate>"
        "<description>Second description</description></item>"
    )
    responses = [_rss_document(item_a), _rss_document(item_a + item_b)]
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            content=responses[min(len(requests) - 1, len(responses) - 1)],
            headers={"Content-Type": "application/rss+xml; charset=utf-8"},
        )

    source = _source()
    async with _client(handler) as client:
        adapter = RssSource(client)

        first = await adapter.fetch(source, limit=1)
        assert [item.external_id for item in first.items] == ["first-1"]
        assert first.next_cursor == "2025-12-01T10:05:00+00:00"

        source.last_processed_id = first.next_cursor
        second = await adapter.fetch(source, limit=1)
        # Both same-timestamp entries are returned; the core will skip the
        # duplicate "first-1" and notify for "second-2".
        assert [item.external_id for item in second.items] == ["first-1", "second-2"]
        assert second.next_cursor == "2025-12-01T10:05:00+00:00"


async def test_oversized_feed_is_rejected(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.infrastructure.sources.rss.adapter.MAX_FEED_BYTES", 10
    )
    async with _client(_feed_handler(RSS_SAMPLE)) as client:
        with pytest.raises(SourceParseError, match="too large"):
            await RssSource(client).fetch(_source())


async def test_invalid_cursor_performs_full_scan() -> None:
    async with _client(_feed_handler(RSS_SAMPLE)) as client:
        result = await RssSource(client).fetch(_source(cursor="yesterday"), limit=50)

    assert len(result.items) == 4
    assert result.next_cursor == "2025-11-27T09:45:00+00:00"
    assert any("Invalid RSS cursor" in warning for warning in result.warnings)


async def test_undated_entries_are_collected_and_retried() -> None:
    content = _rss_document(
        "<item><title>Dated role</title>"
        "<link>https://jobs.example.org/dated</link>"
        "<guid>dated-1</guid>"
        "<pubDate>Mon, 24 Nov 2025 10:00:00 GMT</pubDate>"
        "<description>Dated description</description></item>"
        "<item><title>Undated role A</title>"
        "<link>https://jobs.example.org/a</link>"
        "<guid>undated-a</guid>"
        "<description>Undated A description</description></item>"
        "<item><title>Undated role B</title>"
        "<link>https://jobs.example.org/b</link>"
        "<guid>undated-b</guid>"
        "<description>Undated B description</description></item>"
    )

    source = _source()
    async with _client(_feed_handler(content)) as client:
        adapter = RssSource(client)

        initial = await adapter.fetch(source, limit=50)
        assert [item.external_id for item in initial.items] == [
            "dated-1",
            "undated-a",
            "undated-b",
        ]
        assert initial.next_cursor == "2025-11-24T10:00:00+00:00"

        source.last_processed_id = initial.next_cursor
        incremental = await adapter.fetch(source, limit=50)
        # dated-1 shares the cursor timestamp and is re-emitted as overlap.
        assert [item.external_id for item in incremental.items] == [
            "dated-1",
            "undated-a",
            "undated-b",
        ]
        assert incremental.next_cursor == "2025-11-24T10:00:00+00:00"

        source.last_processed_id = initial.next_cursor
        repeated = await adapter.fetch(source, limit=50)
        assert [item.external_id for item in repeated.items] == [
            "dated-1",
            "undated-a",
            "undated-b",
        ]
        assert repeated.next_cursor == "2025-11-24T10:00:00+00:00"


async def test_guid_link_and_hash_external_id_fallbacks() -> None:
    content = _rss_document(
        "<item><title>Link fallback</title>"
        "<link>https://jobs.example.org/link-fallback</link>"
        "<description>Body A</description></item>"
        "<item><title>Hash fallback</title>"
        "<description>Stable body</description></item>"
    )

    expected_hash = compute_content_hash("Hash fallback", "Stable body")

    async with _client(_feed_handler(content)) as client:
        adapter = RssSource(client)
        first = await adapter.fetch(_source(), limit=50)
        second = await adapter.fetch(_source(), limit=50)

    assert [item.external_id for item in first.items] == [
        "https://jobs.example.org/link-fallback",
        expected_hash,
    ]
    assert [item.external_id for item in second.items] == [
        item.external_id for item in first.items
    ]
    assert first.next_cursor is None


async def test_bozo_feed_with_entries_is_accepted_with_warning() -> None:
    content = (
        b'<rss version="2.0"><channel><title>Broken & Feed</title>'
        b"<item><title>Recovered job</title>"
        b"<link>https://jobs.example.org/recovered</link>"
        b"<description>Recovered description</description></item>"
        b"</channel></rss>"
    )

    async with _client(_feed_handler(content)) as client:
        result = await RssSource(client).fetch(_source(), limit=50)

    assert len(result.items) == 1
    assert result.items[0].title == "Recovered job"
    assert any("recovered 1 entries" in warning for warning in result.warnings)


async def test_empty_feed_is_valid_for_fetch() -> None:
    content = (
        b'<?xml version="1.0"?><rss version="2.0"><channel>'
        b"<title>Empty feed</title><link>https://jobs.example.org/</link>"
        b"<description>No jobs right now.</description>"
        b"</channel></rss>"
    )

    async with _client(_feed_handler(content)) as client:
        result = await RssSource(client).fetch(_source(), limit=50)

    assert result.items == []
    assert result.next_cursor is None
    assert result.warnings == []


async def test_malformed_feed_raises_parse_error() -> None:
    html = b"<!doctype html><html><body><h1>Not a feed</h1></body></html>"

    async with _client(_feed_handler(html)) as client:
        with pytest.raises(SourceParseError):
            await RssSource(client).fetch(_source())

        with pytest.raises(SourceParseError):
            await RssSource(client).validate(_source())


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
    async with _client(_feed_handler(b"", status=status)) as client:
        with pytest.raises(expected):
            await RssSource(client).fetch(_source())
        with pytest.raises(expected):
            await RssSource(client).validate(_source())


async def test_network_error_is_translated() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    async with _client(handler) as client:
        with pytest.raises(SourceUnavailableError, match="timed out"):
            await RssSource(client).fetch(_source())


async def test_redirect_is_followed() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/old":
            return httpx.Response(
                302, headers={"Location": "https://jobs.example.org/rss"}
            )
        return httpx.Response(200, content=RSS_SAMPLE)

    async with _client(handler) as client:
        result = await RssSource(client).fetch(_source("https://jobs.example.org/old"))

    assert len(requests) == 2
    assert len(result.items) == 4


async def test_validate_accepts_valid_feed() -> None:
    async with _client(_feed_handler(RSS_SAMPLE)) as client:
        await RssSource(client).validate(_source())


async def test_validate_rejects_empty_feed() -> None:
    content = (
        b'<?xml version="1.0"?><rss version="2.0"><channel>'
        b"<title>Empty feed</title><link>https://jobs.example.org/</link>"
        b"<description>No jobs right now.</description>"
        b"</channel></rss>"
    )

    async with _client(_feed_handler(content)) as client:
        with pytest.raises(SourceParseError):
            await RssSource(client).validate(_source())


async def test_validate_rejects_non_http_url_without_request() -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, content=RSS_SAMPLE)

    async with _client(handler) as client:
        with pytest.raises(SourceParseError):
            await RssSource(client).validate(_source("ftp://jobs.example.org/rss"))

    assert called is False
