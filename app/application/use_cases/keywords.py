"""Keyword group and keyword management use cases."""

from __future__ import annotations

from typing import Callable, Sequence

from app.domain.entities import (
    Keyword,
    KeywordGroup,
    MatchType,
    utcnow,
)
from app.domain.errors import ConflictError, NotFoundError, ValidationError
from app.domain.interfaces import UnitOfWork

_TEXT_LIMIT = 200


def _clean_text(value: str | None, label: str) -> str:
    text = (value or "").strip()
    if not text:
        raise ValidationError(f"{label} must not be empty")
    if len(text) > _TEXT_LIMIT:
        raise ValidationError(
            f"{label} must be at most {_TEXT_LIMIT} characters"
        )
    return text


def _clean_match_type(value: MatchType | str) -> MatchType:
    if isinstance(value, MatchType):
        return value
    try:
        return MatchType(str(value))
    except ValueError as exc:
        allowed = ", ".join(item.value for item in MatchType)
        raise ValidationError(
            f"Unknown match type {value!r}; expected one of: {allowed}"
        ) from exc


class KeywordService:
    """Manages keyword groups, keywords and per-source scoping."""

    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self._uow_factory = uow_factory

    # ------------------------------------------------------------------
    # Groups
    # ------------------------------------------------------------------
    async def list_groups(self, *, active_only: bool = False) -> list[KeywordGroup]:
        async with self._uow_factory() as uow:
            return await uow.keywords.list_groups(active_only=active_only)

    async def get_group(self, group_id: int) -> KeywordGroup:
        async with self._uow_factory() as uow:
            group = await uow.keywords.get_group(group_id)
        if group is None:
            raise NotFoundError(f"Keyword group {group_id} not found")
        return group

    async def create_group(self, name: str) -> KeywordGroup:
        name = _clean_text(name, "Group name")
        now = utcnow()
        async with self._uow_factory() as uow:
            groups = await uow.keywords.list_groups()
            if any(group.name.casefold() == name.casefold() for group in groups):
                raise ConflictError(f"Keyword group {name!r} already exists")
            group = KeywordGroup(name=name, created_at=now, updated_at=now)
            try:
                created = await uow.keywords.add_group(group)
            except ConflictError as exc:
                raise ConflictError(
                    f"Keyword group {name!r} already exists"
                ) from exc
            await uow.commit()
            return created

    async def rename_group(self, group_id: int, name: str) -> KeywordGroup:
        name = _clean_text(name, "Group name")
        async with self._uow_factory() as uow:
            group = await uow.keywords.get_group(group_id)
            if group is None:
                raise NotFoundError(f"Keyword group {group_id} not found")
            groups = await uow.keywords.list_groups()
            if any(
                other.id != group_id
                and other.name.casefold() == name.casefold()
                for other in groups
            ):
                raise ConflictError(f"Keyword group {name!r} already exists")
            group.name = name
            group.updated_at = utcnow()
            try:
                updated = await uow.keywords.update_group(group)
            except ConflictError as exc:
                raise ConflictError(
                    f"Keyword group {name!r} already exists"
                ) from exc
            await uow.commit()
            return updated

    async def delete_group(self, group_id: int) -> None:
        async with self._uow_factory() as uow:
            group = await uow.keywords.get_group(group_id)
            if group is None:
                raise NotFoundError(f"Keyword group {group_id} not found")
            await uow.keywords.delete_group(group_id)
            await uow.commit()

    async def toggle_group(self, group_id: int) -> KeywordGroup:
        async with self._uow_factory() as uow:
            group = await uow.keywords.get_group(group_id)
            if group is None:
                raise NotFoundError(f"Keyword group {group_id} not found")
            group.is_active = not group.is_active
            group.updated_at = utcnow()
            updated = await uow.keywords.update_group(group)
            await uow.commit()
            return updated

    # ------------------------------------------------------------------
    # Keywords
    # ------------------------------------------------------------------
    async def add_keyword(
        self,
        group_id: int,
        value: str,
        *,
        match_type: MatchType = MatchType.WORD,
        is_excluded: bool = False,
    ) -> Keyword:
        value = _clean_text(value, "Keyword")
        match_type = _clean_match_type(match_type)
        async with self._uow_factory() as uow:
            group = await uow.keywords.get_group(group_id)
            if group is None:
                raise NotFoundError(f"Keyword group {group_id} not found")
            existing = await uow.keywords.list_keywords(group_id)
            if any(
                keyword.is_excluded == is_excluded
                and keyword.value.strip().casefold() == value.casefold()
                for keyword in existing
            ):
                raise ConflictError(
                    f"Keyword {value!r} already exists in group {group_id}"
                )
            keyword = Keyword(
                group_id=group_id,
                value=value,
                match_type=match_type,
                is_excluded=is_excluded,
                created_at=utcnow(),
            )
            try:
                created = await uow.keywords.add_keyword(keyword)
            except ConflictError as exc:
                raise ConflictError(
                    f"Keyword {value!r} already exists in group {group_id}"
                ) from exc
            await uow.commit()
            return created

    async def list_keywords(
        self, group_id: int, *, active_only: bool = False
    ) -> list[Keyword]:
        async with self._uow_factory() as uow:
            group = await uow.keywords.get_group(group_id)
            if group is None:
                raise NotFoundError(f"Keyword group {group_id} not found")
            return await uow.keywords.list_keywords(
                group_id, active_only=active_only
            )

    async def delete_keyword(self, keyword_id: int) -> None:
        async with self._uow_factory() as uow:
            keyword = await uow.keywords.get_keyword(keyword_id)
            if keyword is None:
                raise NotFoundError(f"Keyword {keyword_id} not found")
            await uow.keywords.delete_keyword(keyword_id)
            await uow.commit()

    async def set_group_sources(
        self, group_id: int, source_ids: Sequence[int]
    ) -> None:
        cleaned: list[int] = []
        for source_id in source_ids:
            if isinstance(source_id, bool) or not isinstance(source_id, int):
                raise ValidationError("Source ids must be integers")
            if source_id <= 0:
                raise ValidationError("Source ids must be positive")
            if source_id not in cleaned:
                cleaned.append(source_id)

        async with self._uow_factory() as uow:
            group = await uow.keywords.get_group(group_id)
            if group is None:
                raise NotFoundError(f"Keyword group {group_id} not found")
            await uow.keywords.set_group_sources(group_id, cleaned)
            await uow.commit()
