"""Lightweight Telethon fakes for unit tests (no session, no network)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

from telethon.errors import FloodWaitError
from telethon.tl.types import Channel, Chat, PeerChannel, PeerChat, User

from app.core.config import Settings


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    """Settings with dummy credentials; never used to open a real session."""

    values: dict[str, Any] = {
        "telegram_api_id": 123,
        "telegram_api_hash": "x" * 32,
        "telegram_session_name": str(tmp_path / "telegram"),
        "data_dir": tmp_path / "data",
        "sessions_dir": tmp_path / "sessions",
        "log_file": None,
        "_env_file": None,
    }
    values.update(overrides)
    return Settings(**values)


def make_channel(
    entity_id: int,
    title: str,
    *,
    username: str | None = None,
    megagroup: bool = False,
    broadcast: bool | None = None,
    left: bool | None = None,
    access_hash: int | None = 123456789,
) -> Channel:
    return Channel(
        id=entity_id,
        title=title,
        photo=None,
        date=None,
        megagroup=megagroup,
        broadcast=broadcast if broadcast is not None else not megagroup,
        username=username,
        left=left,
        access_hash=access_hash,
    )


def make_chat(entity_id: int, title: str, *, left: bool | None = None) -> Chat:
    return Chat(
        id=entity_id,
        title=title,
        photo=None,
        participants_count=3,
        date=None,
        version=1,
        left=left,
    )


def make_user(
    entity_id: int,
    first_name: str,
    *,
    username: str | None = None,
    bot: bool = False,
) -> User:
    return User(
        id=entity_id,
        first_name=first_name,
        username=username,
        bot=bot,
    )


def make_dialog(entity: Any, *, title: str | None = None) -> SimpleNamespace:
    resolved_title = title
    if resolved_title is None:
        resolved_title = getattr(entity, "title", None) or getattr(
            entity, "first_name", None
        )
    return SimpleNamespace(entity=entity, title=resolved_title, id=getattr(entity, "id", None))


def make_message(
    message_id: int,
    text: str | None = "Test job",
    *,
    caption: str | None = None,
    action: Any | None = None,
    out: bool = False,
    date: datetime | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=message_id,
        text=text,
        message=text,
        caption=caption,
        action=action,
        out=out,
        date=date or datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc),
    )


def _entity_key(value: Any) -> tuple[str, Any]:
    if isinstance(value, PeerChannel):
        return ("channel", int(value.channel_id))
    if isinstance(value, PeerChat):
        return ("chat", int(value.chat_id))
    if isinstance(value, str):
        return ("username", value.strip().lstrip("@").casefold())
    if isinstance(value, int):
        return ("id", value)
    return ("object", repr(value))


def entity_map(*entities: Any) -> dict[tuple[str, Any], Any]:
    """Build a mapping accepted by :class:`FakeClient`."""

    mapping: dict[tuple[str, Any], Any] = {}
    for entity in entities:
        entity_id = getattr(entity, "id", None)
        if entity_id is not None:
            mapping[("id", int(entity_id))] = entity
            if isinstance(entity, Channel):
                mapping[("channel", int(entity_id))] = entity
            elif isinstance(entity, Chat):
                mapping[("chat", int(entity_id))] = entity
        username = getattr(entity, "username", None)
        if username:
            mapping[("username", str(username).casefold())] = entity
    return mapping


class FakeClient:
    """Minimal async Telethon client used by account/adapter tests."""

    def __init__(
        self,
        *,
        authorized: bool = True,
        me: Any | None = None,
        dialogs: list[Any] | None = None,
        entities: dict[tuple[str, Any], Any] | None = None,
        entity_resolver: Callable[[Any], Any | None] | None = None,
        messages: list[Any] | None = None,
    ) -> None:
        self.authorized = authorized
        self.me = me or make_user(1, "Owner", username="owner")
        self.dialogs = list(dialogs or [])
        self.entities = dict(entities or {})
        self.entity_resolver = entity_resolver
        self.get_messages_result = list(messages or [])
        self.iter_messages_result: list[Any] = []
        self.get_messages_floods: list[int] = []
        self.iter_floods: list[int] = []

        self.connected = False
        self.connect_count = 0
        self.disconnect_count = 0
        self.connect_error: Exception | None = None
        self.auth_check_error: Exception | None = None

        self.get_entity_calls: list[Any] = []
        self.get_dialogs_calls: list[dict[str, Any]] = []
        self.get_messages_calls: list[tuple[Any, dict[str, Any]]] = []
        self.iter_messages_calls: list[tuple[Any, dict[str, Any]]] = []

    # -- lifecycle -----------------------------------------------------
    async def connect(self) -> None:
        self.connect_count += 1
        if self.connect_error is not None:
            raise self.connect_error
        self.connected = True

    async def disconnect(self) -> None:
        self.disconnect_count += 1
        self.connected = False

    def is_connected(self) -> bool:
        return self.connected

    async def is_user_authorized(self) -> bool:
        if self.auth_check_error is not None:
            raise self.auth_check_error
        return self.authorized

    async def get_me(self) -> Any | None:
        return self.me if self.authorized else None

    # -- dialogs -------------------------------------------------------
    async def get_dialogs(self, *, limit: int | None = None) -> list[Any]:
        self.get_dialogs_calls.append({"limit": limit})
        if limit is None:
            return list(self.dialogs)
        return list(self.dialogs[:limit])

    async def get_entity(self, value: Any) -> Any:
        self.get_entity_calls.append(value)
        if self.entity_resolver is not None:
            resolved = self.entity_resolver(value)
            if resolved is not None:
                return resolved
        key = _entity_key(value)
        if key in self.entities:
            return self.entities[key]
        raise ValueError(f"Cannot find any entity corresponding to {value!r}")

    # -- messages ------------------------------------------------------
    async def get_messages(self, entity: Any, **kwargs: Any) -> list[Any]:
        self.get_messages_calls.append((entity, dict(kwargs)))
        if self.get_messages_floods:
            seconds = self.get_messages_floods.pop(0)
            raise FloodWaitError(request=None, capture=seconds)
        limit = kwargs.get("limit")
        if limit is None:
            return list(self.get_messages_result)
        return list(self.get_messages_result[: int(limit)])

    def iter_messages(self, entity: Any, **kwargs: Any):
        self.iter_messages_calls.append((entity, dict(kwargs)))
        floods = self.iter_floods
        result = self.iter_messages_result
        limit = kwargs.get("limit")

        async def generator():
            if floods:
                seconds = floods.pop(0)
                raise FloodWaitError(request=None, capture=seconds)
            selected = result if limit is None else result[: int(limit)]
            for message in selected:
                yield message

        return generator()
