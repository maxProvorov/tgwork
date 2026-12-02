"""SQLAlchemy persistence layer.

Public entry point used by the composition root: ``Database``.
"""

from app.infrastructure.database.database import Database
from app.infrastructure.database.models import Base
from app.infrastructure.database.repositories import (
    SqlAlchemyCollectionRunRepository,
    SqlAlchemyJobRepository,
    SqlAlchemyKeywordRepository,
    SqlAlchemySettingsRepository,
    SqlAlchemySourceRepository,
)
from app.infrastructure.database.uow import SqlAlchemyUnitOfWork

__all__ = [
    "Base",
    "Database",
    "SqlAlchemyCollectionRunRepository",
    "SqlAlchemyJobRepository",
    "SqlAlchemyKeywordRepository",
    "SqlAlchemySettingsRepository",
    "SqlAlchemySourceRepository",
    "SqlAlchemyUnitOfWork",
]
