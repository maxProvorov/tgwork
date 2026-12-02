"""Small conversion helpers shared by the ORM models.

The domain is the source of truth for enum values and timestamps; the database
stores plain strings and naive UTC wall-clock values (SQLite limitation).
"""

from __future__ import annotations

from enum import Enum
from typing import cast

from app.domain.entities import JobStatus, JobType, MatchType, RunStatus, SourceType


def enum_value(value: Enum | str) -> str:
    """Return the string stored in a column for an enum or a plain string."""
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def parse_source_type(value: str) -> SourceType:
    """Parse ``sources.source_type``.

    Adapters may use free-form source types (see ARCHITECTURE.md §16), so an
    unknown value is returned unchanged instead of failing to load the row.
    """
    try:
        return SourceType(value)
    except ValueError:
        return cast(SourceType, value)


def parse_job_type(value: str) -> JobType:
    try:
        return JobType(value)
    except ValueError:
        return JobType.VACANCY


def parse_job_status(value: str) -> JobStatus:
    try:
        return JobStatus(value)
    except ValueError:
        return JobStatus.NEW


def parse_match_type(value: str) -> MatchType:
    try:
        return MatchType(value)
    except ValueError:
        return MatchType.WORD


def parse_run_status(value: str) -> RunStatus:
    try:
        return RunStatus(value)
    except ValueError:
        return RunStatus.ERROR
