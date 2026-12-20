"""Typed access to dynamic bot settings stored in ``bot_settings``."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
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
DEFAULT_NUMBERS_PER_ALLOCATION = 3
MIN_NUMBERS_PER_ALLOCATION = 1
MAX_NUMBERS_PER_ALLOCATION = 10
DEFAULT_OTP_GROUP_URL = ""
DEFAULT_WITHDRAW_METHODS: tuple[tuple[str, bool], ...] = (
    ("bKash", True),
    ("Nagad", True),
    ("Binance", True),
)
MAX_WITHDRAW_METHOD_NAME = 40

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
    "numbers_per_allocation": str(DEFAULT_NUMBERS_PER_ALLOCATION),
    "otp_group_url": DEFAULT_OTP_GROUP_URL,
    "range_display_labels": "{}",
    "range_service_map": "{}",
    "withdraws_paused": "false",
    "withdraw_methods": json.dumps(
        [{"name": name, "enabled": enabled} for name, enabled in DEFAULT_WITHDRAW_METHODS]
    ),
    "range_otp_rates": "{}",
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
    numbers_per_allocation: int = DEFAULT_NUMBERS_PER_ALLOCATION
    otp_group_url: str = DEFAULT_OTP_GROUP_URL
    range_display_labels: dict[str, str] = field(default_factory=dict)
    range_service_map: dict[str, str] = field(default_factory=dict)
    withdraws_paused: bool = False
    withdraw_methods: dict[str, bool] = field(
        default_factory=lambda: dict(DEFAULT_WITHDRAW_METHODS)
    )
    range_otp_rates: dict[str, Decimal] = field(default_factory=dict)

    def range_otp_rate(self, range_name: str | None) -> Decimal:
        return get_effective_range_rate(
            {"otp_rate_bdt": self.range_otp_rates.get(range_name or "")}
        )

    @property
    def enabled_withdraw_methods(self) -> tuple[str, ...]:
        return tuple(name for name, enabled in self.withdraw_methods.items() if enabled)

    @property
    def admin_id_set(self) -> frozenset[int]:
        return frozenset(self.admin_ids)

    def is_admin(self, telegram_id: int | None) -> bool:
        return telegram_id is not None and telegram_id in self.admin_ids

    def range_label(self, range_name: str) -> str:
        """Custom country label for a raw range name, or the raw name."""
        return self.range_display_labels.get(range_name, range_name)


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


def parse_numbers_per_allocation(raw: str | None) -> int:
    """Parse ``numbers_per_allocation`` as an integer in ``1..10``."""
    if raw is None or not str(raw).strip():
        return DEFAULT_NUMBERS_PER_ALLOCATION
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning(
            "Invalid numbers_per_allocation %r; using %s",
            raw,
            DEFAULT_NUMBERS_PER_ALLOCATION,
        )
        return DEFAULT_NUMBERS_PER_ALLOCATION
    if not MIN_NUMBERS_PER_ALLOCATION <= value <= MAX_NUMBERS_PER_ALLOCATION:
        logger.warning(
            "Out-of-range numbers_per_allocation %r; using %s",
            raw,
            DEFAULT_NUMBERS_PER_ALLOCATION,
        )
        return DEFAULT_NUMBERS_PER_ALLOCATION
    return value


def parse_otp_group_url(raw: str | None) -> str:
    """Return a trimmed http(s) URL, or an empty string when unset/invalid."""
    value = (raw or "").strip()
    if not value:
        return DEFAULT_OTP_GROUP_URL
    if not value.lower().startswith(("https://", "http://")):
        logger.warning("Invalid otp_group_url %r; ignoring it", raw)
        return DEFAULT_OTP_GROUP_URL
    return value


def parse_range_display_labels(raw: str | None) -> dict[str, str]:
    """Parse the ``range_display_labels`` JSON object (range name -> label)."""
    if raw is None or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("Invalid range_display_labels JSON; using raw range names")
        return {}
    if not isinstance(parsed, dict):
        logger.warning("range_display_labels is not a JSON object; using raw names")
        return {}
    labels: dict[str, str] = {}
    for key, value in parsed.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        clean_key = key.strip()
        clean_value = value.strip()
        if clean_key and clean_value:
            labels[clean_key] = clean_value
    return labels


def parse_range_service_map(raw: str | None) -> dict[str, str]:
    """Parse ``range_service_map`` (range_name -> assigned service_name)."""
    if raw is None or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("Invalid range_service_map JSON; using no assignments")
        return {}
    if not isinstance(parsed, dict):
        logger.warning("range_service_map is not a JSON object; using none")
        return {}
    mapping: dict[str, str] = {}
    for key, value in parsed.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        clean_key = key.strip()
        clean_value = value.strip()
        if clean_key and clean_value:
            mapping[clean_key] = clean_value
    return mapping


_RATE_QUANT = Decimal("0.01")


def get_effective_range_rate(range_row) -> Decimal:
    """Return the range's OTP rate as ``Decimal('0.00')`` when unset/zero.

    Accepts an ORM row, a mapping with ``otp_rate_bdt``, or any object with
    that attribute. There is deliberately no fallback to a global default.
    """
    if range_row is None:
        return Decimal("0.00")
    raw = (
        range_row.get("otp_rate_bdt")
        if isinstance(range_row, dict)
        else getattr(range_row, "otp_rate_bdt", None)
    )
    if raw is None:
        return Decimal("0.00")
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0.00")
    if not value.is_finite() or value <= 0:
        return Decimal("0.00")
    return value.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)


def parse_range_otp_rates(raw: str | None) -> dict[str, Decimal]:
    """Parse ``range_otp_rates`` JSON (range_name -> BDT rate)."""
    if raw is None or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("Invalid range_otp_rates JSON; using 0.00 for every range")
        return {}
    if not isinstance(parsed, dict):
        logger.warning("range_otp_rates is not a JSON object; using 0.00")
        return {}
    rates: dict[str, Decimal] = {}
    for key, value in parsed.items():
        if not isinstance(key, str) or not key.strip():
            continue
        try:
            rate = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            continue
        if not rate.is_finite() or rate < 0:
            continue
        rates[key.strip()] = rate.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)
    return rates


def parse_bool_setting(raw: str | None, fallback: bool = False) -> bool:
    """Public boolean parser for repositories that read bot_settings."""
    return _parse_bool(raw, fallback)


def parse_withdraw_methods(raw: str | None) -> dict[str, bool]:
    """Parse ``withdraw_methods`` JSON into an ordered ``name -> enabled``."""
    default = dict(DEFAULT_WITHDRAW_METHODS)
    if raw is None or not raw.strip():
        return default
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("Invalid withdraw_methods JSON; using defaults")
        return default
    if not isinstance(parsed, list):
        logger.warning("withdraw_methods is not a JSON list; using defaults")
        return default

    methods: dict[str, bool] = {}
    for item in parsed:
        if isinstance(item, str):
            name, enabled = item.strip(), True
        elif isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            enabled = bool(item.get("enabled", True))
        else:
            continue
        if not name or name in methods:
            continue
        methods[name[:MAX_WITHDRAW_METHOD_NAME]] = enabled
    return methods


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
        numbers_per_allocation=parse_numbers_per_allocation(
            raw.get("numbers_per_allocation")
        ),
        otp_group_url=parse_otp_group_url(raw.get("otp_group_url")),
        range_display_labels=parse_range_display_labels(
            raw.get("range_display_labels")
        ),
        range_service_map=parse_range_service_map(raw.get("range_service_map")),
        withdraws_paused=_parse_bool(raw.get("withdraws_paused"), False),
        withdraw_methods=parse_withdraw_methods(raw.get("withdraw_methods")),
        range_otp_rates=parse_range_otp_rates(raw.get("range_otp_rates")),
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
