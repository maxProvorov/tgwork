"""Source adapter registry.

The only place that knows which adapters exist.  Adding a new adapter is a
one-line registration in the composition root.
"""

from __future__ import annotations

from typing import Iterable

from app.domain.entities import SourceType
from app.domain.errors import SourceUnavailableError
from app.domain.interfaces.source import JobSource


class SourceRegistryImpl:
    def __init__(self, sources: Iterable[JobSource]) -> None:
        self._sources: dict[str, JobSource] = {}
        for source in sources:
            self._sources[str(source.source_type.value)] = source

    def get(self, source_type: SourceType | str) -> JobSource:
        key = source_type.value if isinstance(source_type, SourceType) else str(source_type)
        try:
            return self._sources[key]
        except KeyError as exc:
            raise SourceUnavailableError(
                f"No adapter registered for source type {key!r}"
            ) from exc

    def has(self, source_type: SourceType | str) -> bool:
        key = source_type.value if isinstance(source_type, SourceType) else str(source_type)
        return key in self._sources

    @property
    def source_types(self) -> list[SourceType]:
        result: list[SourceType] = []
        for key in self._sources:
            try:
                result.append(SourceType(key))
            except ValueError:  # adapters with custom string types
                continue
        return result
