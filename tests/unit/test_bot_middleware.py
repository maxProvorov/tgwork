"""Unit tests for the owner-only middleware."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pytest

from app.bot.middlewares.owner import OwnerOnlyMiddleware, REFUSAL_TEXT

OWNER_ID = 100500


@dataclass
class FakeUser:
    id: int


class FakeMessage:
    def __init__(self, user: FakeUser | None) -> None:
        self.from_user = user
        self.answers: list[tuple[str, dict]] = []

    async def answer(self, text: str, **kwargs) -> None:
        self.answers.append((text, kwargs))


class FakeCallback:
    def __init__(self, user: FakeUser | None) -> None:
        self.from_user = user
        self.chat_instance = "test-instance"
        self.answers: list[tuple[str | None, dict]] = []

    async def answer(self, text: str | None = None, **kwargs) -> None:
        self.answers.append((text, kwargs))


def make_handler(calls: list[tuple]) -> object:
    async def handler(event, data):
        calls.append((event, data))
        return "handled"

    return handler


@pytest.mark.asyncio
async def test_owner_message_reaches_handler() -> None:
    middleware = OwnerOnlyMiddleware(OWNER_ID)
    event = FakeMessage(FakeUser(OWNER_ID))
    calls: list[tuple] = []

    result = await middleware(make_handler(calls), event, {"services": "x"})

    assert result == "handled"
    assert len(calls) == 1
    assert event.answers == []


@pytest.mark.asyncio
async def test_foreign_message_is_refused_and_handler_is_not_called(
    caplog: pytest.LogCaptureFixture,
) -> None:
    middleware = OwnerOnlyMiddleware(OWNER_ID)
    event = FakeMessage(FakeUser(42))
    calls: list[tuple] = []

    with caplog.at_level(logging.WARNING):
        result = await middleware(make_handler(calls), event, {})

    assert result is None
    assert calls == []
    assert event.answers
    assert event.answers[0][0] == REFUSAL_TEXT
    assert "42" in caplog.text


@pytest.mark.asyncio
async def test_update_without_from_user_is_ignored() -> None:
    middleware = OwnerOnlyMiddleware(OWNER_ID)
    event = FakeMessage(None)
    calls: list[tuple] = []

    result = await middleware(make_handler(calls), event, {})

    assert result is None
    assert calls == []
    assert event.answers == []


@pytest.mark.asyncio
async def test_owner_callback_reaches_handler() -> None:
    middleware = OwnerOnlyMiddleware(OWNER_ID)
    event = FakeCallback(FakeUser(OWNER_ID))
    calls: list[tuple] = []

    result = await middleware(make_handler(calls), event, {})

    assert result == "handled"
    assert len(calls) == 1
    assert event.answers == []


@pytest.mark.asyncio
async def test_foreign_callback_is_refused_with_alert() -> None:
    middleware = OwnerOnlyMiddleware(OWNER_ID)
    event = FakeCallback(FakeUser(7))
    calls: list[tuple] = []

    result = await middleware(make_handler(calls), event, {})

    assert result is None
    assert calls == []
    assert event.answers == [(REFUSAL_TEXT, {"show_alert": True})]


@pytest.mark.asyncio
async def test_middleware_does_not_crash_when_refusal_fails() -> None:
    class BrokenCallback(FakeCallback):
        async def answer(self, text: str | None = None, **kwargs) -> None:
            raise RuntimeError("telegram is down")

    middleware = OwnerOnlyMiddleware(OWNER_ID)
    event = BrokenCallback(FakeUser(1))
    calls: list[tuple] = []

    result = await middleware(make_handler(calls), event, {})

    assert result is None
    assert calls == []
