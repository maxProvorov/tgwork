"""SQLAlchemy implementation of ``KeywordRepository``."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.domain.entities import Keyword, KeywordGroup, utcnow
from app.domain.errors import ConflictError, NotFoundError
from app.infrastructure.database.models.common import enum_value
from app.infrastructure.database.models.keyword import (
    KeywordGroupModel,
    KeywordGroupSourceModel,
    KeywordModel,
)
from app.infrastructure.database.models.source import SourceModel
from app.infrastructure.database.repositories.base import SqlAlchemyRepository


class SqlAlchemyKeywordRepository(SqlAlchemyRepository):
    """Keyword groups, their keywords and per-source scoping."""

    # --- groups ---------------------------------------------------------
    async def add_group(self, group: KeywordGroup) -> KeywordGroup:
        source_ids = _unique(group.source_ids)
        await self._validate_source_ids(source_ids)
        model = KeywordGroupModel.from_entity(group)
        try:
            async with self._session.begin_nested():
                self._session.add(model)
                await self._session.flush()
                if source_ids:
                    await self._replace_group_sources(model.id, source_ids)
        except IntegrityError as exc:
            raise ConflictError(
                f"Keyword group {group.name!r} already exists"
            ) from exc
        return model.to_entity(source_ids=source_ids)

    async def get_group(self, group_id: int) -> KeywordGroup | None:
        model = await self._session.get(KeywordGroupModel, group_id)
        if model is None:
            return None
        source_ids = await self._source_ids(group_id)
        return model.to_entity(source_ids=source_ids)

    async def list_groups(self, *, active_only: bool = False) -> list[KeywordGroup]:
        statement = select(KeywordGroupModel).order_by(KeywordGroupModel.id)
        if active_only:
            statement = statement.where(KeywordGroupModel.is_active.is_(True))
        models = (await self._session.scalars(statement)).all()
        links = await self._all_source_ids([model.id for model in models])
        return [
            model.to_entity(source_ids=links.get(model.id, [])) for model in models
        ]

    async def update_group(self, group: KeywordGroup) -> KeywordGroup:
        if group.id is None:
            raise NotFoundError("Cannot update a keyword group without an id")
        model = await self._session.get(KeywordGroupModel, group.id)
        if model is None:
            raise NotFoundError(f"Keyword group {group.id} does not exist")
        try:
            async with self._session.begin_nested():
                model.name = group.name
                model.is_active = group.is_active
                model.updated_at = utcnow()
                await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError(
                f"Keyword group {group.name!r} already exists"
            ) from exc
        source_ids = await self._source_ids(group.id)
        return model.to_entity(source_ids=source_ids)

    async def delete_group(self, group_id: int) -> None:
        await self._session.execute(
            delete(KeywordGroupModel).where(KeywordGroupModel.id == group_id)
        )

    async def set_group_sources(
        self, group_id: int, source_ids: Sequence[int]
    ) -> None:
        await self._require_group(group_id)
        unique_ids = _unique(source_ids)
        await self._validate_source_ids(unique_ids)
        await self._replace_group_sources(group_id, unique_ids)

    # --- keywords -------------------------------------------------------
    async def add_keyword(self, keyword: Keyword) -> Keyword:
        await self._require_group(keyword.group_id)
        model = KeywordModel.from_entity(keyword)
        try:
            async with self._session.begin_nested():
                self._session.add(model)
                await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError(
                f"Keyword {keyword.value!r} already exists in group "
                f"{keyword.group_id}"
            ) from exc
        return model.to_entity()

    async def get_keyword(self, keyword_id: int) -> Keyword | None:
        model = await self._session.get(KeywordModel, keyword_id)
        return model.to_entity() if model is not None else None

    async def list_keywords(
        self, group_id: int, *, active_only: bool = False
    ) -> list[Keyword]:
        statement = (
            select(KeywordModel)
            .where(KeywordModel.group_id == group_id)
            .order_by(KeywordModel.id)
        )
        if active_only:
            statement = statement.where(KeywordModel.is_active.is_(True))
        models = (await self._session.scalars(statement)).all()
        return [model.to_entity() for model in models]

    async def update_keyword(self, keyword: Keyword) -> Keyword:
        if keyword.id is None:
            raise NotFoundError("Cannot update a keyword without an id")
        model = await self._session.get(KeywordModel, keyword.id)
        if model is None:
            raise NotFoundError(f"Keyword {keyword.id} does not exist")
        try:
            async with self._session.begin_nested():
                model.group_id = keyword.group_id
                model.value = keyword.value
                model.match_type = enum_value(keyword.match_type)
                model.is_excluded = keyword.is_excluded
                model.is_active = keyword.is_active
                await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError(
                f"Keyword {keyword.value!r} already exists in group "
                f"{keyword.group_id}"
            ) from exc
        return model.to_entity()

    async def delete_keyword(self, keyword_id: int) -> None:
        await self._session.execute(
            delete(KeywordModel).where(KeywordModel.id == keyword_id)
        )

    # --- helpers --------------------------------------------------------
    async def _require_group(self, group_id: int) -> None:
        exists = await self._session.scalar(
            select(KeywordGroupModel.id)
            .where(KeywordGroupModel.id == group_id)
            .limit(1)
        )
        if exists is None:
            raise NotFoundError(f"Keyword group {group_id} does not exist")

    async def _validate_source_ids(self, source_ids: Sequence[int]) -> None:
        if not source_ids:
            return
        found = set(
            (
                await self._session.scalars(
                    select(SourceModel.id).where(SourceModel.id.in_(source_ids))
                )
            ).all()
        )
        missing = [source_id for source_id in source_ids if source_id not in found]
        if missing:
            raise ConflictError(
                "Unknown source ids: " + ", ".join(str(value) for value in missing)
            )

    async def _replace_group_sources(
        self, group_id: int, source_ids: Sequence[int]
    ) -> None:
        await self._session.execute(
            delete(KeywordGroupSourceModel).where(
                KeywordGroupSourceModel.group_id == group_id
            )
        )
        self._session.add_all(
            [
                KeywordGroupSourceModel(group_id=group_id, source_id=source_id)
                for source_id in source_ids
            ]
        )
        await self._session.flush()

    async def _source_ids(self, group_id: int) -> list[int]:
        statement = (
            select(KeywordGroupSourceModel.source_id)
            .where(KeywordGroupSourceModel.group_id == group_id)
            .order_by(KeywordGroupSourceModel.source_id)
        )
        return list((await self._session.scalars(statement)).all())

    async def _all_source_ids(
        self, group_ids: Sequence[int]
    ) -> dict[int, list[int]]:
        if not group_ids:
            return {}
        statement = (
            select(
                KeywordGroupSourceModel.group_id,
                KeywordGroupSourceModel.source_id,
            )
            .where(KeywordGroupSourceModel.group_id.in_(group_ids))
            .order_by(
                KeywordGroupSourceModel.group_id,
                KeywordGroupSourceModel.source_id,
            )
        )
        rows = (await self._session.execute(statement)).all()
        result: dict[int, list[int]] = {}
        for group_id, source_id in rows:
            result.setdefault(group_id, []).append(source_id)
        return result


def _unique(values: Sequence[int]) -> list[int]:
    return sorted({int(value) for value in values})
