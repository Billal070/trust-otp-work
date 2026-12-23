"""Unit tests for bot_settings parsing and configuration loading."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.config import Settings, _split_admin_ids, normalize_database_url
from app.services.settings_service import (
    DEFAULT_DB_VALUES,
    DEFAULT_ENABLED_SERVICES,
    DEFAULT_WELCOME_MESSAGE,
    parse_settings,
)


def test_parse_settings_defaults(app_settings: Settings) -> None:
    settings = parse_settings({}, app_settings)
    assert settings.otp_reward_bdt == Decimal("2.0000")
    assert settings.min_withdraw_bdt == Decimal("50.0000")
    assert settings.welcome_message == DEFAULT_WELCOME_MESSAGE
    assert settings.otp_group_id == -1001234567890
    assert settings.maintenance_mode is False
    assert settings.credit_on_pending is True
    assert settings.enabled_services == DEFAULT_ENABLED_SERVICES
    assert settings.numbers_per_allocation == 3
    assert settings.otp_group_url == ""
    assert settings.range_display_labels == {}
    assert settings.range_label("Any Range") == "Any Range"
    assert settings.number_cooldown_seconds == 10
    assert settings.admin_ids == (111, 222)
    assert settings.is_admin(111) is True
    assert settings.is_admin(999) is False
    assert settings.is_admin(None) is False


def test_default_db_values_seed_all_required_keys() -> None:
    assert set(DEFAULT_DB_VALUES) == {
        "otp_reward_bdt",
        "min_withdraw_bdt",
        "welcome_message",
        "otp_group_id",
        "maintenance_mode",
        "credit_on_pending",
        "enabled_services",
        "lamix_number_source",
        "numbers_per_allocation",
        "otp_group_url",
        "range_display_labels",
        "range_service_map",
        "withdraws_paused",
        "withdraw_methods",
        "range_otp_rates",
        "number_cooldown_seconds",
        "daily_bonus_enabled",
        "daily_bonus_target",
        "daily_bonus_reward_bdt",
        "weekly_bonus_enabled",
        "weekly_bonus_target",
        "weekly_bonus_reward_bdt",
        "dynamic_admins",
        "owner_alert_prefs",
        "auto_backup_enabled",
        "last_auto_backup_at",
        "uploaded_files",
    }
    assert DEFAULT_DB_VALUES["otp_reward_bdt"] == "2.00"
    assert DEFAULT_DB_VALUES["min_withdraw_bdt"] == "50.00"
    assert DEFAULT_DB_VALUES["maintenance_mode"] == "false"
    assert DEFAULT_DB_VALUES["credit_on_pending"] == "true"
    assert DEFAULT_DB_VALUES["lamix_number_source"] == "cdrs"
    assert DEFAULT_DB_VALUES["numbers_per_allocation"] == "3"
    assert DEFAULT_DB_VALUES["otp_group_url"] == ""
    assert DEFAULT_DB_VALUES["range_display_labels"] == "{}"
    assert DEFAULT_DB_VALUES["range_service_map"] == "{}"


def test_parse_settings_custom_values(app_settings: Settings) -> None:
    settings = parse_settings(
        {
            "otp_reward_bdt": "3.5",
            "min_withdraw_bdt": "100",
            "welcome_message": "Custom welcome {full_name}",
            "otp_group_id": "-1009999",
            "maintenance_mode": "YES",
            "credit_on_pending": "0",
            "enabled_services": '["Facebook", " WhatsApp ", "Facebook", 5, ""]',
        },
        app_settings,
    )
    assert settings.otp_reward_bdt == Decimal("3.5000")
    assert settings.min_withdraw_bdt == Decimal("100.0000")
    assert settings.welcome_message == "Custom welcome {full_name}"
    assert settings.otp_group_id == -1009999
    assert settings.maintenance_mode is True
    assert settings.credit_on_pending is False
    assert settings.enabled_services == ("Facebook", "WhatsApp")


def test_parse_new_allocation_url_and_label_settings(app_settings: Settings) -> None:
    settings = parse_settings(
        {
            "numbers_per_allocation": "7",
            "otp_group_url": "https://t.me/otp_group",
            "range_display_labels": '{"BD Robi": "🇧🇩 Bangladesh", "Italy 1": "🇮🇹 Italy v1 (IT)", "bad": 5}',
            "range_service_map": '{"BD Robi": "Facebook", "Italy 1": "Instagram", "bad": 5}',
        },
        app_settings,
    )
    assert settings.numbers_per_allocation == 7
    assert settings.otp_group_url == "https://t.me/otp_group"
    assert settings.range_display_labels == {
        "BD Robi": "🇧🇩 Bangladesh",
        "Italy 1": "🇮🇹 Italy v1 (IT)",
    }
    assert settings.range_label("BD Robi") == "🇧🇩 Bangladesh"
    assert settings.range_label("Unknown") == "Unknown"
    assert settings.range_service_map == {
        "BD Robi": "Facebook",
        "Italy 1": "Instagram",
    }

    for raw, expected in [(None, 3), ("", 3), ("0", 3), ("11", 3), ("abc", 3), ("10", 10), ("1", 1)]:
        assert parse_settings(
            {"numbers_per_allocation": raw} if raw is not None else {}, app_settings
        ).numbers_per_allocation == expected

    assert parse_settings(
        {"otp_group_url": "javascript:alert(1)"}, app_settings
    ).otp_group_url == ""
    assert parse_settings(
        {"range_display_labels": "not-json"}, app_settings
    ).range_display_labels == {}
    assert parse_settings(
        {"range_display_labels": '["not", "a", "dict"]'}, app_settings
    ).range_display_labels == {}


@pytest.mark.parametrize("raw", ["abc", "-5", "NaN", "Infinity", "100000000", "1e20"])
def test_invalid_money_falls_back_to_default(raw: str, app_settings: Settings) -> None:
    settings = parse_settings({"otp_reward_bdt": raw}, app_settings)
    assert settings.otp_reward_bdt == Decimal("2.0000")


def test_money_is_quantized_to_four_decimals(app_settings: Settings) -> None:
    settings = parse_settings({"otp_reward_bdt": "2.00555"}, app_settings)
    assert settings.otp_reward_bdt == Decimal("2.0056")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("true", True),
        ("1", True),
        ("on", True),
        ("false", False),
        ("0", False),
        ("off", False),
        ("garbage", False),
    ],
)
def test_maintenance_bool_parsing(raw: str, expected: bool, app_settings: Settings) -> None:
    assert parse_settings({"maintenance_mode": raw}, app_settings).maintenance_mode is expected


def test_invalid_services_and_group_id_fallbacks(app_settings: Settings) -> None:
    settings = parse_settings(
        {"enabled_services": "{not json", "otp_group_id": "not-an-int"}, app_settings
    )
    assert settings.enabled_services == DEFAULT_ENABLED_SERVICES
    assert settings.otp_group_id == -1001234567890


def test_empty_services_list_means_no_services(app_settings: Settings) -> None:
    settings = parse_settings({"enabled_services": "[]"}, app_settings)
    assert settings.enabled_services == ()


def test_blank_welcome_and_group_use_fallbacks(app_settings: Settings) -> None:
    settings = parse_settings({"welcome_message": "   ", "otp_group_id": ""}, app_settings)
    assert settings.welcome_message == DEFAULT_WELCOME_MESSAGE
    assert settings.otp_group_id == -1001234567890


# ─────────────────────────────────────────────────────────────────────────────
# Settings env parsing
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1,2", [1, 2]),
        ("1 2", [1, 2]),
        ("[1, 2]", [1, 2]),
        ("[1,2]", [1, 2]),
        (" 1 , 2 , 1 ", [1, 2]),
        ("", []),
        (None, []),
        ([1, "2", 1], [1, 2]),
    ],
)
def test_split_admin_ids(value, expected) -> None:
    assert _split_admin_ids(value) == expected


def test_split_admin_ids_rejects_non_numeric() -> None:
    with pytest.raises(ValueError):
        _split_admin_ids("12,abc")


def test_settings_url_normalisation_and_optional_blanks() -> None:
    settings = Settings(
        _env_file=None,
        user_bot_token=" 123456789:AAHtest-token-value ",
        admin_bot_token="   ",
        database_url="postgres://user:pass@host:5432/db",
        lamix_api_token=" token ",
        lamix_api_base_url="https://example.test/// ",
        otp_group_id="",
        admin_ids="1, 2",
    )
    assert settings.user_bot_token == "123456789:AAHtest-token-value"
    assert settings.admin_bot_token is None
    assert settings.database_url == "postgresql+asyncpg://user:pass@host:5432/db"
    assert settings.lamix_api_token == "token"
    assert settings.lamix_api_base_url == "https://example.test"
    assert settings.otp_group_id is None
    assert settings.admin_ids == [1, 2]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "postgres://user:pass@host:5432/db",
            "postgresql+asyncpg://user:pass@host:5432/db",
        ),
        (
            "postgresql://user:pass@host:5432/db",
            "postgresql+asyncpg://user:pass@host:5432/db",
        ),
        (
            "postgresql+asyncpg://user:pass@host:5432/db",
            "postgresql+asyncpg://user:pass@host:5432/db",
        ),
    ],
)
def test_settings_normalizes_railway_database_url_for_asyncpg(
    raw: str, expected: str
) -> None:
    settings = Settings(
        _env_file=None,
        user_bot_token="123456789:AAHtest-token-value",
        database_url=raw,
        lamix_api_token="token",
    )
    assert settings.database_url == expected
    assert settings.database_url_async == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "postgres://railway:secret@containers-us-west-1.railway.app:6543/railway",
            "postgresql+asyncpg://railway:secret@containers-us-west-1.railway.app:6543/railway",
        ),
        (
            "  postgresql://railway:secret@host:5432/railway?sslmode=require  ",
            "postgresql+asyncpg://railway:secret@host:5432/railway?sslmode=require",
        ),
        (
            "POSTGRESQL://User:Pass@HOST:5432/db",
            "postgresql+asyncpg://User:Pass@HOST:5432/db",
        ),
        (
            "postgresql+asyncpg://user:pass@host:5432/db?ssl=require",
            "postgresql+asyncpg://user:pass@host:5432/db?ssl=require",
        ),
        ("sqlite+aiosqlite:///test.db", "sqlite+aiosqlite:///test.db"),
    ],
)
def test_normalize_database_url_handles_schemes_and_whitespace(
    raw: str, expected: str
) -> None:
    assert normalize_database_url(raw) == expected


def test_settings_rejects_short_token() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            user_bot_token="short",
            database_url="postgresql://localhost/db",
            lamix_api_token="token",
        )
