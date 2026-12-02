"""Logging configuration with secret redaction."""

from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from pathlib import Path
from typing import Iterable

_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_REDACTED = "[REDACTED]"


class RedactingFormatter(logging.Formatter):
    """Removes configured secrets from formatted log records."""

    def __init__(self, fmt: str, secrets: Iterable[str] = ()) -> None:
        super().__init__(fmt)
        self._secrets = [secret for secret in secrets if secret and len(secret) >= 6]

    def format(self, record: logging.LogRecord) -> str:
        message = super().format(record)
        for secret in self._secrets:
            message = message.replace(secret, _REDACTED)
        return message


def setup_logging(
    *,
    level: str = "INFO",
    log_file: Path | None = None,
    secrets: Iterable[str] = (),
) -> None:
    """Configure root logging once.  Safe to call multiple times."""
    root = logging.getLogger()
    root.setLevel(level.upper())

    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()

    formatter = RedactingFormatter(_FORMAT, secrets=secrets)
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(formatter)
    root.addHandler(console)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
        try:
            os.chmod(log_file, 0o600)
        except OSError:
            pass

    # Libraries are chatty at INFO level.
    logging.getLogger("aiogram").setLevel(logging.WARNING)
    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
