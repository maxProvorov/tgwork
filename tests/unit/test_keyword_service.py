"""Unit tests for KeywordService using in-memory fakes."""

from __future__ import annotations

import pytest

from app.application.use_cases.keywords import KeywordService
from app.domain.entities import Keyword, KeywordGroup, MatchType
from app.domain.errors import ConflictError, NotFoundError, ValidationError
from tests.unit.fakes import FakeUnitOfWorkFactory, InMemoryStore


def build(store: InMemoryStore) -> KeywordService:
    return KeywordService(FakeUnitOfWorkFactory(store))


def seed_group(store: InMemoryStore, name: str = "Group") -> KeywordGroup:
    return store.add_group(KeywordGroup(name=name))


def seed_keyword(
    store: InMemoryStore,
    group: KeywordGroup,
    value: str,
    *,
    excluded: bool = False,
    active: bool = True,
) -> Keyword:
    return store.add_keyword(
        Keyword(
            group_id=group.id,
            value=value,
            is_excluded=excluded,
            is_active=active,
        )
    )


# ----------------------------------------------------------------------
# Groups
# ----------------------------------------------------------------------
async def test_create_group_strips_name_and_persists():
    store = InMemoryStore()
    service = build(store)

    group = await service.create_group("  Backend  ")

    assert group.id is not None
    assert group.name == "Backend"
    assert group.is_active is True
    assert group.created_at is not None
    assert store.state.groups[group.id].name == "Backend"


@pytest.mark.parametrize("name", ["", "   ", "x" * 201])
async def test_create_group_validates_name(name: str):
    store = InMemoryStore()
    service = build(store)

    with pytest.raises(ValidationError):
        await service.create_group(name)
    assert store.state.groups == {}


async def test_create_group_rejects_duplicate_names_case_insensitively():
    store = InMemoryStore()
    seed_group(store, "Backend")
    service = build(store)

    with pytest.raises(ConflictError):
        await service.create_group("backend")
    assert len(store.state.groups) == 1


async def test_create_group_translates_repository_conflict():
    store = InMemoryStore()
    service = build(store)
    store.fail_next("keywords.add_group", ConflictError("unique"))

    with pytest.raises(ConflictError):
        await service.create_group("Backend")


async def test_get_group_and_missing():
    store = InMemoryStore()
    group = seed_group(store)
    service = build(store)

    loaded = await service.get_group(group.id)
    assert loaded.name == "Group"

    with pytest.raises(NotFoundError):
        await service.get_group(999)


async def test_rename_group():
    store = InMemoryStore()
    group = seed_group(store, "Old")
    service = build(store)

    renamed = await service.rename_group(group.id, "  New  ")

    assert renamed.name == "New"
    assert store.state.groups[group.id].name == "New"
    assert renamed.updated_at is not None


async def test_rename_group_rejects_duplicate_and_missing():
    store = InMemoryStore()
    first = seed_group(store, "One")
    seed_group(store, "Two")
    service = build(store)

    with pytest.raises(ConflictError):
        await service.rename_group(first.id, "Two")

    with pytest.raises(NotFoundError):
        await service.rename_group(999, "Three")


async def test_rename_group_to_its_own_name_is_allowed():
    store = InMemoryStore()
    group = seed_group(store, "Same")
    service = build(store)

    renamed = await service.rename_group(group.id, "Same")
    assert renamed.name == "Same"


async def test_list_groups_and_active_only():
    store = InMemoryStore()
    seed_group(store, "Active")
    inactive = store.add_group(KeywordGroup(name="Inactive", is_active=False))
    service = build(store)

    all_groups = await service.list_groups()
    active = await service.list_groups(active_only=True)

    assert {group.id for group in all_groups} == {1, inactive.id}
    assert [group.name for group in active] == ["Active"]


async def test_delete_group_cascades_keywords():
    store = InMemoryStore()
    group = seed_group(store)
    seed_keyword(store, group, "python")
    service = build(store)

    await service.delete_group(group.id)

    assert store.state.groups == {}
    assert store.state.keywords == {}

    with pytest.raises(NotFoundError):
        await service.delete_group(group.id)


async def test_toggle_group():
    store = InMemoryStore()
    group = seed_group(store)
    service = build(store)

    disabled = await service.toggle_group(group.id)
    assert disabled.is_active is False
    assert store.state.groups[group.id].is_active is False

    enabled = await service.toggle_group(group.id)
    assert enabled.is_active is True

    with pytest.raises(NotFoundError):
        await service.toggle_group(999)


# ----------------------------------------------------------------------
# Keywords
# ----------------------------------------------------------------------
async def test_add_keyword_defaults_and_trimming():
    store = InMemoryStore()
    group = seed_group(store)
    service = build(store)

    keyword = await service.add_keyword(group.id, "  Python  ")

    assert keyword.id is not None
    assert keyword.group_id == group.id
    assert keyword.value == "Python"
    assert keyword.match_type == MatchType.WORD
    assert keyword.is_excluded is False
    assert keyword.is_active is True
    assert store.state.keywords[keyword.id].value == "Python"


async def test_add_keyword_stores_match_type_and_exclusion():
    store = InMemoryStore()
    group = seed_group(store)
    service = build(store)

    phrase = await service.add_keyword(
        group.id, "python developer", match_type=MatchType.PHRASE
    )
    excluded = await service.add_keyword(
        group.id, "senior", is_excluded=True
    )

    assert phrase.match_type == MatchType.PHRASE
    assert excluded.is_excluded is True


async def test_add_keyword_accepts_string_match_type():
    store = InMemoryStore()
    group = seed_group(store)
    service = build(store)

    keyword = await service.add_keyword(group.id, "dev", match_type="substring")

    assert keyword.match_type == MatchType.SUBSTRING


async def test_add_keyword_rejects_unknown_match_type():
    store = InMemoryStore()
    group = seed_group(store)
    service = build(store)

    with pytest.raises(ValidationError):
        await service.add_keyword(group.id, "dev", match_type="regex")
    assert store.state.keywords == {}


@pytest.mark.parametrize("value", ["", "   ", "x" * 201])
async def test_add_keyword_validates_value(value: str):
    store = InMemoryStore()
    group = seed_group(store)
    service = build(store)

    with pytest.raises(ValidationError):
        await service.add_keyword(group.id, value)


async def test_add_keyword_missing_group_raises_not_found():
    store = InMemoryStore()
    service = build(store)

    with pytest.raises(NotFoundError):
        await service.add_keyword(999, "python")


async def test_add_keyword_rejects_duplicates_in_same_group():
    store = InMemoryStore()
    group = seed_group(store)
    service = build(store)
    await service.add_keyword(group.id, "Python")

    with pytest.raises(ConflictError):
        await service.add_keyword(group.id, "python")
    assert len(store.state.keywords) == 1


async def test_same_value_can_be_both_included_and_excluded():
    store = InMemoryStore()
    group = seed_group(store)
    service = build(store)

    include = await service.add_keyword(group.id, "python")
    exclude = await service.add_keyword(group.id, "python", is_excluded=True)

    assert include.is_excluded is False
    assert exclude.is_excluded is True
    assert len(store.state.keywords) == 2


async def test_add_keyword_translates_repository_conflict():
    store = InMemoryStore()
    group = seed_group(store)
    service = build(store)
    store.fail_next("keywords.add_keyword", ConflictError("unique"))

    with pytest.raises(ConflictError):
        await service.add_keyword(group.id, "python")


async def test_list_keywords_and_active_only():
    store = InMemoryStore()
    group = seed_group(store)
    seed_keyword(store, group, "python")
    seed_keyword(store, group, "old", active=False)
    service = build(store)

    all_keywords = await service.list_keywords(group.id)
    active = await service.list_keywords(group.id, active_only=True)

    assert {keyword.value for keyword in all_keywords} == {"python", "old"}
    assert [keyword.value for keyword in active] == ["python"]

    with pytest.raises(NotFoundError):
        await service.list_keywords(999)


async def test_delete_keyword():
    store = InMemoryStore()
    group = seed_group(store)
    keyword = seed_keyword(store, group, "python")
    service = build(store)

    await service.delete_keyword(keyword.id)

    assert store.state.keywords == {}

    with pytest.raises(NotFoundError):
        await service.delete_keyword(keyword.id)


# ----------------------------------------------------------------------
# Source scoping
# ----------------------------------------------------------------------
async def test_set_group_sources_stores_scope_and_deduplicates():
    store = InMemoryStore()
    group = seed_group(store)
    service = build(store)

    await service.set_group_sources(group.id, [2, 1, 2])

    assert store.state.group_sources[group.id] == [2, 1]
    listed = await service.list_groups()
    assert listed[0].source_ids == [2, 1]


async def test_set_group_sources_empty_list_means_all_sources():
    store = InMemoryStore()
    group = store.add_group(KeywordGroup(name="Group"), source_ids=[1, 2])
    service = build(store)

    await service.set_group_sources(group.id, [])

    assert store.state.group_sources[group.id] == []


async def test_set_group_sources_missing_group_raises():
    store = InMemoryStore()
    service = build(store)

    with pytest.raises(NotFoundError):
        await service.set_group_sources(999, [1])


@pytest.mark.parametrize("invalid", [0, -1, "1", True])
async def test_set_group_sources_validates_ids(invalid):
    store = InMemoryStore()
    group = seed_group(store)
    service = build(store)

    with pytest.raises(ValidationError):
        await service.set_group_sources(group.id, [invalid])
