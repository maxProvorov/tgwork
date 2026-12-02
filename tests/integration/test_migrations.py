"""Integration tests for Alembic migrations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError

from app.domain.entities import Job, Source, SourceType, utcnow
from app.infrastructure.database import Database
from app.infrastructure.database.models import Base, JobModel, SourceModel

EXPECTED_TABLES = {
    "sources",
    "jobs",
    "keyword_groups",
    "keywords",
    "keyword_group_sources",
    "app_settings",
    "collection_runs",
}

EXPECTED_INDEXES = {
    "sources": {"ix_sources_is_active"},
    "jobs": {
        "ix_jobs_status_collected_at",
        "ix_jobs_source_id",
        "ix_jobs_published_at",
    },
    "keywords": {"ix_keywords_group_id"},
    "collection_runs": {"ix_collection_runs_source_started_at"},
}


def _database_url(path: Path) -> str:
    return f"sqlite+aiosqlite:///{path}"


async def _inspect_table_names(database: Database) -> list[str]:
    async with database.engine.connect() as connection:
        return await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).get_table_names()
        )


async def _inspect_columns(
    database: Database, table: str
) -> list[dict[str, Any]]:
    async with database.engine.connect() as connection:
        return await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).get_columns(table)
        )


async def _inspect_indexes(
    database: Database, table: str
) -> list[dict[str, Any]]:
    async with database.engine.connect() as connection:
        return await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).get_indexes(table)
        )


async def _inspect_foreign_keys(
    database: Database, table: str
) -> list[dict[str, Any]]:
    async with database.engine.connect() as connection:
        return await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).get_foreign_keys(table)
        )


async def _alembic_version(database: Database) -> list[str]:
    async with database.engine.connect() as connection:
        result = await connection.exec_driver_sql(
            "SELECT version_num FROM alembic_version"
        )
        return [row[0] for row in result]


async def test_migrate_from_fresh_temp_file_independent_of_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A nested path proves Database creates missing parent directories.
    database_path = tmp_path / "nested" / "aggregator.db"
    database = Database(_database_url(database_path))
    try:
        # Migrations must not depend on the process working directory.
        monkeypatch.chdir(tmp_path)
        await database.migrate()

        assert database_path.exists()

        tables = await _inspect_table_names(database)
        assert EXPECTED_TABLES.issubset(set(tables))
        assert "alembic_version" in tables
        assert await _alembic_version(database) == ["0001"]

        # upgrade head is idempotent.
        await database.migrate()
        assert await _alembic_version(database) == ["0001"]
    finally:
        await database.dispose()


async def test_migrated_schema_matches_model_metadata(tmp_path: Path) -> None:
    database = Database(_database_url(tmp_path / "schema.db"))
    try:
        await database.migrate()

        for table_name, table in Base.metadata.tables.items():
            reflected_columns = await _inspect_columns(database, table_name)
            columns = {column["name"]: column for column in reflected_columns}
            assert set(columns) == set(table.columns.keys()), table_name

            for column in table.columns:
                reflected = columns[column.name]
                if column.primary_key:
                    continue
                assert bool(reflected["nullable"]) is bool(column.nullable), (
                    table_name,
                    column.name,
                )

        for table_name, expected_indexes in EXPECTED_INDEXES.items():
            reflected_indexes = {
                index["name"] for index in await _inspect_indexes(database, table_name)
            }
            assert expected_indexes.issubset(reflected_indexes), table_name

        job_foreign_keys = await _inspect_foreign_keys(database, "jobs")
        assert len(job_foreign_keys) == 1
        assert job_foreign_keys[0]["referred_table"] == "sources"
        assert job_foreign_keys[0]["options"].get("ondelete") == "CASCADE"

        run_foreign_keys = await _inspect_foreign_keys(database, "collection_runs")
        assert run_foreign_keys[0]["options"].get("ondelete") == "CASCADE"

        keyword_foreign_keys = await _inspect_foreign_keys(database, "keywords")
        assert keyword_foreign_keys[0]["options"].get("ondelete") == "CASCADE"

        link_foreign_keys = await _inspect_foreign_keys(
            database, "keyword_group_sources"
        )
        assert len(link_foreign_keys) == 2
        assert all(
            foreign_key["options"].get("ondelete") == "CASCADE"
            for foreign_key in link_foreign_keys
        )
    finally:
        await database.dispose()


async def test_migrated_database_enforces_foreign_keys(tmp_path: Path) -> None:
    database = Database(_database_url(tmp_path / "constraints.db"))
    try:
        await database.migrate()
        async with database.session_factory() as session:
            session.add(
                JobModel(
                    source_id=404,
                    title="Orphan",
                    description="Source does not exist",
                    content_hash="b" * 64,
                    status="new",
                    job_type="vacancy",
                    matched_keywords=[],
                    is_notified=False,
                    collected_at=utcnow(),
                    created_at=utcnow(),
                )
            )
            with pytest.raises(IntegrityError):
                await session.flush()
    finally:
        await database.dispose()


async def test_migrated_database_accepts_repository_writes(tmp_path: Path) -> None:
    database = Database(_database_url(tmp_path / "writes.db"))
    try:
        await database.migrate()

        async with database.uow() as uow:
            source = await uow.sources.add(
                Source(
                    name="RSS",
                    source_type=SourceType.RSS,
                    identifier="https://example.test/feed.xml",
                )
            )
            assert source.id is not None
            await uow.commit()

        job = Job(
            source_id=source.id,
            title="Vacancy",
            description="Description",
            content_hash="c" * 64,
            external_id="1",
        )
        async with database.uow() as uow:
            stored = await uow.jobs.add(job)
            assert stored is not None and stored.id is not None
            await uow.commit()

        async with database.session_factory() as session:
            assert int(
                await session.scalar(
                    select(func.count()).select_from(SourceModel)
                )
                or 0
            ) == 1
    finally:
        await database.dispose()
