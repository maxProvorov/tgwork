"""Unit tests for the keyword filtering foundation."""

from __future__ import annotations

import pytest

from app.domain.entities import Keyword, KeywordGroup, MatchType
from app.domain.services import build_filter, matches_keyword


def group(
    name: str = "Group",
    *,
    group_id: int = 1,
    active: bool = True,
    source_ids: list[int] | None = None,
) -> KeywordGroup:
    return KeywordGroup(
        name=name,
        id=group_id,
        is_active=active,
        source_ids=list(source_ids or []),
    )


def keyword(
    value: str,
    *,
    group_id: int = 1,
    match_type: MatchType = MatchType.WORD,
    excluded: bool = False,
    active: bool = True,
    keyword_id: int | None = None,
) -> Keyword:
    return Keyword(
        group_id=group_id,
        value=value,
        id=keyword_id,
        match_type=match_type,
        is_excluded=excluded,
        is_active=active,
    )


def decide(
    groups: list[KeywordGroup],
    keywords: list[Keyword],
    title: str,
    description: str = "",
    *,
    source_id: int | None = 1,
):
    return build_filter(groups, keywords, source_id=source_id).evaluate(
        title, description
    )


# ----------------------------------------------------------------------
# Case folding / normalisation
# ----------------------------------------------------------------------
def test_latin_matching_is_case_insensitive():
    result = decide([group()], [keyword("Python")], "Senior PYTHON developer")
    assert result.matched
    assert result.matched_keywords == ["Python"]


def test_cyrillic_matching_is_case_insensitive():
    result = decide(
        [group()], [keyword("Разработчик")], "Ищем РАЗРАБОТЧИКА"
    )
    # Word boundaries: the inflected form "разработчика" must not match.
    assert not result.matched

    result = decide(
        [group()], [keyword("Разработчик")], "Вакансия: разработчик"
    )
    assert result.matched


def test_yo_is_folded_to_e_in_both_directions():
    assert decide(
        [group()], [keyword("ёлку")], "Наряжаем елку завтра"
    ).matched
    assert decide(
        [group()], [keyword("елку")], "Наряжаем ёлку завтра"
    ).matched


def test_keyword_normalisation_deduplicates_matched_keywords():
    result = decide(
        [group()],
        [keyword("Python", keyword_id=1), keyword("PYTHON", keyword_id=2)],
        "Python developer",
    )
    assert result.matched
    assert result.matched_keywords == ["Python"]


# ----------------------------------------------------------------------
# Match types and boundaries
# ----------------------------------------------------------------------
def test_word_match_does_not_match_python3_but_substring_does():
    assert not decide([group()], [keyword("python")], "Python3 developer").matched
    assert decide(
        [group()],
        [keyword("python", match_type=MatchType.SUBSTRING)],
        "Python3 developer",
    ).matched
    assert decide([group()], [keyword("python")], "Python developer").matched


def test_word_match_handles_cyrillic_boundaries():
    assert not decide(
        [group()], [keyword("разработчик")], "разработчики"
    ).matched
    assert decide(
        [group()], [keyword("разработчик")], "ищем разработчик!"
    ).matched


def test_c_plus_plus_word_boundary():
    assert decide([group()], [keyword("c++")], "C++ developer").matched
    assert not decide([group()], [keyword("c++")], "C++17 developer").matched


def test_phrase_tolerates_whitespace_and_line_breaks():
    result = decide(
        [group()],
        [keyword("python developer", match_type=MatchType.PHRASE)],
        "Senior Python",
        "developer\n\nneeded",
    )
    assert result.matched


def test_substring_matches_inside_words():
    result = decide(
        [group()],
        [keyword("dev", match_type=MatchType.SUBSTRING)],
        "developer",
    )
    assert result.matched


def test_html_markup_is_stripped_before_matching():
    result = decide([group()], [keyword("python")], "<b>Python</b> developer")
    assert result.matched


# ----------------------------------------------------------------------
# Exclusions
# ----------------------------------------------------------------------
def test_exclusion_vetoes_an_include_match():
    result = decide(
        [group()],
        [keyword("python"), keyword("senior", excluded=True)],
        "Senior Python developer",
    )
    assert not result.matched
    assert result.is_excluded
    assert result.excluded_by == "senior"


def test_exclusion_alone_does_not_accept_an_offer():
    result = decide(
        [group()],
        [keyword("senior", excluded=True)],
        "Senior Python developer",
    )
    assert not result.matched
    assert result.is_excluded


def test_exclusion_in_another_group_vetoes():
    groups = [group("Includes", group_id=1), group("Excludes", group_id=2)]
    keywords = [
        keyword("python", group_id=1),
        keyword("senior", group_id=2, excluded=True),
    ]
    result = decide(groups, keywords, "Senior Python developer")
    assert not result.matched
    assert result.excluded_by == "senior"


# ----------------------------------------------------------------------
# Active flags and source scoping
# ----------------------------------------------------------------------
def test_inactive_group_is_ignored():
    result = decide(
        [group(active=False)], [keyword("python")], "Python developer"
    )
    assert not result.matched


def test_inactive_keyword_is_ignored():
    result = decide(
        [group()], [keyword("python", active=False)], "Python developer"
    )
    assert not result.matched


def test_scoped_group_only_applies_to_its_source():
    groups = [group(source_ids=[1])]
    keywords = [keyword("python")]
    assert decide(groups, keywords, "Python", source_id=1).matched
    assert not decide(groups, keywords, "Python", source_id=2).matched


def test_empty_scope_applies_to_every_source():
    groups = [group(source_ids=[])]
    keywords = [keyword("python")]
    assert decide(groups, keywords, "Python", source_id=1).matched
    assert decide(groups, keywords, "Python", source_id=999).matched


def test_scoped_group_cannot_be_evaluated_without_source_context():
    groups = [group(source_ids=[1])]
    keywords = [keyword("python")]
    assert not decide(groups, keywords, "Python", source_id=None).matched


def test_exclusion_from_non_applicable_group_does_not_veto():
    groups = [
        group("Includes", group_id=1),
        group("Excludes", group_id=2, source_ids=[2]),
    ]
    keywords = [
        keyword("python", group_id=1),
        keyword("senior", group_id=2, excluded=True),
    ]
    result = decide(groups, keywords, "Senior Python", source_id=1)
    assert result.matched
    assert result.excluded_by is None


# ----------------------------------------------------------------------
# Result metadata
# ----------------------------------------------------------------------
def test_multiple_groups_report_keywords_and_groups():
    groups = [group("Backend", group_id=1), group("Remote", group_id=2)]
    keywords = [keyword("python", group_id=1), keyword("remote", group_id=2)]
    result = decide(groups, keywords, "Remote Python job")
    assert result.matched
    assert result.matched_keywords == ["python", "remote"]
    assert result.matched_groups == ["Backend", "Remote"]


def test_same_keyword_in_two_groups_is_listed_once_but_both_groups_match():
    groups = [group("First", group_id=1), group("Second", group_id=2)]
    keywords = [
        keyword("python", group_id=1, keyword_id=1),
        keyword("python", group_id=2, keyword_id=2),
    ]
    result = decide(groups, keywords, "Python developer")
    assert result.matched_keywords == ["python"]
    assert result.matched_groups == ["First", "Second"]


def test_empty_rules_match_nothing():
    result = decide([], [], "Python developer")
    assert not result.matched
    assert result.matched_keywords == []
    assert result.matched_groups == []
    assert result.excluded_by is None


# ----------------------------------------------------------------------
# matches_keyword helper
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "value", "match_type", "expected"),
    [
        ("Python developer", "python", MatchType.WORD, True),
        ("Python3 developer", "python", MatchType.WORD, False),
        ("Python3 developer", "python", MatchType.SUBSTRING, True),
        ("Senior Python", "python", MatchType.WORD, True),
        ("Ёлка", "елка", MatchType.WORD, True),
    ],
)
def test_matches_keyword(text: str, value: str, match_type: MatchType, expected: bool):
    assert matches_keyword(text, value, match_type) is expected
