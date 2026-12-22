"""Isolated multi-panel polling helpers."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Panel
from app.providers.base import BasePanelProvider, ProviderOTP
from app.providers.registry import get_provider_for_panel

logger = logging.getLogger(__name__)


async def poll_panels_isolated(
    panels: list,
    providers: Mapping[int, BasePanelProvider],
    on_otp: Callable[[object, ProviderOTP], Awaitable[None]],
) -> dict[int, str | None]:
    """Poll each panel independently; one failure never stops the others."""
    cursors: dict[int, str | None] = {}
    for panel in panels:
        provider = providers.get(panel.id)
        if provider is None:
            continue
        try:
            result = await provider.poll_otps(panel.poll_cursor)
        except Exception:  # noqa: BLE001 - isolate panels from each other
            logger.exception(
                "Panel poll failed panel_id=%s panel=%s",
                panel.id,
                panel.name,
            )
            cursors[panel.id] = panel.poll_cursor
            continue
        for otp in result.otps:
            await on_otp(panel, otp)
        panel.poll_cursor = result.next_cursor
        cursors[panel.id] = result.next_cursor
    return cursors


async def poll_all_active_panels(
    session: AsyncSession,
    on_otp: Callable[[object, ProviderOTP], Awaitable[None]],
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
        cursors = await poll_panels_isolated(panels, providers, on_otp)
        await session.commit()
        return cursors
    finally:
        for provider in providers.values():
            try:
                await provider.close()
            except Exception:  # noqa: BLE001
                logger.debug("Provider close failed", exc_info=True)
