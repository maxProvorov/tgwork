.PHONY: help install login login-check run test lint migrate

PYTHON ?= .venv/bin/python

help:
	@echo "install      create venv and install dependencies"
	@echo "login        authorize the personal Telegram account"
	@echo "login-check  check Telegram session status"
	@echo "run          start scheduler + bot"
	@echo "test         run the test suite"
	@echo "lint         run ruff if installed"
	@echo "migrate      apply Alembic migrations"

install:
	python3.12 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -r requirements.txt -r requirements-dev.txt

login:
	$(PYTHON) scripts/login_telegram.py

login-check:
	$(PYTHON) scripts/login_telegram.py --check

run:
	$(PYTHON) -m app.main

test:
	$(PYTHON) -m pytest -q

lint:
	$(PYTHON) -m ruff check app tests scripts

migrate:
	$(PYTHON) -m alembic upgrade head
