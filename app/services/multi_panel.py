"""Isolated multi-panel polling helpers."""

from __future__ import annotations

import html
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Panel
from app.db.repositories import panel_repo
from app.providers.base import BasePanelProvider, ProviderOTP
from app.providers.registry import get_provider_for_panel

logger = logging.getLogger(__name__)


async def _notify_admins(bot, admin_ids: Sequence[int], text: str) -> None:
    if bot is None:
        return
    for admin_id in admin_ids:
        try:
            await bot.send_message(
                chat_id=int(admin_id), text=text, parse_mode="HTML"
            )
        except Exception:  # noqa: BLE001 - alerting must never break polling
            logger.warning(
                "Could not send panel health alert to %s",
                admin_id,
                exc_info=True,
            )


async def poll_panels_isolated(
    panels: list,
    providers: Mapping[int, BasePanelProvider],
    on_otp: Callable[[object, ProviderOTP], Awaitable[None]],
    *,
    session: AsyncSession | None = None,
    alert_bot=None,
    admin_ids: Sequence[int] = (),
) -> dict[int, str | None]:
    """Poll each panel independently; one failure never stops the others."""
    cursors: dict[int, str | None] = {}
    for panel in panels:
        provider = providers.get(panel.id)
        if provider is None:
            continue
        try:
            result = await provider.poll_otps(panel.poll_cursor)
        except Exception as exc:  # noqa: BLE001 - isolate panels from each other
            logger.exception(
                "Panel poll failed panel_id=%s panel=%s",
                panel.id,
                panel.name,
            )
            if session is not None and hasattr(panel, "consecutive_failures"):
                secrets = (getattr(provider, "_api_key", "") or "",)
                alert = panel_repo.record_panel_failure(
                    panel, exc, secrets=secrets
                )
                if alert:
                    await _notify_admins(
                        alert_bot,
                        admin_ids,
                        "⚠️ <b>Panel Alert</b>\n"
                        f"Panel: <b>{html.escape(panel.name)}</b>\n"
                        f"Provider: <code>{html.escape(panel.provider_type)}</code>\n"
                        f"Consecutive failures: <b>{panel.consecutive_failures}</b>\n"
                        f"Error: <code>{html.escape(panel.last_error or '')}</code>",
                    )
            cursors[panel.id] = panel.poll_cursor
            continue

        if session is not None and hasattr(panel, "consecutive_failures"):
            health = panel_repo.record_panel_success(
                panel, had_activity=bool(result.otps)
            )
            if health.recovered:
                await _notify_admins(
                    alert_bot,
                    admin_ids,
                    "✅ <b>Panel Recovered</b>\n"
                    f"Panel: <b>{html.escape(panel.name)}</b>\n"
                    f"Provider: <code>{html.escape(panel.provider_type)}</code>",
                )
        for otp in result.otps:
            await on_otp(panel, otp)
        panel.poll_cursor = result.next_cursor
        cursors[panel.id] = result.next_cursor
    return cursors


async def poll_all_active_panels(
    session: AsyncSession,
    on_otp: Callable[[object, ProviderOTP], Awaitable[None]],
    *,
    alert_bot=None,
    admin_ids: Sequence[int] = (),
) -> dict[int, str | None]:
    panels = list(
        (
            await session.scalars(
                select(Panel).where(Panel.is_active.is_(True))
            )
        ).all()
    )
    providers: dict[int, BasePanelProvider] = {}
    try:
        for panel in panels:
            if not (panel.api_key_encrypted or "").strip():
                logger.info(
                    "Skipping panel without API key panel_id=%s panel=%s",
                    panel.id,
                    panel.name,
                )
                continue
            try:
                providers[panel.id] = get_provider_for_panel(panel)
            except Exception:  # noqa: BLE001 - bad panel config is isolated
                logger.exception(
                    "Could not build provider panel_id=%s panel=%s",
                    panel.id,
                    panel.name,
                )
        cursors = await poll_panels_isolated(
            panels,
            providers,
            on_otp,
            session=session,
            alert_bot=alert_bot,
            admin_ids=admin_ids,
        )
        await session.commit()
        return cursors
    finally:
        for provider in providers.values():
            try:
                await provider.close()
            except Exception:  # noqa: BLE001
                logger.debug("Provider close failed", exc_info=True)
