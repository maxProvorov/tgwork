"""Database engine, session factory and migration runner."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from sqlalchemy import event, make_url
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.domain.interfaces.repositories import UnitOfWork
from app.infrastructure.database.models import Base
from app.infrastructure.database.uow import SqlAlchemyUnitOfWork

PROJECT_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = PROJECT_ROOT / "alembic.ini"
ALEMBIC_DIR = PROJECT_ROOT / "alembic"


class Database:
    """Owns the async engine and creates units of work.

    ``database_url`` is an async SQLAlchemy URL, for example
    ``sqlite+aiosqlite:////home/user/data/aggregator.db``.
    """

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        url = make_url(database_url)
        self._is_sqlite = url.drivername.startswith("sqlite")
        if self._is_sqlite:
            _ensure_sqlite_directory(url)

        engine_kwargs: dict[str, Any] = {}
        if self._is_sqlite:
            engine_kwargs["connect_args"] = {"timeout": 30}
            if not url.database or url.database == ":memory:":
                # A shared in-memory database must reuse the same connection.
                engine_kwargs["poolclass"] = StaticPool

        self.engine: AsyncEngine = create_async_engine(database_url, **engine_kwargs)
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self.engine,
            expire_on_commit=False,
        )
        if self._is_sqlite:
            event.listen(
                self.engine.sync_engine,
                "connect",
                self._configure_sqlite_connection,
            )
            event.listen(
                self.engine.sync_engine,
                "begin",
                self._begin_sqlite_transaction,
            )

    @staticmethod
    def _configure_sqlite_connection(
        dbapi_connection: Any, _connection_record: Any
    ) -> None:
        """Enable foreign keys and disable pysqlite's implicit BEGIN.

        pysqlite (and therefore aiosqlite) does not open a transaction before
        DML by default.  Without an explicit ``BEGIN``, ``RELEASE SAVEPOINT``
        commits the transaction at the SQLite level, which breaks the
        savepoint-based deduplication in ``JobRepository.add``.  SQLAlchemy
        emits ``BEGIN`` via the ``begin`` event below instead.
        """
        dbapi_connection.isolation_level = None
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

    @staticmethod
    def _begin_sqlite_transaction(connection: Any) -> None:
        connection.exec_driver_sql("BEGIN")

    def uow(self) -> UnitOfWork:
        """Return a new unit of work with its own session."""
        return SqlAlchemyUnitOfWork(self.session_factory)

    async def migrate(self) -> None:
        """Apply Alembic migrations up to ``head``.

        Alembic itself is synchronous, so the upgrade runs in a worker thread
        to keep the event loop responsive during application startup.
        """
        await asyncio.to_thread(self._run_migrations)
        self._secure_database_file()

    async def create_all(self) -> None:
        """Create the schema directly from metadata (tests/bootstrap)."""
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self._secure_database_file()

    async def dispose(self) -> None:
        await self.engine.dispose()

    def _secure_database_file(self) -> None:
        """Restrict a local SQLite file to the current user.

        The database contains private job descriptions and feed URLs.  The
        session file is already forced to 0600; keep the database consistent.
        """
        if not self._is_sqlite:
            return
        database = make_url(self.database_url).database
        if not database or database == ":memory:" or database.startswith("file:"):
            return
        path = Path(database)
        if not path.is_absolute():
            path = Path.cwd() / path
        try:
            if path.exists():
                os.chmod(path, 0o600)
        except OSError:  # pragma: no cover - permissions are OS dependent
            pass

    def _run_migrations(self) -> None:
        # Imported lazily: importing the application must not require Alembic
        # to configure itself, and the sync migration path is used only here.
        from alembic import command
        from alembic.config import Config

        config = Config(str(ALEMBIC_INI))
        config.set_main_option("script_location", str(ALEMBIC_DIR))
        config.set_main_option("sqlalchemy.url", self._migration_url())
        command.upgrade(config, "head")

    def _migration_url(self) -> str:
        """Return a synchronous URL for Alembic's offline/online migrations."""
        url = make_url(self.database_url)
        if url.drivername == "sqlite+aiosqlite":
            url = url.set(drivername="sqlite")
        return url.render_as_string(hide_password=False)


def _ensure_sqlite_directory(url: URL) -> None:
    """Create the parent directory of a file-backed SQLite database."""
    if not url.drivername.startswith("sqlite"):
        return
    database = url.database
    if not database or database == ":memory:" or database.startswith("file:"):
        return
    path = Path(database)
    if not path.is_absolute():
        path = Path.cwd() / path
    path.parent.mkdir(parents=True, exist_ok=True)
