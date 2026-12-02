"""Alembic environment.

The URL is provided by ``Database.migrate()`` through
``config.set_main_option("sqlalchemy.url", ...)``.  Alembic runs the
synchronous SQLite driver here; the application itself uses aiosqlite.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.infrastructure.database.models import Base  # noqa: E402

config = context.config
target_metadata = Base.metadata


def _database_url() -> str:
    """Programmatic URL wins; otherwise use the application configuration."""
    url = (config.get_main_option("sqlalchemy.url") or "").strip()
    if not url:
        from sqlalchemy.engine import make_url

        from app.core.config import get_settings

        parsed = make_url(get_settings().resolved_database_url)
        if parsed.drivername == "sqlite+aiosqlite":
            parsed = parsed.set(drivername="sqlite")
        url = parsed.render_as_string(hide_password=False)
    return url


def run_migrations_offline() -> None:
    """Run migrations without a DB connection (``--sql`` mode)."""
    url = _database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a real database."""
    url = _database_url()
    connectable = create_engine(url, poolclass=pool.NullPool)
    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                render_as_batch=True,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
        _secure_sqlite_file(url)
    finally:
        connectable.dispose()


def _secure_sqlite_file(url: str) -> None:
    """Match the application's 0600 permissions for a CLI-created SQLite file."""
    try:
        parsed = make_url(url)
    except Exception:  # pragma: no cover - defensive
        return
    if not parsed.drivername.startswith("sqlite"):
        return
    database = parsed.database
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


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
