"""aiogram implementation of the domain :class:`Notifier` port."""

from __future__ import annotations

import html as html_lib
import logging
import re

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import AiogramError, TelegramBadRequest

from app.bot.formatting import format_job_notification, truncate_text
from app.domain.interfaces import JobNotification

# aiogram 3.34 no longer exports ``TelegramError``; ``AiogramError`` is the
# common base class for API, network and callback-answer failures.
TelegramError = AiogramError

logger = logging.getLogger(__name__)

# Telegram's hard limit for a text message; leave room for safety.
_PLAIN_LIMIT = 4000

_LINK_RE = re.compile(
    r'<a\s+href="([^"]*)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL
)
_TAG_RE = re.compile(r"<[^>]+>")


def html_to_plain(text: str) -> str:
    """Convert the small HTML subset used by the bot into readable text."""

    def _link(match: re.Match[str]) -> str:
        body = _TAG_RE.sub("", match.group(2)).strip()
        url = match.group(1)
        if body and url:
            return f"{body}: {url}"
        return body or url

    without_links = _LINK_RE.sub(_link, text)
    without_tags = _TAG_RE.sub("", without_links)
    return html_lib.unescape(without_tags)


class BotNotifier:
    """Sends job notifications and free-form messages to one chat.

    Failures are logged and converted to ``False``; the collector must never
    crash because Telegram rejected a message.  A single plain-text retry is
    attempted for ``BadRequest`` errors (invalid HTML / too long messages),
    which also covers the message-length limit.
    """

    def __init__(
        self, bot: Bot, chat_id: int, *, max_description_chars: int = 700
    ) -> None:
        self._bot = bot
        self._chat_id = chat_id
        self._max_description_chars = max_description_chars

    @property
    def chat_id(self) -> int:
        return self._chat_id

    async def notify_job(self, notification: JobNotification) -> bool:
        text = format_job_notification(
            notification,
            max_description_chars=self._max_description_chars,
        )
        return await self._send(text)

    async def notify_text(self, text: str) -> bool:
        return await self._send(text)

    async def _send(self, text: str) -> bool:
        message = (text or "").strip()
        if not message:
            logger.warning("Skipping empty notification for chat %s", self._chat_id)
            return False

        try:
            await self._bot.send_message(
                chat_id=self._chat_id,
                text=message,
                parse_mode=ParseMode.HTML,
            )
            return True
        except TelegramBadRequest as exc:
            # Most often invalid HTML or "message is too long".  Try once in
            # plain text; never loop or retry the same payload again.
            logger.warning(
                "HTML notification to chat %s was rejected (%s); "
                "retrying once as plain text",
                self._chat_id,
                exc.__class__.__name__,
            )
            return await self._send_plain(message)
        except TelegramError:
            logger.exception(
                "Telegram rejected a notification for chat %s", self._chat_id
            )
            return False
        except Exception:  # noqa: BLE001 - network/session errors
            logger.exception(
                "Unexpected error while sending a notification to chat %s",
                self._chat_id,
            )
            return False

    async def _send_plain(self, text: str) -> bool:
        plain = truncate_text(html_to_plain(text), _PLAIN_LIMIT)
        if not plain:
            return False
        try:
            await self._bot.send_message(
                chat_id=self._chat_id,
                text=plain,
                parse_mode=None,
            )
            return True
        except TelegramError:
            logger.exception(
                "Plain-text fallback also failed for chat %s", self._chat_id
            )
            return False
        except Exception:  # noqa: BLE001 - network/session errors
            logger.exception(
                "Unexpected error in notification fallback for chat %s",
                self._chat_id,
            )
            return False


__all__ = ["BotNotifier", "html_to_plain"]
