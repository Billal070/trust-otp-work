"""Per-panel number synchronisation."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Number
from app.db.repositories import number_repo, panel_repo, settings_repo
from app.utils import iso_utc, now_utc
from app.db.transaction import atomic
from app.providers.registry import get_provider_for_panel
from app.services.panel_locks import get_panel_lock
from app.services.settings_service import (
    parse_range_service_map,
    resolve_range_setting,
)

logger = logging.getLogger(__name__)

LAST_SYNC_KEY = "last_multi_sync"
_SYNC_ALL_LOCK = asyncio.Lock()


@dataclass(frozen=True, slots=True)
class PanelSyncEntry:
    panel_id: int
    panel_name: str
    fetched: int
    added: int
    error: str | None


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
        async with get_panel_lock(panel.id):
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
        panel_repo.record_panel_success(
            panel, had_activity=bool(records)
        )
        await session.commit()
        return PanelSyncResult(
            fetched=len(records),
            added=inserted,
        )
    except Exception as exc:  # noqa: BLE001 - isolate panel failures
        logger.exception(
            "Panel sync failed panel_id=%s panel=%s", panel.id, panel.name
        )
        if hasattr(panel, "consecutive_failures"):
            panel_repo.record_panel_failure(
                panel,
                exc,
                secrets=(getattr(provider, "_api_key", "") or "",),
            )
            try:
                await session.commit()
            except Exception:  # noqa: BLE001 - health write is best effort
                await session.rollback()
        return PanelSyncResult(
            error=panel.last_error
            if hasattr(panel, "last_error") and panel.last_error
            else str(exc)
        )
    finally:
        if provider is not None:
            try:
                await provider.close()
            except Exception:  # noqa: BLE001
                logger.debug("Provider close failed", exc_info=True)


async def sync_all_active_panels(
    session: AsyncSession,
) -> list[PanelSyncEntry] | None:
    """Sync every active keyed panel; None when another sync is running."""
    if _SYNC_ALL_LOCK.locked():
        return None
    async with _SYNC_ALL_LOCK:
        panels = [
            panel
            for panel in await panel_repo.list_active(session)
            if (panel.api_key_encrypted or "").strip()
        ]
        entries: list[PanelSyncEntry] = []
        for panel in panels:
            result = await sync_panel_numbers(panel, session)
            entries.append(
                PanelSyncEntry(
                    panel_id=panel.id,
                    panel_name=panel.name,
                    fetched=result.fetched,
                    added=result.added,
                    error=result.error,
                )
            )
        return entries


def summarize_sync_entries(entries: list[PanelSyncEntry]) -> str:
    if not entries:
        return "No active panels with API keys."
    total = sum(entry.fetched for entry in entries)
    breakdown = ", ".join(
        f"{entry.panel_name}: {entry.fetched}" for entry in entries
    )
    errors = sum(1 for entry in entries if entry.error)
    suffix = f" · {errors} panel error(s)" if errors else ""
    return (
        f"Synced {total} numbers across {len(entries)} active panels "
        f"({breakdown}){suffix}"
    )


async def record_sync_summary(
    session: AsyncSession,
    entries: list[PanelSyncEntry],
    *,
    started_at: datetime,
    status: str | None = None,
) -> dict:
    raw = await settings_repo.get_all(session)
    try:
        previous = json.loads(raw.get(LAST_SYNC_KEY) or "{}")
    except json.JSONDecodeError:
        previous = {}
    finished = now_utc()
    has_errors = any(entry.error for entry in entries)
    summary = {
        "status": status
        or ("PARTIAL" if has_errors else "OK"),
        "attempt_at": iso_utc(started_at),
        "finished_at": iso_utc(finished),
        "result": summarize_sync_entries(entries),
        "last_success": (
            iso_utc(finished)
            if not has_errors
            else previous.get("last_success")
        ),
    }
    async with atomic(session):
        await settings_repo.upsert(
            session, LAST_SYNC_KEY, json.dumps(summary, ensure_ascii=False)
        )
    return summary


async def load_sync_summary(session: AsyncSession) -> dict:
    raw = await settings_repo.get_all(session)
    try:
        parsed = json.loads(raw.get(LAST_SYNC_KEY) or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}
