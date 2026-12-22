"""Application configuration loaded from environment variables / ``.env``."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Annotated, Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


_ASYNC_PG_PREFIXES: tuple[tuple[str, str], ...] = (
    ("postgres://", "postgresql+asyncpg://"),
    ("postgresql://", "postgresql+asyncpg://"),
)


def normalize_database_url(value: str) -> str:
    """Normalise a PostgreSQL URL for SQLAlchemy's asyncpg driver.

    Railway (like Heroku) exposes ``DATABASE_URL`` as ``postgresql://`` or
    ``postgres://``, while SQLAlchemy's async engine needs
    ``postgresql+asyncpg://``. Already-normalised URLs are returned unchanged
    apart from surrounding whitespace.
    """
    url = value.strip()
    lowered = url.lower()
    for prefix, replacement in _ASYNC_PG_PREFIXES:
        if lowered.startswith(prefix):
            return replacement + url[len(prefix) :]
    return url


def _split_admin_ids(value: Any) -> list[int]:
    """Accept ``1,2``, ``1 2``, ``[1, 2]`` or an actual list for ADMIN_IDS."""
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = [part for part in raw.strip("[]").split(",")]
        else:
            parsed = re.split(r"[,\s]+", raw)
    elif isinstance(value, (list, tuple, set)):
        parsed = list(value)
    else:
        raise ValueError("ADMIN_IDS must be a comma-separated list of numeric IDs")

    result: list[int] = []
    for item in parsed:
        if item is None:
            continue
        text = str(item).strip().strip("'\"")
        if not text:
            continue
        try:
            result.append(int(text))
        except ValueError as exc:
            raise ValueError(
                f"ADMIN_IDS contains a non-numeric Telegram ID: {text!r}"
            ) from exc
    # Preserve order while removing duplicates.
    return list(dict.fromkeys(result))


class Settings(BaseSettings):
    """Typed runtime settings.

    Field names map case-insensitively to environment variables, so
    ``user_bot_token`` reads ``USER_BOT_TOKEN``.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

    # Telegram
    user_bot_token: str = Field(min_length=10)
    admin_bot_token: str | None = None
    otp_group_id: int | None = None
    admin_ids: Annotated[list[int], NoDecode] = Field(default_factory=list)

    # Database
    database_url: str = Field(min_length=1)

    # Lamix API
    lamix_api_base_url: str = "https://panel.lamix.org"
    lamix_api_token: str = Field(min_length=1)

    # Optional tuning
    otp_poll_interval_seconds: float = Field(default=4.0, ge=1.0, le=300.0)
    otp_poll_initial_lookback_seconds: int = Field(default=60, ge=0, le=86400)
    otp_poll_overlap_seconds: int = Field(default=15, ge=0, le=600)
    number_sync_interval_seconds: int = Field(default=900, ge=60, le=86400)
    premium_emojis_enabled: bool = True
    panel_encryption_key: str | None = None
    log_level: str = "INFO"
    port: int | None = None

    @field_validator("admin_ids", mode="before")
    @classmethod
    def _validate_admin_ids(cls, value: Any) -> list[int]:
        return _split_admin_ids(value)

    @field_validator("admin_bot_token", mode="before")
    @classmethod
    def _blank_admin_token(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("otp_group_id", "port", mode="before")
    @classmethod
    def _blank_optional_int(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("user_bot_token", "lamix_api_token", mode="before")
    @classmethod
    def _strip_required_secret(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("lamix_api_base_url", mode="before")
    @classmethod
    def _normalise_base_url(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip().rstrip("/")
            if not value:
                return "https://panel.lamix.org"
        return value

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalise_database_url(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        return normalize_database_url(value)

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, value: Any) -> Any:
        if isinstance(value, str) and value.strip():
            return value.strip().upper()
        return "INFO"

    @property
    def database_url_async(self) -> str:
        """Asyncpg-ready URL for SQLAlchemy engines and Alembic."""
        return normalize_database_url(self.database_url)

    @property
    def admin_id_set(self) -> frozenset[int]:
        return frozenset(self.admin_ids)

    def is_admin(self, telegram_id: int | None) -> bool:
        return telegram_id is not None and telegram_id in self.admin_id_set


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached process-wide settings instance."""
    return Settings()  # type: ignore[call-arg]
