"""Enumerations shared by the domain layer."""

from __future__ import annotations

from enum import Enum


class SourceType(str, Enum):
    """Identifies the adapter responsible for a source.

    Adding a new adapter means adding a value here (or using a free-form
    string, see ``Source.source_type``) and registering an implementation in
    the source registry.  The core never branches on these values.
    """

    TELEGRAM = "telegram"
    REMOTEOK = "remoteok"
    RSS = "rss"


class JobType(str, Enum):
    """Human-facing classification used in notifications."""

    VACANCY = "vacancy"
    ORDER = "order"


class JobStatus(str, Enum):
    NEW = "new"
    VIEWED = "viewed"
    ARCHIVED = "archived"


class MatchType(str, Enum):
    """How a keyword is compared with the text."""

    WORD = "word"
    PHRASE = "phrase"
    SUBSTRING = "substring"


class RunStatus(str, Enum):
    SUCCESS = "success"
    ERROR = "error"
    PARTIAL = "partial"
    SKIPPED = "skipped"


class Trigger(str, Enum):
    SCHEDULE = "schedule"
    MANUAL = "manual"
    STARTUP = "startup"
