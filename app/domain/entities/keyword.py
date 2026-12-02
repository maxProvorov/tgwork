"""Keyword group and keyword entities."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.domain.entities.enums import MatchType


@dataclass
class KeywordGroup:
    """A named set of include/exclude keywords.

    ``source_ids`` limits the group to specific sources.  An empty list means
    that the group applies to every source.  The group is the unit that can be
    switched on and off from the bot.
    """

    name: str
    id: int | None = None
    is_active: bool = True
    created_at: datetime | None = None
    updated_at: datetime | None = None
    source_ids: list[int] = field(default_factory=list)


@dataclass
class Keyword:
    group_id: int
    value: str
    id: int | None = None
    match_type: MatchType = MatchType.WORD
    is_excluded: bool = False
    is_active: bool = True
    created_at: datetime | None = None
