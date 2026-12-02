"""Entrypoint contract tests.

Importing ``app.main`` must not read ``.env``, create directories or configure
logging.  A subprocess import with an empty working directory verifies that.
"""

from __future__ import annotations

import inspect
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

import app.main as main_module
from app.core.config import Settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_module_exposes_sync_main_and_async_amain():
    assert callable(main_module.main)
    assert inspect.iscoroutinefunction(main_module.amain)


def test_import_has_no_side_effects(tmp_path: Path):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    # Credentials are irrelevant for an import; make that explicit.
    env.pop("BOT_TOKEN", None)
    env.pop("OWNER_USER_ID", None)

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import app.main; assert callable(app.main.main)",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert list(tmp_path.iterdir()) == []


def test_owner_username_gets_actionable_hint():
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None, owner_user_id="max_prov")

    message = main_module._config_validation_message(exc_info.value)

    assert "OWNER_USER_ID" in message
    assert "числов" in message
    # The invalid value is a username, not a secret, but the formatter should
    # still avoid echoing input values.
    assert "max_prov" not in message


def test_main_returns_2_for_invalid_settings(monkeypatch):
    def broken_settings():
        Settings(_env_file=None, owner_user_id="max_prov")

    monkeypatch.setattr(main_module, "get_settings", broken_settings)

    assert main_module.main() == 2
