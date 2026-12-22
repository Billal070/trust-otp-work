"""Per-panel number synchronisation."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Number
from app.db.repositories import number_repo, settings_repo
from app.db.transaction import atomic
from app.providers.registry import get_provider_for_panel
from app.services.settings_service import (
    parse_range_service_map,
    resolve_range_setting,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PanelSyncResult:
    fetched: int = 0
    added: int = 0
    error: str | None = None


async def sync_panel_numbers(
    panel,
    session: AsyncSession,
) -> PanelSyncResult:
    """Sync one panel's numbers, tagging every row with panel_id."""
    provider = None
    try:
        provider = get_provider_for_panel(panel)
        numbers = await provider.fetch_numbers()
        raw = await settings_repo.get_all(session)
        service_map = parse_range_service_map(
            raw.get("range_service_map")
        )
        records = [
            {
                "msisdn": item.phone_number,
                "range_name": item.range_name,
                "range_id": (item.metadata or {}).get("range_id"),
                "service_name": resolve_range_setting(
                    service_map, panel.id, item.range_name
                ),
                "panel_id": panel.id,
                "active": True,
            }
            for item in numbers
        ]
        unique_msisdns = list({record["msisdn"] for record in records})
        async with atomic(session):
            existing = 0
            if unique_msisdns:
                existing = int(
                    await session.scalar(
                        select(func.count(Number.id)).where(
                            Number.msisdn.in_(unique_msisdns)
                        )
                    )
                    or 0
                )
            await number_repo.upsert_synced_numbers(
                session, records, panel_id=panel.id
            )
        inserted = max(0, len(unique_msisdns) - existing)
        updated = max(0, len(unique_msisdns) - inserted)
        skipped = max(0, len(records) - len(unique_msisdns))
        logger.info(
            "Panel sync panel_id=%s fetched=%s inserted=%s updated=%s skipped=%s",
            panel.id,
            len(records),
            inserted,
            updated,
            skipped,
        )
        return PanelSyncResult(
            fetched=len(records),
            added=inserted,
        )
    except Exception as exc:  # noqa: BLE001 - isolate panel failures
        logger.exception(
            "Panel sync failed panel_id=%s panel=%s", panel.id, panel.name
        )
        return PanelSyncResult(error=str(exc))
    finally:
        if provider is not None:
            try:
                await provider.close()
            except Exception:  # noqa: BLE001
                logger.debug("Provider close failed", exc_info=True)
