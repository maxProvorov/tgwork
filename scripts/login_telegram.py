#!/usr/bin/env python3
"""Interactive Telethon authorization for the personal Telegram account.

Usage::

    .venv/bin/python scripts/login_telegram.py
    .venv/bin/python scripts/login_telegram.py --check

The confirmation code and the 2FA password are entered only in this terminal;
they are never printed or written to logs.  Re-running the script with a saved
session does not ask for them again.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from telethon import TelegramClient  # noqa: E402
from telethon.errors import (  # noqa: E402
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberBannedError,
    PhoneNumberInvalidError,
    RPCError,
    SessionPasswordNeededError,
)
from telethon.sessions import SQLiteSession  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app.core.config import RuntimeConfigError, Settings, get_settings  # noqa: E402

_CONNECT_ERROR = (
    "Не удалось подключиться к Telegram. Проверьте интернет-соединение, "
    "VPN/прокси и повторите попытку."
)


def _secure_session(settings: Settings) -> None:
    """Make the session file readable only by the current user."""

    session_file = Path(f"{settings.telegram_session_path}.session")
    try:
        if session_file.exists():
            os.chmod(session_file, 0o600)
    except OSError as exc:
        print(
            f"Предупреждение: не удалось установить права 600 на сессию "
            f"({type(exc).__name__}).",
            file=sys.stderr,
        )


def _describe_me(me: object) -> str:
    user_id = getattr(me, "id", None)
    first_name = getattr(me, "first_name", None) or ""
    username = getattr(me, "username", None)
    name = first_name.strip() or "без имени"
    handle = f" (@{username})" if username else ""
    return f"ID {user_id}, {name}{handle}"


async def _print_account(client: TelegramClient) -> None:
    try:
        me = await client.get_me()
    except Exception:
        print("Не удалось получить данные аккаунта Telegram.", file=sys.stderr)
        return
    if me is None:
        print("Telegram не вернул данные аккаунта.", file=sys.stderr)
        return
    print(f"Аккаунт: {_describe_me(me)}")


async def _interactive_login(client: TelegramClient, settings: Settings) -> int:
    phone = (settings.telegram_phone or "").strip()
    if not phone:
        phone = input("Номер телефона в международном формате (+7...): ").strip()
    if not phone:
        print("Номер телефона не указан.", file=sys.stderr)
        return 2

    try:
        sent_code = await client.send_code_request(phone)
    except FloodWaitError as exc:
        print(
            f"Telegram просит подождать {exc.seconds} сек. перед повторной "
            "отправкой кода. Запустите скрипт позже.",
            file=sys.stderr,
        )
        return 1
    except (PhoneNumberInvalidError, PhoneNumberBannedError) as exc:
        print(
            f"Telegram отклонил номер телефона ({type(exc).__name__}). "
            "Проверьте формат (+код страны...).",
            file=sys.stderr,
        )
        return 2
    except RPCError as exc:
        print(
            f"Не удалось отправить код подтверждения ({type(exc).__name__}). "
            "Проверьте настройки TELEGRAM_API_ID/TELEGRAM_API_HASH и "
            "повторите позже.",
            file=sys.stderr,
        )
        return 1

    code = input("Код подтверждения из Telegram: ").strip()
    if not code:
        print("Код не введён.", file=sys.stderr)
        return 2

    try:
        await client.sign_in(
            phone=phone,
            code=code,
            phone_code_hash=sent_code.phone_code_hash,
        )
    except SessionPasswordNeededError:
        password = getpass.getpass("Пароль двухфакторной аутентификации: ")
        if not password:
            print("Пароль 2FA не введён.", file=sys.stderr)
            return 2
        try:
            await client.sign_in(password=password)
        except PasswordHashInvalidError:
            print("Неверный пароль двухфакторной аутентификации.", file=sys.stderr)
            return 1
        except FloodWaitError as exc:
            print(
                f"Telegram просит подождать {exc.seconds} сек. Повторите позже.",
                file=sys.stderr,
            )
            return 1
        except RPCError as exc:
            print(
                f"Не удалось войти с паролем 2FA ({type(exc).__name__}).",
                file=sys.stderr,
            )
            return 1
    except PhoneCodeInvalidError:
        print("Неверный код подтверждения.", file=sys.stderr)
        return 1
    except PhoneCodeExpiredError:
        print("Код подтверждения истёк. Запустите скрипт заново.", file=sys.stderr)
        return 1
    except FloodWaitError as exc:
        print(
            f"Telegram просит подождать {exc.seconds} сек. Повторите позже.",
            file=sys.stderr,
        )
        return 1
    except RPCError as exc:
        print(
            f"Не удалось завершить вход ({type(exc).__name__}). "
            "Проверьте код и повторите попытку.",
            file=sys.stderr,
        )
        return 1

    _secure_session(settings)
    try:
        print("Авторизация успешна.")
        await _print_account(client)
        print("Сессия сохранена. Повторный запуск не потребует кода.")
    except Exception:
        print(
            "Вход выполнен, но не удалось показать данные аккаунта.",
            file=sys.stderr,
        )
    return 0


async def _run(check_only: bool) -> int:
    try:
        settings = get_settings()
    except ValidationError as exc:
        fields = ", ".join(
            ".".join(str(part) for part in error.get("loc", ())) or "настройка"
            for error in exc.errors()
        )
        print(
            "Ошибка конфигурации в .env: проверьте поля "
            f"{fields}. Для OWNER_USER_ID нужен числовой Telegram ID, "
            "а не username.",
            file=sys.stderr,
        )
        return 2
    try:
        api_id, api_hash = settings.require_telegram()
    except RuntimeConfigError as exc:
        print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
        return 2

    try:
        settings.ensure_directories()
    except OSError as exc:
        print(
            f"Не удалось создать каталоги для сессии ({type(exc).__name__}).",
            file=sys.stderr,
        )
        return 2

    client = TelegramClient(
        SQLiteSession(str(settings.telegram_session_path)),
        api_id,
        api_hash,
    )
    try:
        await client.connect()
    except Exception as exc:
        print(f"{_CONNECT_ERROR} ({type(exc).__name__})", file=sys.stderr)
        return 2

    _secure_session(settings)

    try:
        try:
            authorized = bool(await client.is_user_authorized())
        except RPCError as exc:
            print(
                f"Не удалось проверить состояние сессии "
                f"({type(exc).__name__}). Повторите позже.",
                file=sys.stderr,
            )
            return 1

        if check_only:
            if authorized:
                _secure_session(settings)
                print("Telegram-аккаунт авторизован.")
                await _print_account(client)
                return 0
            print(
                "Telegram-аккаунт не авторизован. Запустите "
                "`python scripts/login_telegram.py` без --check.",
                file=sys.stderr,
            )
            return 1

        if authorized:
            _secure_session(settings)
            print("Сессия Telegram уже авторизована.")
            await _print_account(client)
            return 0

        return await _interactive_login(client, settings)
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Авторизация личного аккаунта Telegram для чтения каналов и групп "
            "(Telethon/MTProto)."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="только проверить авторизацию и выйти (код не запрашивается)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        return asyncio.run(_run(check_only=args.check))
    except KeyboardInterrupt:
        print("\nОтменено.", file=sys.stderr)
        return 130
    except Exception as exc:
        # Telethon/RPC errors may contain request details; print only the type.
        print(
            f"Не удалось выполнить вход в Telegram ({type(exc).__name__}). "
            "Проверьте настройки и повторите попытку.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
