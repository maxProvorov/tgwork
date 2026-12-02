"""Universal RSS 2.0 / Atom adapter.

``source.identifier`` is the public feed URL.  Parsing is delegated to
``feedparser`` in a worker thread so a large or malicious feed cannot block the
event loop.  The cursor is an ISO-8601 UTC timestamp of the newest publication
date returned by the previous run.

The adapter never changes the shared HTTP client's User-Agent and never tries to
turn an HTML page into a feed: a page without feed entries is reported as a
parse error.
"""

from __future__ import annotations

import asyncio
import calendar
import logging
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import feedparser
import httpx

from app.domain.entities import Source, SourceType, ensure_utc
from app.domain.errors import (
    SourceParseError,
    SourceRateLimitError,
    SourceUnavailableError,
)
from app.domain.interfaces.source import FetchResult, RawJob
from app.domain.services.text import compute_content_hash, make_title, strip_html

MIN_LIMIT = 1
MAX_LIMIT = 500
DEFAULT_LIMIT = 50
#: A local aggregator should never parse an arbitrarily large feed in memory.
MAX_FEED_BYTES = 10 * 1024 * 1024


class RssSource:
    """Reads vacancies from an RSS 2.0 or Atom feed."""

    source_type = SourceType.RSS
    display_name = "RSS / Atom"

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        self._client = client
        self._logger = logger if logger is not None else logging.getLogger(__name__)

    async def fetch(self, source: Source, *, limit: int = 50) -> FetchResult:
        url = _require_http_url(source.identifier)
        content = await self._download(url)
        parsed = await self._parse(content)
        entries = list(parsed.get("entries") or [])

        warnings: list[str] = []
        if parsed.get("bozo"):
            if not entries:
                raise SourceParseError(_bozo_error_message(parsed))
            warning = (
                "Feed parser reported a problem "
                f"({_bozo_detail(parsed)}); recovered {len(entries)} entries."
            )
            warnings.append(warning)
            # Never log the full feed URL: private feeds can carry tokens in
            # the query string.  The source name is enough for diagnostics.
            self._logger.warning(
                "RSS/Atom источник %s: %s", source.name, warning
            )

        cursor, cursor_warning = _parse_cursor(source.last_processed_id)
        if cursor_warning is not None:
            warnings.append(cursor_warning)
            self._logger.warning("%s", cursor_warning)

        mapped, mapping_warnings = self._map_entries(entries, url)
        warnings.extend(mapping_warnings)

        items, next_cursor = _select_items(
            mapped, limit=_clamp_limit(limit), cursor=cursor
        )
        return FetchResult(items=items, next_cursor=next_cursor, warnings=warnings)

    async def validate(self, source: Source) -> None:
        url = _require_http_url(source.identifier)
        content = await self._download(url)
        parsed = await self._parse(content)
        entries = list(parsed.get("entries") or [])

        if parsed.get("bozo") and not entries:
            raise SourceParseError(_bozo_error_message(parsed))
        if not entries:
            raise SourceParseError(
                "RSS/Atom feed contains no entries (is this an HTML page?)."
            )

    async def _download(self, url: str) -> bytes:
        try:
            response = await self._client.get(url, follow_redirects=True)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise SourceUnavailableError(
                f"RSS/Atom feed request failed: {_error_detail(exc)}"
            ) from exc

        _raise_for_status(response)
        content = response.content
        if len(content) > MAX_FEED_BYTES:
            raise SourceParseError(
                "RSS/Atom feed is too large "
                f"({len(content)} bytes; limit {MAX_FEED_BYTES})."
            )
        return content

    async def _parse(self, content: bytes) -> Any:
        try:
            return await asyncio.to_thread(feedparser.parse, content)
        except Exception as exc:  # feedparser may raise on pathological input
            raise SourceParseError(
                f"RSS/Atom feed could not be parsed: {_error_detail(exc)}"
            ) from exc

    def _map_entries(
        self, entries: list[Any], feed_url: str
    ) -> tuple[list[tuple[int, RawJob]], list[str]]:
        mapped: list[tuple[int, RawJob]] = []
        seen: set[str] = set()
        unusable = 0

        for index, entry in enumerate(entries):
            if not isinstance(entry, Mapping):
                unusable += 1
                continue
            job = _map_entry(entry, feed_url)
            if job is None:
                unusable += 1
                continue
            if job.external_id in seen:
                continue
            seen.add(job.external_id)
            mapped.append((index, job))

        warnings: list[str] = []
        if unusable:
            warnings.append(f"Skipped {unusable} unusable RSS/Atom entries.")
        return mapped, warnings


def _map_entry(entry: Mapping[str, Any], feed_url: str) -> RawJob | None:
    body = _entry_body(entry)
    description = strip_html(body).strip()

    raw_title = entry.get("title")
    title = strip_html(raw_title if isinstance(raw_title, str) else None).strip()
    if not title:
        # No usable title: derive one from the summary/body, but never invent a
        # title for an entry that has no textual content at all.
        if not description:
            return None
        title = make_title(body)
    if not title:
        return None

    link_value = entry.get("link")
    link = _http_url(link_value)
    if isinstance(link_value, str) and link_value.strip() and link is None:
        # An entry whose only link is not http(s) is not a usable job link.
        return None

    if not description and link is None:
        return None

    raw_id = entry.get("id")
    if raw_id is None:
        raw_id = entry.get("guid")
    external_id = str(raw_id).strip() if raw_id is not None else ""
    if not external_id:
        url_for_hash = link
        external_id = link or compute_content_hash(title, description, url_for_hash)

    published_at = _entry_datetime(entry)

    return RawJob(
        title=title,
        description=description,
        external_id=external_id,
        url=link,
        published_at=published_at,
        raw={"feed_url": feed_url},
    )


def _entry_body(entry: Mapping[str, Any]) -> str:
    """Return ``content[0].value``, then ``summary``, then ``description``."""
    content = entry.get("content")
    if isinstance(content, (list, tuple)):
        for block in content:
            if isinstance(block, Mapping):
                value = block.get("value")
                if isinstance(value, str) and value.strip():
                    return value
    elif isinstance(content, Mapping):
        value = content.get("value")
        if isinstance(value, str) and value.strip():
            return value

    summary = entry.get("summary")
    if isinstance(summary, str) and summary.strip():
        return summary

    description = entry.get("description")
    if isinstance(description, str) and description.strip():
        return description
    return ""


def _entry_datetime(entry: Mapping[str, Any]) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        parsed = _coerce_parsed(entry.get(key))
        if parsed is not None:
            return parsed

    # feedparser normally fills ``*_parsed``; the raw fields are a fallback for
    # unusual feeds and for tests that build entries by hand.
    for key in ("published", "updated"):
        value = entry.get(key)
        if isinstance(value, str):
            parsed = _parse_date_string(value)
            if parsed is not None:
                return parsed
    return None


def _coerce_parsed(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return ensure_utc(value)
    if isinstance(value, (tuple, list, time.struct_time)) and len(value) >= 6:
        try:
            timestamp = calendar.timegm(tuple(value))
            return datetime.fromtimestamp(timestamp, tz=timezone.utc)
        except (OverflowError, OSError, TypeError, ValueError):
            return None
    return None


def _parse_date_string(value: str) -> datetime | None:
    text = value.strip()
    if not text:
        return None

    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        parsed = None
    if parsed is not None:
        return ensure_utc(parsed)

    if text.endswith(("Z", "z")):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return ensure_utc(parsed)


def _select_items(
    mapped: list[tuple[int, RawJob]],
    *,
    limit: int,
    cursor: datetime | None,
) -> tuple[list[RawJob], str | None]:
    dated = [(index, job) for index, job in mapped if job.published_at is not None]
    undated = [(index, job) for index, job in mapped if job.published_at is None]
    dated.sort(key=lambda item: (item[1].published_at, item[0]))

    if cursor is None:
        # First run: the newest ``limit`` dated entries, oldest first.
        selected_dated = dated[-limit:]
    else:
        # Incremental run: newer entries first, but also re-check entries that
        # share the cursor timestamp.  Real feeds often have second- or
        # minute-resolution dates, and a strict ``> cursor`` comparison would
        # permanently skip a second item published in the same second.  The
        # core deduplicates the overlap by external id/content hash.  When
        # there is no newer entry at all, every same-timestamp entry is
        # returned (even above ``limit``) so a newly appended one is never
        # starved.
        overlap = [item for item in dated if item[1].published_at == cursor]
        newer = [item for item in dated if item[1].published_at > cursor]
        if newer:
            remaining = max(0, limit - len(newer[:limit]))
            selected_dated = sorted(
                overlap[:remaining] + newer[:limit],
                key=lambda item: (item[1].published_at, item[0]),
            )
        else:
            selected_dated = overlap

    remaining = limit - len(selected_dated)
    selected_undated = undated[:remaining] if remaining > 0 else []

    items = [job for _, job in selected_dated]
    items.extend(job for _, job in selected_undated)

    returned_dates = [
        job.published_at
        for _, job in selected_dated
        if job.published_at is not None
    ]
    next_cursor = (
        _format_cursor(max(returned_dates)) if returned_dates else None
    )
    return items, next_cursor


def _parse_cursor(value: str | None) -> tuple[datetime | None, str | None]:
    raw = (value or "").strip()
    if not raw:
        return None, None

    text = f"{raw[:-1]}+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return (
            None,
            f"Invalid RSS cursor {raw!r}; performing a full scan.",
        )

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc), None


def _format_cursor(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _require_http_url(value: str | None) -> str:
    url = (value or "").strip()
    if not url:
        raise SourceParseError(
            "RSS source identifier is empty; expected an absolute feed URL."
        )
    parts = urlsplit(url)
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        raise SourceParseError(
            f"RSS feed URL must be an absolute http(s) URL, got {url!r}."
        )
    return url


def _http_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not url:
        return None
    parts = urlsplit(url)
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return None
    return url


def _clamp_limit(limit: int) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    return max(MIN_LIMIT, min(MAX_LIMIT, value))


def _raise_for_status(response: httpx.Response) -> None:
    status = response.status_code
    if status == 429:
        raise SourceRateLimitError(
            "RSS/Atom feed rate limit exceeded (HTTP 429)."
        )
    if status in (401, 403):
        raise SourceUnavailableError(
            f"RSS/Atom feed denied access (HTTP {status})."
        )
    if status >= 500:
        raise SourceUnavailableError(
            f"RSS/Atom feed is unavailable (HTTP {status})."
        )
    if status >= 400:
        raise SourceUnavailableError(
            f"RSS/Atom feed request failed (HTTP {status})."
        )
    if not 200 <= status < 300:
        raise SourceUnavailableError(
            f"RSS/Atom feed returned an unexpected HTTP status {status}."
        )


def _bozo_detail(parsed: Any) -> str:
    exc = parsed.get("bozo_exception")
    if exc is None:
        return "unknown parse error"
    detail = str(exc).strip()
    return (detail or type(exc).__name__)[:200]


def _bozo_error_message(parsed: Any) -> str:
    return f"RSS/Atom feed could not be parsed: {_bozo_detail(parsed)}"


def _error_detail(exc: Exception) -> str:
    detail = str(exc).strip()
    return detail or type(exc).__name__
