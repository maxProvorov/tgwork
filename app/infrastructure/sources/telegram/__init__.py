"""Telegram (Telethon / MTProto) source integration."""

from app.infrastructure.sources.telegram.account import (
    SourceIdentity,
    TelegramAccount,
)
from app.infrastructure.sources.telegram.adapter import TelegramJobSource

__all__ = ["SourceIdentity", "TelegramAccount", "TelegramJobSource"]
