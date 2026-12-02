"""Keyword filtering.

The implementation is deliberately simple (no AI, no stemming) but supports
the requirements of the first stage:

* active/inactive groups, several keywords per group;
* include and exclude keywords;
* case-insensitive matching for Latin and Cyrillic;
* three match modes: whole word, phrase (whitespace tolerant), substring;
* per-source group scoping;
* the list of matched keywords is returned for storage and display.

Semantics
---------
* Only keywords from active groups are used.
* A group with ``source_ids`` applies only to those sources.  A group with an
  empty ``source_ids`` list applies to every source.
* Any matching *excluded* keyword in an applicable group vetoes the offer.
* An offer is accepted when at least one *included* keyword matches and it was
  not vetoed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from app.domain.entities import Keyword, KeywordGroup, MatchType
from app.domain.services.text import normalize_text, strip_html


@dataclass(frozen=True)
class KeywordRule:
    value: str
    match_type: MatchType = MatchType.WORD
    is_excluded: bool = False
    group_id: int = 0
    group_name: str = ""
    source_ids: tuple[int, ...] = ()


@dataclass
class FilterDecision:
    matched: bool
    matched_keywords: list[str] = field(default_factory=list)
    matched_groups: list[str] = field(default_factory=list)
    excluded_by: str | None = None

    @property
    def is_excluded(self) -> bool:
        return self.excluded_by is not None


def _compile_pattern(value: str, match_type: MatchType) -> re.Pattern[str]:
    normalized = normalize_text(value)
    escaped = re.escape(normalized).replace(r"\ ", r"\s+")
    if match_type == MatchType.SUBSTRING:
        pattern = escaped
    elif match_type == MatchType.PHRASE:
        pattern = escaped
    else:  # MatchType.WORD
        pattern = rf"(?<!\w){escaped}(?!\w)"
    return re.compile(pattern, re.IGNORECASE | re.UNICODE)


class KeywordFilter:
    """Pre-compiled filter for a concrete source."""

    def __init__(self, rules: Sequence[KeywordRule]) -> None:
        self._rules = list(rules)
        self._compiled: dict[tuple[str, MatchType], re.Pattern[str]] = {}
        self._include: list[tuple[KeywordRule, re.Pattern[str]]] = []
        self._exclude: list[tuple[KeywordRule, re.Pattern[str]]] = []
        for rule in self._rules:
            normalized = normalize_text(rule.value)
            if not normalized:
                continue
            key = (normalized, rule.match_type)
            pattern = self._compiled.get(key)
            if pattern is None:
                pattern = _compile_pattern(normalized, rule.match_type)
                self._compiled[key] = pattern
            if rule.is_excluded:
                self._exclude.append((rule, pattern))
            else:
                self._include.append((rule, pattern))

    def evaluate(self, title: str | None, description: str | None = None) -> FilterDecision:
        text = normalize_text(f"{strip_html(title)}\n{strip_html(description)}")

        excluded_by: str | None = None
        for rule, pattern in self._exclude:
            if pattern.search(text):
                excluded_by = rule.value
                break

        matched_keywords: list[str] = []
        matched_groups: list[str] = []
        seen_keywords: set[str] = set()
        seen_groups: set[str] = set()
        for rule, pattern in self._include:
            if pattern.search(text):
                key = normalize_text(rule.value)
                if key not in seen_keywords:
                    seen_keywords.add(key)
                    matched_keywords.append(rule.value)
                if rule.group_name and rule.group_name not in seen_groups:
                    seen_groups.add(rule.group_name)
                    matched_groups.append(rule.group_name)

        matched = bool(matched_keywords) and excluded_by is None
        return FilterDecision(
            matched=matched,
            matched_keywords=matched_keywords,
            matched_groups=matched_groups,
            excluded_by=excluded_by,
        )

    @property
    def has_include_rules(self) -> bool:
        return bool(self._include)


def build_rules(
    groups: Iterable[KeywordGroup],
    keywords: Iterable[Keyword],
    source_id: int | None = None,
) -> list[KeywordRule]:
    """Convert entities into flat rules for one source."""
    applicable: dict[int | None, KeywordGroup] = {}
    for group in groups:
        if not group.is_active:
            continue
        if group.source_ids and source_id is not None and source_id not in group.source_ids:
            continue
        if group.source_ids and source_id is None:
            # No source context: scoped groups cannot be evaluated safely.
            continue
        applicable[group.id] = group

    rules: list[KeywordRule] = []
    for keyword in keywords:
        if not keyword.is_active:
            continue
        group = applicable.get(keyword.group_id)
        if group is None:
            continue
        if not normalize_text(keyword.value):
            continue
        rules.append(
            KeywordRule(
                value=keyword.value.strip(),
                match_type=keyword.match_type,
                is_excluded=keyword.is_excluded,
                group_id=group.id or 0,
                group_name=group.name,
                source_ids=tuple(group.source_ids),
            )
        )
    return rules


def build_filter(
    groups: Iterable[KeywordGroup],
    keywords: Iterable[Keyword],
    source_id: int | None = None,
) -> KeywordFilter:
    return KeywordFilter(build_rules(groups, keywords, source_id=source_id))


def matches_keyword(text: str, value: str, match_type: MatchType = MatchType.WORD) -> bool:
    """Small helper used by tests and the future filter preview UI."""
    normalized = normalize_text(text)
    return bool(_compile_pattern(value, match_type).search(normalized))
