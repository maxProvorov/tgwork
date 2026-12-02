"""Telethon account service: lifecycle, authorization and dialog resolution.

The service is deliberately lazy: constructing it never reads credentials,
opens a session or touches the network.  That keeps imports and most unit
tests free of configuration requirements.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from telethon import TelegramClient
from telethon.errors import (
    AuthKeyDuplicatedError,
    AuthKeyInvalidError,
    AuthKeyUnregisteredError,
    ChannelInvalidError,
    ChannelPrivateError,
    FloodWaitError,
    InviteHashExpiredError,
    InviteHashInvalidError,
    PeerIdInvalidError,
    RPCError,
    SessionExpiredError,
    SessionRevokedError,
    UnauthorizedError,
    UserDeactivatedBanError,
    UserDeactivatedError,
    UsernameInvalidError,
    UsernameNotOccupiedError,
    InputUserDeactivatedError,
)
from telethon.sessions import SQLiteSession
from telethon.tl.types import PeerChannel, PeerChat

from app.core.config import RuntimeConfigError, Settings
from app.domain.entities import Source
from app.domain.errors import (
    SourceAuthError,
    SourceError,
    SourceRateLimitError,
    SourceUnavailableError,
    ValidationError,
)
from app.domain.interfaces.source import DialogInfo
from app.infrastructure.sources.telegram.parsing import (
    READABLE_DIALOG_TYPES,
    ParsedIdentifier,
    channel_raw_id,
    classify_dialog,
    classify_entity,
    dialog_identifier,
    dialog_title,
    entity_username,
    parse_source_identifier,
)

logger = logging.getLogger(__name__)

#: Errors that mean the saved session cannot be used any more.
AUTH_ERRORS: tuple[type[BaseException], ...] = (
    UnauthorizedError,
    AuthKeyUnregisteredError,
    AuthKeyInvalidError,
    AuthKeyDuplicatedError,
    SessionRevokedError,
    SessionExpiredError,
    UserDeactivatedError,
    UserDeactivatedBanError,
    InputUserDeactivatedError,
)

_UNAUTHORIZED_MESSAGE = (
    "Сессия Telegram не авторизована. Выполните "
    "`python scripts/login_telegram.py` и повторите попытку."
)


class SourceIdentity(NamedTuple):
    """Canonical values used by ``SourceService`` when adding a dialog."""

    identifier: str
    config: dict[str, Any]
    name: str


def _rate_limit_error(seconds: int) -> SourceRateLimitError:
    error = SourceRateLimitError(
        "Telegram временно ограничил частоту запросов. "
        f"Повторите через {seconds} сек."
    )
    # Adapters/bots may use this value for their own backoff without parsing
    # the human-readable message.
    error.seconds = seconds  # type: ignore[attr-defined]
    error.retry_after_seconds = seconds  # type: ignore[attr-defined]
    return error


class TelegramAccount:
    """Lifecycle + read-only access to a personal Telegram account."""

    def __init__(
        self,
        settings: Settings,
        client_factory: Callable[[], TelegramClient] | None = None,
    ) -> None:
        self._settings = settings
        self._client_factory = client_factory
        self._client: TelegramClient | None = None
        self._connected = False
        self._lock = asyncio.Lock()
        self._logger = logger

    # ------------------------------------------------------------------
    # Client / session lifecycle
    # ------------------------------------------------------------------
    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def client(self) -> TelegramClient | None:
        """The client instance after it has been built (``None`` before)."""

        return self._client

    def _build_client(self) -> TelegramClient:
        if self._client_factory is not None:
            client = self._client_factory()
            if client is None:  # pragma: no cover - defensive
                raise SourceUnavailableError(
                    "Не удалось создать клиент Telegram: фабрика вернула None."
                )
            return client

        try:
            api_id, api_hash = self._settings.require_telegram()
        except RuntimeConfigError as exc:
            raise SourceUnavailableError(
                "Telegram-аккаунт не настроен. " + str(exc)
            ) from exc

        session_path = self._settings.telegram_session_path
        session_path.parent.mkdir(parents=True, exist_ok=True)
        client = TelegramClient(
            SQLiteSession(str(session_path)),
            api_id,
            api_hash,
        )
        # The adapter implements its own FloodWait policy, so the client must
        # not swallow flood waits silently.  Set the attribute instead of the
        # constructor keyword to keep client construction simple/testable.
        try:
            client.flood_sleep_threshold = 0
        except AttributeError:  # pragma: no cover - defensive for test doubles
            pass
        return client

    async def _is_connected(self, client: TelegramClient) -> bool:
        checker = getattr(client, "is_connected", None)
        if checker is None:
            return self._connected
        if not callable(checker):
            return bool(checker)
        result = checker()
        if inspect.isawaitable(result):
            result = await result
        self._connected = bool(result)
        return self._connected

    async def _get_client(self) -> TelegramClient:
        if self._client is None:
            self._client = self._build_client()
            # SQLiteSession creates the file during construction; restrict it
            # immediately instead of waiting for a successful connect.
            self._secure_session_file()
        return self._client

    async def connect(self) -> TelegramClient:
        """Connect once; concurrent/idempotent calls reuse the connection."""

        async with self._lock:
            client = await self._get_client()
            if await self._is_connected(client):
                self._secure_session_file()
                return client

            try:
                await client.connect()
            except SourceError:
                raise
            except FloodWaitError as exc:
                self._raise_translated(exc, action="подключении к Telegram")
            except (ConnectionError, OSError, TimeoutError) as exc:
                raise SourceUnavailableError(
                    "Не удалось подключиться к Telegram. Проверьте "
                    "интернет-соединение и повторите попытку."
                ) from exc
            except Exception as exc:
                self._raise_translated(exc, action="подключении к Telegram")

            self._connected = True
            self._secure_session_file()
            return client

    async def disconnect(self) -> None:
        """Close the Telethon connection; safe to call repeatedly."""

        async with self._lock:
            client = self._client
            if client is None:
                return
            try:
                if await self._is_connected(client):
                    await client.disconnect()
            except Exception as exc:  # pragma: no cover - shutdown best effort
                self._logger.warning(
                    "Не удалось корректно закрыть соединение с Telegram (%s).",
                    type(exc).__name__,
                )
            finally:
                self._connected = False

    async def __aenter__(self) -> TelegramAccount:
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.disconnect()

    def _secure_session_file(self) -> None:
        """Restrict the SQLite session to the owner after it appears."""

        session_file = Path(f"{self._settings.telegram_session_path}.session")
        try:
            if session_file.exists():
                os.chmod(session_file, 0o600)
        except OSError as exc:  # pragma: no cover - OS dependent
            self._logger.warning(
                "Не удалось установить права 600 на файл сессии Telegram (%s).",
                type(exc).__name__,
            )

    # ------------------------------------------------------------------
    # Authorization
    # ------------------------------------------------------------------
    async def _is_authorized(self, client: TelegramClient) -> bool:
        checker = getattr(client, "is_user_authorized", None)
        if checker is None:
            return False
        try:
            result = checker() if callable(checker) else checker
            if inspect.isawaitable(result):
                result = await result
            return bool(result)
        except AUTH_ERRORS:
            return False

    async def is_authorized(self) -> bool:
        client = await self.connect()
        return await self._is_authorized(client)

    async def ensure_authorized(self) -> TelegramClient:
        client = await self.connect()
        if not await self._is_authorized(client):
            raise SourceAuthError(_UNAUTHORIZED_MESSAGE)
        return client

    async def get_me(self) -> Any:
        """Return the authorized Telethon ``User`` entity."""

        client = await self.ensure_authorized()
        try:
            me = await client.get_me()
        except SourceError:
            raise
        except FloodWaitError as exc:
            self._raise_translated(exc, action="получении данных аккаунта")
        except AUTH_ERRORS as exc:
            raise SourceAuthError(_UNAUTHORIZED_MESSAGE) from exc
        except Exception as exc:
            self._raise_translated(exc, action="получении данных аккаунта")

        if me is None:
            raise SourceAuthError(_UNAUTHORIZED_MESSAGE)
        return me

    # ------------------------------------------------------------------
    # Dialogs
    # ------------------------------------------------------------------
    async def list_dialogs(
        self,
        *,
        limit: int = 200,
        query: str | None = None,
    ) -> list[DialogInfo]:
        """Return joined channels, supergroups and groups.

        Users, bots, left chats and anything else are skipped.  ``query`` is
        matched case-insensitively against the title and the username.
        """

        try:
            numeric_limit = int(limit)
        except (TypeError, ValueError):
            numeric_limit = 200
        if numeric_limit <= 0:
            return []
        numeric_limit = min(numeric_limit, 500)

        client = await self.ensure_authorized()
        try:
            dialogs = await client.get_dialogs(limit=numeric_limit)
        except SourceError:
            raise
        except FloodWaitError as exc:
            self._raise_translated(exc, action="чтении списка диалогов")
        except AUTH_ERRORS as exc:
            raise SourceAuthError(_UNAUTHORIZED_MESSAGE) from exc
        except Exception as exc:
            self._raise_translated(exc, action="чтении списка диалогов")

        needle = (query or "").strip().lstrip("@").casefold() or None
        result: list[DialogInfo] = []
        for dialog in dialogs or []:
            entity = getattr(dialog, "entity", None)
            if entity is None:
                continue

            dialog_type = classify_dialog(dialog)
            if dialog_type not in READABLE_DIALOG_TYPES:
                continue
            if bool(getattr(entity, "left", False)):
                continue

            username = entity_username(dialog)
            title = dialog_title(dialog)
            if needle is not None:
                haystack = " ".join(
                    part for part in (title, username or "") if part
                ).casefold()
                if needle not in haystack:
                    continue

            try:
                info = self._dialog_info(
                    entity,
                    title=title,
                    username=username,
                    dialog_type=dialog_type,
                )
            except ValidationError as exc:
                self._logger.warning(
                    "Пропускаю диалог Telegram без корректного ID (%s).",
                    type(exc).__name__,
                )
                continue
            result.append(info)

        self._logger.debug(
            "Получено диалогов Telegram: %s (запрошено %s).",
            len(result),
            numeric_limit,
        )
        return result

    async def resolve_dialog(self, identifier: str) -> DialogInfo:
        """Resolve a user supplied identifier to a readable dialog."""

        parsed = parse_source_identifier(identifier)
        client = await self.ensure_authorized()
        try:
            entity = await self._resolve_parsed(client, parsed)
        except SourceError:
            raise
        except FloodWaitError as exc:
            self._raise_translated(exc, action="поиске чата")
        except Exception as exc:
            self._raise_translated(exc, action="поиске чата")

        info = self._dialog_info(entity)
        if info.dialog_type not in READABLE_DIALOG_TYPES:
            raise ValidationError(
                "Личные чаты и боты не поддерживаются как источники. "
                "Добавьте канал, супергруппу или группу."
            )
        if not info.is_member:
            raise SourceUnavailableError(
                "Аккаунт не состоит в этом чате. Вступите в чат в Telegram и "
                "добавьте его через список диалогов."
            )
        return info

    async def get_entity_for(self, source: Source) -> Any:
        """Resolve the Telethon entity for a configured source.

        Preference order: ``config["entity_id"]`` (stable across username
        changes), then a username, then the numeric identifier.  Every
        candidate is tried so a stale config does not break collection.
        """

        config = source.config or {}

        parsed: ParsedIdentifier | None
        parsed_error: ValidationError | None = None
        try:
            parsed = parse_source_identifier(source.identifier)
        except ValidationError as exc:
            parsed = None
            parsed_error = exc

        candidates: list[int | str] = []

        raw_entity_id = config.get("entity_id")
        if raw_entity_id is not None and str(raw_entity_id).strip():
            try:
                candidates.append(int(raw_entity_id))
            except (TypeError, ValueError):
                pass

        raw_username = config.get("username")
        if not raw_username and parsed is not None:
            raw_username = parsed.username
        if raw_username:
            cleaned_username = str(raw_username).strip().lstrip("@").casefold()
            if cleaned_username:
                candidates.append(f"@{cleaned_username}")

        if parsed is not None and parsed.entity_id is not None:
            candidates.append(parsed.entity_id)

        # Preserve order while dropping duplicate representations.
        unique: list[int | str] = []
        for candidate in candidates:
            if candidate not in unique:
                unique.append(candidate)
        if not unique:
            if parsed_error is not None:
                raise parsed_error
            raise SourceUnavailableError(
                f"У Telegram-источника «{source.name}» не задан идентификатор. "
                "Укажите @username, ссылку t.me или числовой ID."
            )

        client = await self.ensure_authorized()
        last_error: Exception | None = None
        for candidate in unique:
            try:
                if isinstance(candidate, int):
                    entity = await self._resolve_numeric(
                        client, candidate, translate_flood=False
                    )
                elif str(candidate).lstrip("-").isdigit():
                    entity = await self._resolve_numeric(
                        client, int(candidate), translate_flood=False
                    )
                else:
                    entity = await self._resolve_username(
                        client, str(candidate), translate_flood=False
                    )
            except (SourceAuthError, SourceRateLimitError):
                raise
            except FloodWaitError:
                # The adapter owns the FloodWait retry policy and will retry
                # the whole operation (including resolution) once.
                raise
            except SourceError as exc:
                last_error = exc
                continue
            except Exception as exc:
                last_error = exc
                continue

            if entity is None:  # pragma: no cover - defensive
                continue

            dialog_type = classify_entity(entity)
            if dialog_type not in READABLE_DIALOG_TYPES:
                last_error = SourceUnavailableError(
                    "Личные чаты и боты не поддерживаются как источники. "
                    "Добавьте канал, супергруппу или группу."
                )
                continue

            if bool(getattr(entity, "left", False)):
                last_error = SourceUnavailableError(
                    "Аккаунт не состоит в этом чате. Вступите в чат в Telegram "
                    "и добавьте его через список диалогов."
                )
                continue

            self._logger.debug(
                "Telegram-источник %s (%s) -> entity id=%s.",
                source.name,
                source.id,
                getattr(entity, "id", None),
            )
            return entity

        message = (
            f"Не удалось найти Telegram-чат «{source.name}» "
            f"({source.identifier!r}). Проверьте @username/ID и убедитесь, "
            "что аккаунт состоит в чате; для приватного чата вступите в него "
            "и добавьте источник через список диалогов."
        )
        raise SourceUnavailableError(message) from last_error

    # ------------------------------------------------------------------
    # Source helpers
    # ------------------------------------------------------------------
    def build_source_identity(
        self, dialog: DialogInfo | Any
    ) -> SourceIdentity:
        """Build ``identifier/config/name`` for ``SourceService``."""

        if isinstance(dialog, DialogInfo):
            info = dialog
        else:
            entity = getattr(dialog, "entity", None)
            info = self._dialog_info(
                entity if entity is not None else dialog,
                dialog_type=classify_dialog(dialog),
            )

        config: dict[str, Any] = {
            "entity_id": info.entity_id,
            "dialog_type": info.dialog_type,
            "username": info.username,
        }
        return SourceIdentity(
            identifier=info.identifier,
            config=config,
            name=info.title,
        )

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _dialog_info(
        self,
        entity: Any,
        *,
        title: str | None = None,
        username: str | None = None,
        dialog_type: str | None = None,
    ) -> DialogInfo:
        entity_id = getattr(entity, "id", None)
        if entity_id is None:
            raise ValidationError("У диалога Telegram отсутствует идентификатор.")
        try:
            numeric_id = int(entity_id)
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                "У диалога Telegram некорректный идентификатор."
            ) from exc

        resolved_type = dialog_type or classify_entity(entity)
        resolved_username = username or entity_username(entity)
        return DialogInfo(
            identifier=dialog_identifier(entity),
            title=title or dialog_title(entity),
            dialog_type=resolved_type,
            entity_id=numeric_id,
            username=resolved_username,
            is_member=not bool(getattr(entity, "left", False)),
        )

    async def _resolve_parsed(
        self,
        client: TelegramClient,
        parsed: ParsedIdentifier,
        *,
        translate_flood: bool = True,
    ) -> Any:
        if parsed.entity_id is not None:
            return await self._resolve_numeric(
                client, parsed.entity_id, translate_flood=translate_flood
            )
        if parsed.username:
            return await self._resolve_username(
                client, parsed.username, translate_flood=translate_flood
            )
        raise ValidationError(
            "Укажите @username, ссылку t.me/... или числовой ID чата."
        )

    async def _resolve_username(
        self,
        client: TelegramClient,
        username: str,
        *,
        translate_flood: bool = True,
    ) -> Any:
        cleaned = str(username).strip().lstrip("@")
        if not cleaned:
            raise ValidationError("Пустой username Telegram.")
        try:
            return await client.get_entity(f"@{cleaned}")
        except SourceError:
            raise
        except FloodWaitError as exc:
            if translate_flood:
                self._raise_translated(exc, action="поиске чата")
            raise
        except AUTH_ERRORS as exc:
            raise SourceAuthError(_UNAUTHORIZED_MESSAGE) from exc
        except (UsernameNotOccupiedError, UsernameInvalidError) as exc:
            raise SourceUnavailableError(
                f"Telegram-чат @{cleaned} не найден. Проверьте username."
            ) from exc
        except Exception as exc:
            raise SourceUnavailableError(
                f"Telegram-чат @{cleaned} не найден или недоступен. "
                "Проверьте username и что аккаунт состоит в чате."
            ) from exc

    async def _resolve_numeric(
        self,
        client: TelegramClient,
        value: int,
        *,
        translate_flood: bool = True,
    ) -> Any:
        """Resolve numeric IDs, falling back to a Peer when needed.

        Telethon can resolve marked IDs only if the access hash is cached.
        ``PeerChannel(raw_id)``/``PeerChat(raw_id)`` lets Telethon use the
        session cache instead of guessing the entity type.
        """

        try:
            entity = await client.get_entity(int(value))
        except SourceError:
            raise
        except FloodWaitError as exc:
            if translate_flood:
                self._raise_translated(exc, action="поиске чата")
            raise
        except AUTH_ERRORS as exc:
            raise SourceAuthError(_UNAUTHORIZED_MESSAGE) from exc
        except Exception:
            # The marked ID may not resolve without a cached access hash; try
            # the typed peer below.
            pass
        else:
            # A positive ID can accidentally resolve to a User (user/chat IDs
            # live in different namespaces).  Sources are channels/groups, so
            # try the typed peers before rejecting the numeric ID.
            if not (int(value) > 0 and classify_entity(entity) == "user"):
                return entity

        raw_id = channel_raw_id(value)
        if raw_id is None:
            raise SourceUnavailableError(
                f"Некорректный числовой ID Telegram: {value}."
            )

        numeric_value = int(value)
        if numeric_value < 0 and abs(numeric_value) < 1_000_000_000_000:
            peers: list[Any] = [PeerChat(raw_id)]
        elif numeric_value < 0:
            peers = [PeerChannel(raw_id)]
        else:
            # Positive raw IDs are ambiguous between users, basic groups and
            # channels.  Try the channel form first (the common source type),
            # then the basic-group form.
            peers = [PeerChannel(raw_id), PeerChat(raw_id)]

        last_error: Exception | None = None
        for peer in peers:
            try:
                return await client.get_entity(peer)
            except SourceError:
                raise
            except FloodWaitError as exc:
                if translate_flood:
                    self._raise_translated(exc, action="поиске чата")
                raise
            except AUTH_ERRORS as exc:
                raise SourceAuthError(_UNAUTHORIZED_MESSAGE) from exc
            except Exception as exc:
                last_error = exc
                continue

        raise SourceUnavailableError(
            f"Не удалось найти Telegram-чат по ID {value}. "
            "Убедитесь, что аккаунт состоит в чате; для приватного чата "
            "вступите в него и добавьте источник через список диалогов."
        ) from last_error

    def _raise_translated(self, exc: Exception, *, action: str) -> None:
        """Translate Telethon errors into domain source errors."""

        if isinstance(exc, FloodWaitError):
            seconds = max(0, int(getattr(exc, "seconds", 0) or 0))
            raise _rate_limit_error(seconds) from exc

        if isinstance(exc, AUTH_ERRORS):
            raise SourceAuthError(_UNAUTHORIZED_MESSAGE) from exc

        if isinstance(exc, (ChannelPrivateError, InviteHashExpiredError, InviteHashInvalidError)):
            raise SourceUnavailableError(
                "Чат приватный или недоступен: аккаунт не состоит в нём. "
                "Вступите в чат в Telegram и добавьте его через список диалогов."
            ) from exc

        if isinstance(
            exc,
            (
                UsernameNotOccupiedError,
                UsernameInvalidError,
                PeerIdInvalidError,
                ChannelInvalidError,
            ),
        ):
            raise SourceUnavailableError(
                "Telegram-чат не найден. Проверьте @username/ID и что аккаунт "
                "состоит в чате."
            ) from exc

        if isinstance(exc, (ConnectionError, OSError, TimeoutError)):
            raise SourceUnavailableError(
                "Нет соединения с Telegram. Проверьте интернет-соединение и "
                "повторите попытку."
            ) from exc

        if isinstance(exc, RPCError):
            raise SourceUnavailableError(
                f"Telegram вернул ошибку при {action}. Повторите позже."
            ) from exc

        raise SourceUnavailableError(
            f"Не удалось выполнить {action} в Telegram "
            f"({type(exc).__name__}). Повторите позже."
        ) from exc


__all__ = ["AUTH_ERRORS", "SourceIdentity", "TelegramAccount"]
