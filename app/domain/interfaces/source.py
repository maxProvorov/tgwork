"""Source adapter interfaces (ports)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from app.domain.entities import Source, SourceType


@dataclass
class RawJob:
    """Adapter output, before filtering and persistence."""

    title: str
    description: str
    external_id: str | None = None
    url: str | None = None
    published_at: datetime | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class FetchResult:
    """One fetch cycle result.

    ``items`` must be ordered from oldest to newest.  ``next_cursor`` is only
    advanced when the whole batch was processed successfully.
    """

    items: list[RawJob]
    next_cursor: str | None = None
    warnings: list[str] = field(default_factory=list)


@runtime_checkable
class JobSource(Protocol):
    """Everything an adapter has to implement.

    Adapters must:
      * respect the provided ``limit``;
      * never raise for a single malformed item (skip it and warn);
      * raise ``SourceError`` subclasses for source-wide failures;
      * use an official API / public feed where one exists.
    """

    source_type: SourceType
    display_name: str

    async def fetch(self, source: Source, *, limit: int = 50) -> FetchResult: ...

    async def validate(self, source: Source) -> None:
        """Raise ``SourceError`` if the source cannot be read."""


@runtime_checkable
class SourceRegistry(Protocol):
    """Maps a source type to its adapter instance."""

    def get(self, source_type: SourceType | str) -> JobSource: ...

    def has(self, source_type: SourceType | str) -> bool: ...

    @property
    def source_types(self) -> list[SourceType]: ...


@dataclass
class DialogInfo:
    """A dialog available to the user's Telegram account."""

    identifier: str
    title: str
    dialog_type: str
    entity_id: int
    username: str | None = None
    is_member: bool = True


@runtime_checkable
class DialogProvider(Protocol):
    """Optional capability implemented by the Telegram account adapter."""

    async def list_dialogs(
        self, *, limit: int = 200, query: str | None = None
    ) -> list[DialogInfo]: ...

    async def resolve_dialog(self, identifier: str) -> DialogInfo: ...

    async def is_authorized(self) -> bool: ...
