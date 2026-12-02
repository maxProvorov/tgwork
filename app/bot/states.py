"""Finite-state-machine states used for text input in the bot."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class SourceForm(StatesGroup):
    telegram_identifier = State()
    rss_url = State()
    scan_since = State()
    scan_until = State()


class DialogsBrowser(StatesGroup):
    browsing = State()


class KeywordGroupForm(StatesGroup):
    creating = State()
    renaming = State()


class KeywordForm(StatesGroup):
    value = State()


class SettingsForm(StatesGroup):
    interval = State()


__all__ = [
    "DialogsBrowser",
    "KeywordForm",
    "KeywordGroupForm",
    "SettingsForm",
    "SourceForm",
]
