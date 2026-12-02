"""Application configuration loaded from environment / .env."""

from __future__ import annotations

import os
import time
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class RuntimeConfigError(RuntimeError):
    """Raised when the app cannot start because credentials are missing."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Telegram Job Aggregator"

    # --- Telegram user account (Telethon / MTProto) -----------------------
    telegram_api_id: int | None = None
    telegram_api_hash: SecretStr | None = None
    telegram_phone: str | None = None
    telegram_session_name: str = "sessions/telegram"
    telegram_initial_limit: int = Field(default=30, ge=1, le=200)

    # --- Management bot (aiogram / Bot API) -------------------------------
    bot_token: SecretStr | None = None
    owner_user_id: int | None = None

    # --- Storage -----------------------------------------------------------
    database_url: str | None = None
    data_dir: Path = Path("data")
    sessions_dir: Path = Path("sessions")

    # --- Collector ---------------------------------------------------------
    default_interval_minutes: int = Field(default=30, ge=5, le=1440)
    collector_limit_per_source: int = Field(default=50, ge=1, le=500)
    collector_pause_seconds: float = Field(default=1.0, ge=0, le=60)
    telegram_flood_sleep_threshold: int = Field(default=60, ge=0, le=600)
    http_timeout_seconds: float = Field(default=20.0, ge=3, le=120)
    http_user_agent: str = (
        "tg-job-aggregator/1.0 (personal local use; +https://github.com/)"
    )
    notification_max_description_chars: int = Field(default=700, ge=100, le=3000)
    timezone: str | None = None

    # --- Logging -----------------------------------------------------------
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_file: Path | None = Path("data/logs/aggregator.log")

    @field_validator("data_dir", "sessions_dir", mode="before")
    @classmethod
    def _relative_to_project(cls, value: object) -> object:
        if value is None:
            return value
        path = Path(str(value))
        return path if path.is_absolute() else PROJECT_ROOT / path

    @field_validator("log_file", mode="before")
    @classmethod
    def _log_file_path(cls, value: object) -> object:
        if value in (None, ""):
            return None
        path = Path(str(value))
        return path if path.is_absolute() else PROJECT_ROOT / path

    @property
    def resolved_database_url(self) -> str:
        if not self.database_url:
            return f"sqlite+aiosqlite:///{self.data_dir / 'aggregator.db'}"
        return _resolve_relative_sqlite_url(self.database_url)

    @property
    def telegram_session_path(self) -> Path:
        """Absolute path without the SQLite suffix (Telethon appends it)."""
        path = Path(self.telegram_session_name)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        if path.suffix == ".session":
            path = path.with_suffix("")
        return path

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "logs").mkdir(parents=True, exist_ok=True)
        self.telegram_session_path.parent.mkdir(parents=True, exist_ok=True)

    def require_bot(self) -> tuple[str, int]:
        if not self.bot_token or not self.bot_token.get_secret_value().strip():
            raise RuntimeConfigError(
                "BOT_TOKEN is not set. Create a bot with @BotFather and put the "
                "token into .env (see .env.example)."
            )
        if not self.owner_user_id:
            raise RuntimeConfigError(
                "OWNER_USER_ID is not set. Send /start to @userinfobot and put "
                "your numeric Telegram ID into .env."
            )
        return self.bot_token.get_secret_value().strip(), self.owner_user_id

    def require_telegram(self) -> tuple[int, str]:
        if not self.telegram_api_id or not self.telegram_api_hash:
            raise RuntimeConfigError(
                "TELEGRAM_API_ID and TELEGRAM_API_HASH are required for reading "
                "the user's Telegram account. Create an application at "
                "https://my.telegram.org and fill them in .env."
            )
        api_hash = self.telegram_api_hash.get_secret_value().strip()
        if not api_hash:
            raise RuntimeConfigError("TELEGRAM_API_HASH is empty.")
        return self.telegram_api_id, api_hash

    def secrets(self) -> list[str]:
        values: list[str] = []
        if self.bot_token:
            values.append(self.bot_token.get_secret_value())
        if self.telegram_api_hash:
            values.append(self.telegram_api_hash.get_secret_value())
        return [v for v in values if v]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    """Used by tests after changing environment variables."""
    get_settings.cache_clear()


def _resolve_relative_sqlite_url(url: str) -> str:
    """Resolve a relative SQLite path from the project root, not the cwd.

    ``sqlite+aiosqlite:///./data/app.db`` must keep working regardless of
    where ``python -m app.main`` was started from.  Absolute paths and
    in-memory URLs are returned unchanged.
    """
    if not url.startswith("sqlite"):
        return url
    marker = ":///"
    if marker not in url:
        return url
    prefix, path = url.split(marker, 1)
    if not path or path == ":memory:" or path.startswith("/"):
        return url
    if path.startswith("file:"):
        return url
    return f"{prefix}{marker}{PROJECT_ROOT / path}"


def apply_timezone(name: str | None) -> bool:
    """Apply the configured IANA timezone process-wide.

    APScheduler already receives the zone explicitly; setting ``TZ`` also makes
    ``datetime.astimezone()`` (used for message dates) and log timestamps agree
    with it.  Returns ``False`` when the name is unknown or unsupported.
    """
    if not name:
        return False
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    os.environ["TZ"] = name
    if hasattr(time, "tzset"):
        time.tzset()
    return True

