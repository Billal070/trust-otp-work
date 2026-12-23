"""Owner/dynamic-admin RBAC and scoped alert routing (zero-migration)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.services import settings_service
from app.services.settings_service import BotSettings

logger = logging.getLogger(__name__)

SCOPES: tuple[str, ...] = ("support", "numbers", "withdrawals")
ALERT_SCOPES: tuple[str, ...] = SCOPES


def is_owner(app_settings: Settings, user_id: int) -> bool:
    return int(user_id) in set(app_settings.admin_ids)


def dynamic_admin(settings: BotSettings, user_id: int) -> dict | None:
    return settings.dynamic_admins.get(str(int(user_id)))


def is_any_admin(
    app_settings: Settings, settings: BotSettings, user_id: int
) -> bool:
    return is_owner(app_settings, user_id) or dynamic_admin(settings, user_id) is not None


def is_superadmin(
    app_settings: Settings, settings: BotSettings, user_id: int
) -> bool:
    if is_owner(app_settings, user_id):
        return True
    admin = dynamic_admin(settings, user_id)
    return bool(admin and admin.get("is_superadmin"))


def has_scope(
    app_settings: Settings,
    settings: BotSettings,
    user_id: int,
    scope: str,
) -> bool:
    if scope == "manage_admins":
        return is_owner(app_settings, user_id)
    if is_owner(app_settings, user_id):
        return True
    admin = dynamic_admin(settings, user_id)
    if admin is None:
        return False
    if admin.get("is_superadmin"):
        return True
    if scope in SCOPES:
        return scope in (admin.get("scopes") or [])
    return False  # general and unknown sections require owner/superadmin


def owner_alert_enabled(
    settings: BotSettings, owner_id: int, scope: str
) -> bool:
    prefs = settings.owner_alert_prefs.get(str(int(owner_id))) or {}
    return bool(prefs.get(scope, True))


def resolve_alert_recipients(
    app_settings: Settings, settings: BotSettings, scope: str
) -> list[int]:
    recipients: list[int] = []
    for raw_id, admin in settings.dynamic_admins.items():
        if not raw_id.isdigit():
            continue
        if admin.get("is_superadmin") or scope in (admin.get("scopes") or []):
            recipients.append(int(raw_id))
    for owner_id in app_settings.admin_ids:
        if owner_alert_enabled(settings, owner_id, scope):
            recipients.append(int(owner_id))
    if not recipients:
        # Zero-loss fallback: never drop a support/withdraw/panel alert.
        recipients = [int(owner_id) for owner_id in app_settings.admin_ids]
    # stable unique order
    return list(dict.fromkeys(recipients))


async def notify_admins_for_scope(
    bot,
    app_settings: Settings,
    settings: BotSettings,
    scope: str,
    text: str,
    reply_markup=None,
) -> list[int]:
    delivered: list[int] = []
    for admin_id in resolve_alert_recipients(app_settings, settings, scope):
        try:
            await bot.send_message(
                chat_id=admin_id,
                text=text,
                reply_markup=reply_markup,
                parse_mode="HTML",
            )
            delivered.append(admin_id)
        except Exception:  # noqa: BLE001 - one blocked admin must not stop others
            logger.warning(
                "Could not deliver %s alert to admin %s",
                scope,
                admin_id,
                exc_info=True,
            )
    return delivered


async def save_dynamic_admins(
    session: AsyncSession, admins: dict[str, dict]
) -> None:
    import json

    await settings_service.update_setting(
        session, "dynamic_admins", json.dumps(admins, ensure_ascii=False)
    )


async def save_owner_alert_prefs(
    session: AsyncSession, prefs: dict[str, dict[str, bool]]
) -> None:
    import json

    await settings_service.update_setting(
        session, "owner_alert_prefs", json.dumps(prefs, ensure_ascii=False)
    )


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
