"""Remote OK adapter for the public JSON API.

The API (``https://remoteok.com/api``) returns a JSON array whose first element
is a legal notice and whose remaining elements are job objects.  No API key is
required.  The adapter makes exactly one GET request per ``fetch`` call, never
adds query parameters for tag filtering (that belongs to the domain filter) and
keeps a reference to the remote job page so Remote OK attribution/links are
preserved.

The cursor is the numeric Remote OK job id as a string.  Ids grow over time,
which makes them suitable for incremental collection: a cursor run only returns
jobs with a greater id.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.domain.entities import Source, SourceType, ensure_utc
from app.domain.errors import (
    SourceParseError,
    SourceRateLimitError,
    SourceUnavailableError,
)
from app.domain.interfaces.source import FetchResult, RawJob
from app.domain.services.text import strip_html

logger = logging.getLogger(__name__)

DEFAULT_API_URL = "https://remoteok.com/api"
MIN_LIMIT = 1
MAX_LIMIT = 500
DEFAULT_LIMIT = 50
_EPOCH_MILLISECONDS_THRESHOLD = 100_000_000_000
#: Remote OK currently returns well under 2 MB; refuse pathological payloads.
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
_RAW_FIELDS = (
    "id",
    "company",
    "location",
    "tags",
    "date",
    "salary_min",
    "salary_max",
    "slug",
)


@dataclass(frozen=True)
class _MappedJob:
    job: RawJob
    job_id: int
    invalid_date: bool = False


class RemoteOkSource:
    """Reads vacancies from the official Remote OK JSON endpoint."""

    source_type = SourceType.REMOTEOK
    display_name = "Remote OK"

    def __init__(
        self, client: httpx.AsyncClient, *, api_url: str = DEFAULT_API_URL
    ) -> None:
        self._client = client
        self._api_url = api_url

    async def fetch(self, source: Source, *, limit: int = 50) -> FetchResult:
        capped_limit = _clamp_limit(limit)
        payload = await self._request_payload()
        mapped, warnings = self._map_payload(payload)

        cursor, cursor_warning = _parse_cursor(source.last_processed_id)
        if cursor_warning is not None:
            warnings.insert(0, cursor_warning)
            logger.warning("%s", cursor_warning)

        if cursor is None:
            # First run (or a broken cursor): the newest ``limit`` jobs.
            selected = mapped[-capped_limit:]
        else:
            # Incremental run: oldest unprocessed job first so that a partial
            # batch never jumps over jobs that were not returned yet.
            selected = [item for item in mapped if item.job_id > cursor][:capped_limit]

        if not selected:
            return FetchResult(items=[], next_cursor=None, warnings=warnings)

        # ``mapped`` is sorted ascending, therefore the last selected item is
        # always the highest id among the returned jobs.
        return FetchResult(
            items=[item.job for item in selected],
            next_cursor=str(selected[-1].job_id),
            warnings=warnings,
        )

    async def validate(self, source: Source) -> None:
        payload = await self._request_payload()

        # An empty API response (or one that only contains the legal notice) is
        # valid: Remote OK simply has no jobs right now.
        if not payload:
            return

        mapped, _ = self._map_payload(payload)
        if mapped:
            return

        if any(_looks_like_job_entry(entry) for entry in payload):
            raise SourceParseError(
                "Remote OK API returned no usable job entries."
            )
        # Only legal/notice objects: valid but empty right now.

    async def _request_payload(self) -> list[Any]:
        try:
            response = await self._client.get(self._api_url)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise SourceUnavailableError(
                f"Remote OK API request failed: {_error_detail(exc)}"
            ) from exc

        _raise_for_status(response, context="Remote OK API")

        if len(response.content) > MAX_RESPONSE_BYTES:
            raise SourceParseError(
                "Remote OK API response is too large "
                f"({len(response.content)} bytes; limit {MAX_RESPONSE_BYTES})."
            )

        try:
            payload = response.json()
        except (ValueError, UnicodeError) as exc:
            raise SourceParseError("Remote OK API returned invalid JSON.") from exc

        if not isinstance(payload, list):
            raise SourceParseError(
                "Remote OK API returned an unexpected payload (expected a JSON array)."
            )
        return payload

    def _map_payload(self, payload: list[Any]) -> tuple[list[_MappedJob], list[str]]:
        mapped: list[_MappedJob] = []
        seen_ids: set[int] = set()
        malformed = 0
        invalid_dates = 0

        for entry in payload:
            if not isinstance(entry, dict):
                malformed += 1
                continue
            if _is_legal_notice(entry):
                continue

            item = _map_entry(entry)
            if item is None:
                malformed += 1
                continue
            if item.job_id in seen_ids:
                continue
            seen_ids.add(item.job_id)
            mapped.append(item)
            if item.invalid_date:
                invalid_dates += 1

        mapped.sort(key=lambda item: item.job_id)

        warnings: list[str] = []
        if malformed:
            warnings.append(f"Skipped {malformed} malformed Remote OK entries.")
        if invalid_dates:
            warnings.append(
                f"Could not parse the publication date of {invalid_dates} "
                "Remote OK entries."
            )
        return mapped, warnings


def _map_entry(entry: dict[str, Any]) -> _MappedJob | None:
    job_id = _coerce_id(entry.get("id"))
    position = entry.get("position")
    if job_id is None or not isinstance(position, str):
        return None

    title = strip_html(position).strip()
    if not title:
        return None

    published_at = _parse_datetime(entry.get("date"))
    date_value = entry.get("date")
    invalid_date = published_at is None and date_value not in (None, "")

    description_value = entry.get("description")
    description = strip_html(
        description_value if isinstance(description_value, str) else None
    ).strip()

    remote_url = _http_url(entry.get("url"))
    apply_url = _http_url(entry.get("apply_url"))

    return _MappedJob(
        job=RawJob(
            title=title,
            description=description,
            external_id=str(entry.get("id")).strip(),
            url=remote_url or apply_url,
            published_at=published_at,
            raw=_minimal_raw(entry),
        ),
        job_id=job_id,
        invalid_date=invalid_date,
    )


def _minimal_raw(entry: dict[str, Any]) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    for key in _RAW_FIELDS:
        value = entry.get(key)
        if value is None or value == "" or value == []:
            continue
        if key == "tags" and not isinstance(value, list):
            continue
        raw[key] = value
    return raw


def _is_legal_notice(entry: dict[str, Any]) -> bool:
    """The first API element is a notice, not a job."""
    return "legal" in entry and "id" not in entry and "position" not in entry


def _looks_like_job_entry(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return True
    return not _is_legal_notice(entry)


def _coerce_id(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            return None
    return None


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


def _parse_datetime(value: Any) -> datetime | None:
    """Parse an ISO-8601 string, an epoch number, or a datetime into aware UTC."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return ensure_utc(value)
    if isinstance(value, (int, float)):
        return _from_epoch(float(value))
    if not isinstance(value, str):
        return None

    text = value.strip()
    if not text:
        return None

    try:
        if _looks_numeric(text):
            return _from_epoch(float(text))
    except ValueError:
        pass

    if text.endswith(("Z", "z")):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return ensure_utc(parsed)


def _looks_numeric(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return True


def _from_epoch(value: float) -> datetime | None:
    if not math.isfinite(value):
        return None
    if abs(value) >= _EPOCH_MILLISECONDS_THRESHOLD:
        value /= 1000.0
    try:
        return datetime.fromtimestamp(value, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _parse_cursor(value: str | None) -> tuple[int | None, str | None]:
    raw = (value or "").strip()
    if not raw:
        return None, None
    try:
        cursor = int(raw)
    except ValueError:
        return (
            None,
            f"Invalid Remote OK cursor {raw!r}; performing a full scan.",
        )
    if cursor < 0:
        return (
            None,
            f"Invalid Remote OK cursor {raw!r}; performing a full scan.",
        )
    return cursor, None


def _clamp_limit(limit: int) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    return max(MIN_LIMIT, min(MAX_LIMIT, value))


def _raise_for_status(response: httpx.Response, *, context: str) -> None:
    status = response.status_code
    if status == 429:
        raise SourceRateLimitError(
            f"{context} rate limit exceeded (HTTP 429)."
        )
    if status in (401, 403):
        raise SourceUnavailableError(
            f"{context} denied access (HTTP {status})."
        )
    if status >= 500:
        raise SourceUnavailableError(f"{context} is unavailable (HTTP {status}).")
    if status >= 400:
        raise SourceUnavailableError(f"{context} request failed (HTTP {status}).")
    if not 200 <= status < 300:
        raise SourceUnavailableError(
            f"{context} returned an unexpected HTTP status {status}."
        )


def _error_detail(exc: Exception) -> str:
    detail = str(exc).strip()
    return detail or type(exc).__name__
