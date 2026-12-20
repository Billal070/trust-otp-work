"""Shared pytest fixtures. No live Telegram, Lamix or PostgreSQL is required."""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

# Provide safe defaults before any module calls get_settings().
os.environ.setdefault("USER_BOT_TOKEN", "123456789:AAHtest-token-value")
os.environ.setdefault(
    "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/trust_otp_test"
)
os.environ.setdefault("LAMIX_API_TOKEN", "test-lamix-token")
os.environ.setdefault("OTP_GROUP_ID", "-1001234567890")
os.environ.setdefault("ADMIN_IDS", "111,222")

from app.config import Settings, get_settings  # noqa: E402
from app.services.settings_service import BotSettings, parse_settings  # noqa: E402


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def app_settings() -> Settings:
    return Settings(
        _env_file=None,
        user_bot_token="123456789:AAHtest-token-value",
        database_url="postgresql://postgres:postgres@localhost:5432/trust_otp_test",
        lamix_api_token="test-lamix-token",
        lamix_api_base_url="https://panel.lamix.org",
        otp_group_id=-1001234567890,
        admin_ids=[111, 222],
    )


@pytest.fixture(autouse=True)
def _reset_allocation_cooldown():
    from app.services.cooldown import allocation_cooldown

    allocation_cooldown.reset()
    yield
    allocation_cooldown.reset()


@pytest.fixture
def bot_settings(app_settings: Settings) -> BotSettings:
    return replace(
        parse_settings({}, app_settings),
        otp_reward_bdt=Decimal("2.0000"),
        min_withdraw_bdt=Decimal("50.0000"),
        otp_group_id=-1001234567890,
        admin_ids=(111, 222),
    )


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 8, 27, 9, 14, 3, tzinfo=timezone.utc)
