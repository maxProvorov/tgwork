"""Pure helpers for Telegram identifiers, dialogs and messages.

The module intentionally has no Telethon imports: the functions are used by
the account service, the adapter and unit tests, and must remain usable with
lightweight fake objects.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.domain.errors import ValidationError

# Telegram usernames are case-insensitive and may be 4 characters long for
# collectible/legacy names; the standard upper bound is 32.
_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")

# t.me/username, t.me/s/username, telegram.me/username, optional scheme and
# www, optional trailing slash.
_TME_URL_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?(?:t|telegram)\.me/"
    r"(?:s/)?(?P<username>[A-Za-z][A-Za-z0-9_]{3,31})/?$",
    re.IGNORECASE,
)

# Invite links are not readable with MTProto unless the account has already
# joined the chat and has its access hash.
_TME_INVITE_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?(?:t|telegram)\.me/"
    r"(?:\+|joinchat(?:/|$))\S*$",
    re.IGNORECASE,
)
_TG_INVITE_RE = re.compile(r"^tg://join\?(?:\S*)$", re.IGNORECASE)

_NUMERIC_RE = re.compile(r"^-?\d+$")

# Paths reserved by Telegram that must not be treated as usernames when they
# arrive without an explicit ``@``.
_RESERVED_USERNAMES = frozenset(
    {
        "addstickers",
        "addemoji",
        "c",
        "confirmphone",
        "iv",
        "joinchat",
        "login",
        "proxy",
        "setlanguage",
        "share",
        "socks",
    }
)

_EMPTY_MESSAGE = (
    "Укажите @username, ссылку вида https://t.me/username или числовой ID чата."
)
_INVITE_MESSAGE = (
    "Ссылки-приглашения (t.me/+…, t.me/joinchat/…, tg://join?…) нельзя читать "
    "напрямую: аккаунт должен уже состоять в чате. Вступите в чат в Telegram, "
    "дождитесь его появления в списке диалогов и добавьте источник через "
    "список диалогов."
)
_INVALID_MESSAGE = (
    "Не удалось распознать Telegram-идентификатор «{value}». Укажите @username, "
    "ссылку https://t.me/username (или https://t.me/s/username) либо числовой "
    "ID вида -1001234567890."
)

_DIALOG_TYPE_CHANNEL = "channel"
_DIALOG_TYPE_SUPERGROUP = "supergroup"
_DIALOG_TYPE_GROUP = "group"
_DIALOG_TYPE_USER = "user"
_DIALOG_TYPE_UNKNOWN = "unknown"

DIALOG_TYPES = frozenset(
    {
        _DIALOG_TYPE_CHANNEL,
        _DIALOG_TYPE_SUPERGROUP,
        _DIALOG_TYPE_GROUP,
        _DIALOG_TYPE_USER,
        _DIALOG_TYPE_UNKNOWN,
    }
)

#: Dialog types that can be used as a source.
READABLE_DIALOG_TYPES = frozenset(
    {_DIALOG_TYPE_CHANNEL, _DIALOG_TYPE_SUPERGROUP, _DIALOG_TYPE_GROUP}
)


@dataclass(frozen=True, slots=True)
class ParsedIdentifier:
    """Result of normalising one user supplied Telegram identifier."""

    canonical: str
    username: str | None = None
    entity_id: int | None = None

    @property
    def is_numeric(self) -> bool:
        return self.entity_id is not None


def _invalid(raw: str) -> ValidationError:
    value = raw.strip()
    if len(value) > 80:
        value = value[:77] + "…"
    return ValidationError(_INVALID_MESSAGE.format(value=value or "—"))


def parse_source_identifier(value: str | None) -> ParsedIdentifier:
    """Normalise ``@name``, t.me links and numeric IDs.

    Returns a canonical identifier (``@username`` or a decimal ID) so the same
    chat cannot be added twice in different notations.  Invite links are
    rejected with an explanation because MTProto cannot read them unless the
    account is already a member and knows the entity.
    """

    if isinstance(value, int) and not isinstance(value, bool):
        raw = str(value)
    else:
        raw = str(value or "").strip()
    if not raw:
        raise ValidationError(_EMPTY_MESSAGE)

    if any(char.isspace() for char in raw):
        raise _invalid(raw)

    if _TME_INVITE_RE.match(raw) or _TG_INVITE_RE.match(raw):
        raise ValidationError(_INVITE_MESSAGE)

    if _NUMERIC_RE.fullmatch(raw):
        digits = raw.lstrip("-")
        if not digits or len(digits) > 20:
            raise _invalid(raw)
        entity_id = int(raw)
        if entity_id == 0:
            raise _invalid(raw)
        return ParsedIdentifier(canonical=str(entity_id), entity_id=entity_id)

    url_match = _TME_URL_RE.match(raw)
    if url_match:
        username = url_match.group("username").casefold()
        if username in _RESERVED_USERNAMES:
            raise _invalid(raw)
        return ParsedIdentifier(canonical=f"@{username}", username=username)

    candidate = raw[1:] if raw.startswith("@") else raw
    if _USERNAME_RE.fullmatch(candidate):
        username = candidate.casefold()
        if username in _RESERVED_USERNAMES:
            raise _invalid(raw)
        return ParsedIdentifier(canonical=f"@{username}", username=username)

    raise _invalid(raw)


def normalize_source_identifier(value: str | None) -> str:
    """Return the canonical form of a Telegram identifier."""

    return parse_source_identifier(value).canonical


# Backwards friendly aliases for callers that prefer shorter names.
parse_identifier = parse_source_identifier
normalize_identifier = normalize_source_identifier


def channel_raw_id(entity_id: int | str | None) -> int | None:
    """Return the raw channel ID used by ``t.me/c/<id>/<message>``.

    Telethon exposes positive raw IDs (``entity.id``); marked channel IDs use
    the ``-100`` prefix (``-1001234567890`` for raw ``1234567890``).
    """

    if entity_id is None:
        return None
    try:
        value = int(entity_id)
    except (TypeError, ValueError):
        return None
    if value < 0:
        value = -value
        if value >= 1_000_000_000_000:
            value -= 1_000_000_000_000
    return value if value > 0 else None


def build_message_url(
    username: str | None,
    entity_id: int | None,
    message_id: int | None,
    dialog_type: str | None,
) -> str | None:
    """Build a clickable message link when Telegram allows one.

    * public channel/supergroup/group with a username → ``t.me/<name>/<id>``;
    * private channel/supergroup → ``t.me/c/<raw_id>/<id>``;
    * basic groups and personal chats have no public message URL → ``None``.
    """

    try:
        mid = int(message_id) if message_id is not None else 0
    except (TypeError, ValueError):
        return None
    if mid <= 0:
        return None

    dtype = (dialog_type or "").strip().casefold()
    if dtype in {_DIALOG_TYPE_GROUP, _DIALOG_TYPE_USER}:
        # Basic groups and personal chats do not have public message links.
        return None

    clean_username = (username or "").strip().lstrip("@")
    if clean_username:
        return f"https://t.me/{clean_username}/{mid}"

    if dtype not in {_DIALOG_TYPE_CHANNEL, _DIALOG_TYPE_SUPERGROUP, "megagroup"}:
        return None

    raw_id = channel_raw_id(entity_id)
    if raw_id is None:
        return None
    return f"https://t.me/c/{raw_id}/{mid}"


def extract_message_text(message: Any) -> str:
    """Return text or caption of a message, ``""`` for service/empty ones."""

    if message is None:
        return ""
    if getattr(message, "action", None) is not None:
        return ""
    for attribute in ("text", "caption", "message"):
        value = getattr(message, attribute, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def is_readable_message(message: Any) -> bool:
    """Whether a message should produce a job.

    Service events, the user's own outgoing messages and messages without
    text/caption are ignored.  Message IDs are required for cursor handling.
    """

    if message is None:
        return False
    if getattr(message, "action", None) is not None:
        return False
    if bool(getattr(message, "out", False)):
        return False
    if getattr(message, "id", None) is None:
        return False
    return bool(extract_message_text(message))


def _entity_of(dialog_or_entity: Any) -> Any:
    entity = getattr(dialog_or_entity, "entity", None)
    return entity if entity is not None else dialog_or_entity


def entity_username(dialog_or_entity: Any) -> str | None:
    """Return a username without ``@`` even for lightweight fake objects."""

    entity = _entity_of(dialog_or_entity)
    for source in (entity, dialog_or_entity):
        value = getattr(source, "username", None)
        if isinstance(value, str):
            cleaned = value.strip().lstrip("@")
            if cleaned:
                return cleaned
    return None


def dialog_identifier(dialog_or_entity: Any) -> str:
    """Public/canonical identifier: ``@username`` or ``str(entity.id)``."""

    username = entity_username(dialog_or_entity)
    if username:
        return f"@{username}"

    entity = _entity_of(dialog_or_entity)
    entity_id = getattr(entity, "id", None)
    if entity_id is None:
        raise ValidationError("У диалога Telegram отсутствует идентификатор.")
    try:
        return str(int(entity_id))
    except (TypeError, ValueError) as exc:
        raise ValidationError("У диалога Telegram некорректный идентификатор.") from exc


def classify_entity(entity: Any) -> str:
    """Classify a Telethon entity (or a test double) as a dialog type."""

    if entity is None:
        return _DIALOG_TYPE_UNKNOWN

    # User check first: a User has ``first_name`` (possibly None), ``is_self``
    # and/or ``bot``.  Channels/chats never do.
    if (
        hasattr(entity, "first_name")
        or hasattr(entity, "is_self")
        or getattr(entity, "bot", False)
    ):
        return _DIALOG_TYPE_USER

    if hasattr(entity, "megagroup") or hasattr(entity, "broadcast"):
        return (
            _DIALOG_TYPE_SUPERGROUP
            if bool(getattr(entity, "megagroup", False))
            else _DIALOG_TYPE_CHANNEL
        )

    if (
        hasattr(entity, "participants_count")
        or hasattr(entity, "version")
        or hasattr(entity, "title")
    ):
        return _DIALOG_TYPE_GROUP

    return _DIALOG_TYPE_UNKNOWN


def classify_dialog(dialog_or_entity: Any) -> str:
    """Classify a Telethon ``Dialog`` or a bare entity."""

    declared = getattr(dialog_or_entity, "dialog_type", None)
    if isinstance(declared, str) and declared.strip():
        return declared.strip().casefold()

    entity = _entity_of(dialog_or_entity)
    result = classify_entity(entity)
    if result != _DIALOG_TYPE_UNKNOWN:
        return result

    # Lightweight/fake dialogs may expose only Telethon's convenience flags.
    if bool(getattr(dialog_or_entity, "is_user", False)):
        return _DIALOG_TYPE_USER
    if bool(getattr(dialog_or_entity, "is_channel", False)):
        return (
            _DIALOG_TYPE_SUPERGROUP
            if bool(getattr(entity, "megagroup", False))
            else _DIALOG_TYPE_CHANNEL
        )
    if bool(getattr(dialog_or_entity, "is_group", False)):
        return _DIALOG_TYPE_GROUP
    return _DIALOG_TYPE_UNKNOWN


# Convenience alias matching the domain wording.
dialog_type = classify_dialog


def dialog_title(dialog_or_entity: Any) -> str:
    """Human-readable dialog title with a safe fallback."""

    entity = _entity_of(dialog_or_entity)
    for source in (dialog_or_entity, entity):
        for attribute in ("title", "name"):
            value = getattr(source, attribute, None)
            if isinstance(value, str) and value.strip():
                return value.strip()

    first_name = getattr(entity, "first_name", None)
    last_name = getattr(entity, "last_name", None)
    if first_name or last_name:
        return " ".join(part for part in (first_name, last_name) if part)

    return "Без названия"


__all__ = [
    "DIALOG_TYPES",
    "READABLE_DIALOG_TYPES",
    "ParsedIdentifier",
    "build_message_url",
    "channel_raw_id",
    "classify_dialog",
    "classify_entity",
    "dialog_identifier",
    "dialog_title",
    "dialog_type",
    "entity_username",
    "extract_message_text",
    "is_readable_message",
    "normalize_identifier",
    "normalize_source_identifier",
    "parse_identifier",
    "parse_source_identifier",
]
