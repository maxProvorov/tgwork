"""Configuration tests: relative paths and timezone handling."""

from __future__ import annotations

import os
import time
from pathlib import Path

from app.core.config import PROJECT_ROOT, Settings, apply_timezone


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "bot_token": "123456:TEST",
        "owner_user_id": 1,
    }
    values.update(overrides)
    return Settings(**values)


def test_relative_database_url_is_resolved_from_project_root() -> None:
    settings = _settings(database_url="sqlite+aiosqlite:///data/custom.db")

    assert settings.resolved_database_url == (
        f"sqlite+aiosqlite:///{PROJECT_ROOT / 'data' / 'custom.db'}"
    )


def test_absolute_and_memory_database_urls_are_unchanged() -> None:
    absolute = "sqlite+aiosqlite:////tmp/aggregator.db"
    memory = "sqlite+aiosqlite:///:memory:"

    assert _settings(database_url=absolute).resolved_database_url == absolute
    assert _settings(database_url=memory).resolved_database_url == memory


def test_apply_timezone_validates_and_sets_tz(monkeypatch) -> None:
    original = os.environ.get("TZ")
    try:
        assert apply_timezone("Europe/Moscow") is True
        assert os.environ["TZ"] == "Europe/Moscow"
        assert apply_timezone("Not/A-Timezone") is False
        assert os.environ["TZ"] == "Europe/Moscow"
    finally:
        if original is None:
            monkeypatch.delenv("TZ", raising=False)
        else:
            monkeypatch.setenv("TZ", original)
        if hasattr(time, "tzset"):
            time.tzset()


def test_data_and_log_paths_are_project_relative(tmp_path: Path) -> None:
    settings = _settings(data_dir=tmp_path, log_file=None)

    assert settings.data_dir == tmp_path
    assert settings.log_file is None
    assert settings.resolved_database_url.endswith("aggregator.db")
