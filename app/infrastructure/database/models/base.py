"""Declarative base and metadata conventions for the persistence layer."""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# Stable constraint names make SQLite batch migrations and autogenerate
# diffs predictable.  Explicit names in models always take precedence.
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Base class for all ORM models.

    ``Base.metadata`` is the target metadata used by Alembic migrations.
    """

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
