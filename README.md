# Telegram Job Aggregator

Локальное приложение для сбора заказов и вакансий из личного Telegram-аккаунта,
Remote OK и RSS/Atom-лент. Найденные предложения фильтруются по ключевым словам
и приходят в Telegram-бот.

## Развёртывание из Git

```bash
git clone git@github.com:maxProvorov/tgwork.git
cd tgwork

python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt -r requirements-dev.txt

cp .env.example .env
chmod 600 .env
Заполните в .env:
BOT_TOKEN=токен_от_BotFather
OWNER_USER_ID=ваш_числовой_telegram_id
TELEGRAM_API_ID=ваш_api_id
TELEGRAM_API_HASH=ваш_api_hash
Первичная авторизация личного аккаунта:
python scripts/login_telegram.py
Запуск:
python -m app.main
# или
make run
Обновление
git pull --ff-only
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m alembic upgrade head
python -m app.main
Миграции также применяются автоматически при старте приложения.