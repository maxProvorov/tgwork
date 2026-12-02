"""Domain level exceptions.

Adapters translate library-specific failures into these errors so the core
can decide what to do without importing Telethon, httpx or aiogram.
"""

from __future__ import annotations


class DomainError(Exception):
    """Base class for all application errors."""


class ValidationError(DomainError):
    """User input or configuration is invalid."""


class NotFoundError(DomainError):
    """Requested object does not exist."""


class ConflictError(DomainError):
    """Operation would create a duplicate or an inconsistent state."""


class SourceError(DomainError):
    """A source could not be read."""


class SourceAuthError(SourceError):
    """The source requires authentication or the session is invalid."""


class SourceRateLimitError(SourceError):
    """The remote service asked us to slow down."""


class SourceUnavailableError(SourceError):
    """The source is temporarily or permanently unavailable."""


class SourceParseError(SourceError):
    """The source returned data in an unexpected format."""


class CollectionBusyError(DomainError):
    """A collection run is already in progress."""
