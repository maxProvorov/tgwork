"""SQLAlchemy models.

Importing this package registers every model on ``Base.metadata`` before
Alembic or ``Database.create_all()`` runs.
"""

from app.infrastructure.database.models.base import Base
from app.infrastructure.database.models.collection_run import CollectionRunModel
from app.infrastructure.database.models.job import JobModel
from app.infrastructure.database.models.keyword import (
    KeywordGroupModel,
    KeywordGroupSourceModel,
    KeywordModel,
)
from app.infrastructure.database.models.settings import SETTINGS_ID, AppSettingsModel
from app.infrastructure.database.models.source import SourceModel

__all__ = [
    "Base",
    "CollectionRunModel",
    "JobModel",
    "KeywordGroupModel",
    "KeywordGroupSourceModel",
    "KeywordModel",
    "SETTINGS_ID",
    "AppSettingsModel",
    "SourceModel",
]
