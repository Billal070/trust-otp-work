"""Typed access to dynamic bot settings stored in ``bot_settings``."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.repositories import settings_repo
from app.db.transaction import atomic

logger = logging.getLogger(__name__)

DEFAULT_WELCOME_MESSAGE = (
    "👋 <b>Welcome, {full_name}!</b>\n\n"
    "🚀 <b>Trust OTP</b> — virtual numbers &amp; real OTP rewards.\n\n"
    "📲 Take a number, receive OTPs, and earn <b>{otp_reward_bdt} BDT</b> "
    "for every successful OTP.\n"
    "💸 Withdraw via bKash, Nagad or Binance once you reach "
    "<b>{min_withdraw_bdt} BDT</b>.\n\n"
    "Choose an option below to get started. 👇"
)

DEFAULT_OTP_REWARD_BDT = "2.00"
DEFAULT_MIN_WITHDRAW_BDT = "50.00"
DEFAULT_ENABLED_SERVICES = ("Facebook", "WhatsApp", "Telegram")
DEFAULT_NUMBER_SOURCE = "cdrs"
NUMBER_SOURCES: tuple[str, ...] = ("cdrs", "generated")

# Every key the bot reads. Values are stored as text in bot_settings.
DEFAULT_DB_VALUES: dict[str, str] = {
    "otp_reward_bdt": DEFAULT_OTP_REWARD_BDT,
    "min_withdraw_bdt": DEFAULT_MIN_WITHDRAW_BDT,
    "welcome_message": DEFAULT_WELCOME_MESSAGE,
    "otp_group_id": "",
    "maintenance_mode": "false",
    "credit_on_pending": "true",
    "enabled_services": json.dumps(list(DEFAULT_ENABLED_SERVICES)),
    "lamix_number_source": DEFAULT_NUMBER_SOURCE,
}

_MONEY_QUANT = Decimal("0.0001")


@dataclass(frozen=True, slots=True)
class BotSettings:
    """Parsed snapshot of all dynamic settings for one update / poll cycle."""

    otp_reward_bdt: Decimal
    min_withdraw_bdt: Decimal
    welcome_message: str
    otp_group_id: int | None
    maintenance_mode: bool
    credit_on_pending: bool
    enabled_services: tuple[str, ...]
    admin_ids: tuple[int, ...]
    lamix_number_source: str = DEFAULT_NUMBER_SOURCE

    @property
    def admin_id_set(self) -> frozenset[int]:
        return frozenset(self.admin_ids)

    def is_admin(self, telegram_id: int | None) -> bool:
        return telegram_id is not None and telegram_id in self.admin_ids


def _parse_bool(raw: str | None, fallback: bool) -> bool:
    if raw is None:
        return fallback
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    logger.warning("Invalid boolean bot setting %r; using default %s", raw, fallback)
    return fallback


def _parse_money(raw: str | None, fallback: Decimal, key: str) -> Decimal:
    if raw is None or not raw.strip():
        return fallback
    try:
        value = Decimal(raw.strip())
    except (InvalidOperation, ValueError):
        logger.warning("Invalid decimal bot setting %s=%r; using %s", key, raw, fallback)
        return fallback
    if not value.is_finite() or value < 0:
        logger.warning("Out-of-range bot setting %s=%r; using %s", key, raw, fallback)
        return fallback
    # Numeric(12, 4) upper bound guard.
    if value >= Decimal("100000000"):
        logger.warning("Too large bot setting %s=%r; using %s", key, raw, fallback)
        return fallback
    return value.quantize(_MONEY_QUANT, rounding=ROUND_HALF_UP)


def _parse_services(raw: str | None) -> tuple[str, ...]:
    default = DEFAULT_ENABLED_SERVICES
    if raw is None or not raw.strip():
        return default
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("Invalid enabled_services JSON; using defaults")
        return default
    if not isinstance(parsed, list):
        logger.warning("enabled_services is not a JSON list; using defaults")
        return default
    services: list[str] = []
    for item in parsed:
        if not isinstance(item, str):
            continue
        name = item.strip()
        if name and name not in services:
            services.append(name)
    return tuple(services)


def parse_number_source(raw: str | None) -> str:
    """Return a valid Lamix number source (``cdrs`` or ``generated``)."""
    if raw is None:
        return DEFAULT_NUMBER_SOURCE
    value = raw.strip().lower()
    if value in NUMBER_SOURCES:
        return value
    if value:
        logger.warning(
            "Invalid lamix_number_source %r; using %s", raw, DEFAULT_NUMBER_SOURCE
        )
    return DEFAULT_NUMBER_SOURCE


def _parse_group_id(raw: str | None, env_fallback: int | None) -> int | None:
    if raw is not None and raw.strip():
        try:
            return int(raw.strip())
        except ValueError:
            logger.warning(
                "Invalid otp_group_id in bot_settings (%r); falling back to env",
                raw,
            )
    return env_fallback


def parse_settings(
    raw: dict[str, str], app_settings: Settings | None = None
) -> BotSettings:
    """Build a typed :class:`BotSettings` from raw key/value pairs."""
    app_settings = app_settings or get_settings()
    reward = _parse_money(
        raw.get("otp_reward_bdt"), Decimal(DEFAULT_OTP_REWARD_BDT), "otp_reward_bdt"
    )
    min_withdraw = _parse_money(
        raw.get("min_withdraw_bdt"),
        Decimal(DEFAULT_MIN_WITHDRAW_BDT),
        "min_withdraw_bdt",
    )
    welcome = raw.get("welcome_message")
    if welcome is None or not welcome.strip():
        welcome = DEFAULT_WELCOME_MESSAGE
    return BotSettings(
        otp_reward_bdt=reward,
        min_withdraw_bdt=min_withdraw,
        welcome_message=welcome,
        otp_group_id=_parse_group_id(raw.get("otp_group_id"), app_settings.otp_group_id),
        maintenance_mode=_parse_bool(raw.get("maintenance_mode"), False),
        credit_on_pending=_parse_bool(raw.get("credit_on_pending"), True),
        enabled_services=_parse_services(raw.get("enabled_services")),
        admin_ids=tuple(app_settings.admin_ids),
        lamix_number_source=parse_number_source(raw.get("lamix_number_source")),
    )


async def load_settings(
    session: AsyncSession, app_settings: Settings | None = None
) -> BotSettings:
    """Read the latest dynamic settings from the database (no caching)."""
    raw = await settings_repo.get_all(session)
    return parse_settings(raw, app_settings)


async def seed_default_settings(
    session: AsyncSession, app_settings: Settings | None = None
) -> None:
    """Ensure every default key exists; never overwrites existing values."""
    async with atomic(session):
        await settings_repo.ensure_defaults(session, DEFAULT_DB_VALUES)


async def update_settings(session: AsyncSession, values: dict[str, str]) -> None:
    """Upsert one or more dynamic settings atomically (admin bot writes)."""
    if not values:
        return
    async with atomic(session):
        for key, value in values.items():
            await settings_repo.upsert(session, key, value)


async def update_setting(session: AsyncSession, key: str, value: str) -> None:
    """Upsert a single dynamic setting atomically."""
    await update_settings(session, {key: value})


async def load_number_source(session: AsyncSession) -> str:
    """Read the current ``lamix_number_source`` setting from the database."""
    raw = await settings_repo.get_all(session)
    return parse_number_source(raw.get("lamix_number_source"))
