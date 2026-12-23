"""CRUD for multi-panel configuration."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Number, OTPLog, Panel, utcnow
from app.db.transaction import atomic
from app.security.sanitize import sanitize_panel_error

PANEL_ALERT_FAILURE_THRESHOLD = 3
PANEL_ALERT_COOLDOWN = timedelta(minutes=30)
PANEL_HEALTH_WRITE_INTERVAL = timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class PanelHealthUpdate:
    alert_needed: bool = False
    recovered: bool = False
    wrote_success: bool = False


async def count_panels(session: AsyncSession) -> int:
    return int(await session.scalar(select(func.count(Panel.id))) or 0)


async def list_panels(session: AsyncSession) -> list[Panel]:
    return list(
        (await session.scalars(select(Panel).order_by(Panel.id.asc()))).all()
    )


async def list_active(session: AsyncSession) -> list[Panel]:
    return list(
        (
            await session.scalars(
                select(Panel)
                .where(Panel.is_active.is_(True))
                .order_by(Panel.id.asc())
            )
        ).all()
    )


async def get(session: AsyncSession, panel_id: int) -> Panel | None:
    return await session.get(Panel, panel_id)


async def get_by_provider_type(
    session: AsyncSession, provider_type: str
) -> Panel | None:
    return (
        await session.scalars(
            select(Panel)
            .where(Panel.provider_type == provider_type)
            .order_by(Panel.id.asc())
            .limit(1)
        )
    ).first()


async def get_by_provider_types(
    session: AsyncSession, provider_types: Sequence[str]
) -> list[Panel]:
    if not provider_types:
        return []
    return list(
        (
            await session.scalars(
                select(Panel)
                .where(Panel.provider_type.in_(list(provider_types)))
                .order_by(Panel.id.asc())
            )
        ).all()
    )


async def set_api_key(
    session: AsyncSession, panel: Panel, api_key_encrypted: str
) -> Panel:
    async with atomic(session):
        if not (panel.api_key_encrypted or "").strip():
            panel.is_active = True
        panel.api_key_encrypted = api_key_encrypted
        panel.updated_at = utcnow()
        await session.flush()
        return panel


async def clear_api_key(session: AsyncSession, panel: Panel) -> Panel:
    async with atomic(session):
        panel.api_key_encrypted = ""
        panel.is_active = False
        panel.updated_at = utcnow()
        await session.flush()
        return panel


async def counts(session: AsyncSession) -> tuple[int, int, int]:
    row = (
        await session.execute(
            select(
                func.count(Panel.id),
                func.count(Panel.id).filter(Panel.is_active.is_(True)),
                func.count(Panel.id).filter(Panel.is_active.is_(False)),
            )
        )
    ).one()
    return int(row[0] or 0), int(row[1] or 0), int(row[2] or 0)


async def name_exists(session: AsyncSession, name: str) -> bool:
    return (
        await session.scalar(
            select(Panel.id).where(func.lower(Panel.name) == name.strip().lower())
        )
    ) is not None


async def create(
    session: AsyncSession,
    *,
    name: str,
    provider_type: str,
    base_url: str,
    api_key_encrypted: str,
) -> Panel:
    async with atomic(session):
        panel = Panel(
            name=name.strip(),
            provider_type=provider_type,
            base_url=base_url.strip(),
            api_key_encrypted=api_key_encrypted,
            is_active=True,
        )
        session.add(panel)
        await session.flush()
        return panel


async def update_fields(
    session: AsyncSession,
    panel_id: int,
    *,
    base_url: str | None = None,
    api_key_encrypted: str | None = None,
) -> Panel | None:
    async with atomic(session):
        panel = await session.get(Panel, panel_id)
        if panel is None:
            return None
        if base_url is not None:
            panel.base_url = base_url.strip()
        if api_key_encrypted is not None:
            panel.api_key_encrypted = api_key_encrypted
        panel.updated_at = utcnow()
        await session.flush()
        return panel


async def toggle_active(session: AsyncSession, panel_id: int) -> Panel | None:
    async with atomic(session):
        panel = await session.get(Panel, panel_id)
        if panel is None:
            return None
        panel.is_active = not panel.is_active
        panel.updated_at = utcnow()
        await session.flush()
        return panel


async def set_cursor(
    session: AsyncSession, panel_id: int, cursor: str | None
) -> None:
    async with atomic(session):
        panel = await session.get(Panel, panel_id)
        if panel is not None:
            panel.poll_cursor = cursor
            panel.updated_at = utcnow()


def record_panel_failure(
    panel: Panel,
    error: Exception | str,
    *,
    secrets: tuple[str, ...] = (),
    now: datetime | None = None,
) -> bool:
    """Update health on failure. Returns True when an alert should be sent."""
    moment = now or utcnow()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    panel.consecutive_failures = int(panel.consecutive_failures or 0) + 1
    panel.last_error = sanitize_panel_error(error, secrets)
    last_alert = panel.last_alerted_at
    if last_alert is not None and last_alert.tzinfo is None:
        last_alert = last_alert.replace(tzinfo=timezone.utc)
    if panel.consecutive_failures >= PANEL_ALERT_FAILURE_THRESHOLD and (
        last_alert is None or moment - last_alert >= PANEL_ALERT_COOLDOWN
    ):
        panel.last_alerted_at = moment
        return True
    return False


def record_panel_success(
    panel: Panel,
    *,
    had_activity: bool = False,
    now: datetime | None = None,
) -> PanelHealthUpdate:
    """Update health on success with throttled heartbeat writes."""
    moment = now or utcnow()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    recovering = bool(
        panel.consecutive_failures or panel.last_error is not None
    )
    had_alert = panel.last_alerted_at is not None
    if recovering:
        panel.consecutive_failures = 0
        panel.last_error = None
        panel.last_alerted_at = None
        panel.last_success_at = moment
        return PanelHealthUpdate(recovered=had_alert, wrote_success=True)

    last_success = panel.last_success_at
    if last_success is not None and last_success.tzinfo is None:
        last_success = last_success.replace(tzinfo=timezone.utc)
    if (
        had_activity
        or last_success is None
        or moment - last_success >= PANEL_HEALTH_WRITE_INTERVAL
    ):
        panel.last_success_at = moment
        return PanelHealthUpdate(wrote_success=True)
    return PanelHealthUpdate()


async def delete(session: AsyncSession, panel_id: int) -> bool:
    """Safely delete a panel without re-exposing its stock as legacy rows.

    Locked allocations block deletion. Every other number is marked inactive
    before being detached, so ``panel_id IS NULL`` rows can never reappear as
    available stock.
    """
    async with atomic(session):
        panel = await session.get(Panel, panel_id)
        if panel is None:
            return False
        locked = int(
            await session.scalar(
                select(func.count(Number.id)).where(
                    Number.panel_id == panel_id,
                    Number.status == "locked",
                )
            )
            or 0
        )
        if locked:
            raise ValueError(
                f"Panel has {locked} locked user allocation(s); "
                "release them before deleting."
            )
        await session.execute(
            update(Number)
            .where(Number.panel_id == panel_id)
            .values(status="inactive", panel_id=None)
        )
        await session.execute(
            update(OTPLog).where(OTPLog.panel_id == panel_id).values(panel_id=None)
        )
        await session.delete(panel)
        return True
