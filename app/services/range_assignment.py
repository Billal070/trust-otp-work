"""Per-range service assignment shared by the admin panel and sync."""

from __future__ import annotations

import json

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories import number_repo, settings_repo
from app.db.transaction import atomic
from app.services.settings_service import (
    parse_range_display_labels,
    parse_range_otp_rates,
    parse_range_service_map,
)

RANGE_SERVICE_MAP_KEY = "range_service_map"
RANGE_LABELS_KEY = "range_display_labels"
RANGE_RATES_KEY = "range_otp_rates"


async def assign_range_service(
    session: AsyncSession,
    *,
    range_name: str,
    service_name: str | None,
    panel_id: int | None = None,
) -> tuple[int, dict[str, str]]:
    """Assign (or unassign) one range in the map and on its unused rows.

    The ``range_service_map`` setting and ``numbers.service_name`` update
    commit together inside one :func:`atomic` transaction. Already-used rows
    are never modified.
    """
    raw = await settings_repo.get_all(session)
    mapping = parse_range_service_map(raw.get(RANGE_SERVICE_MAP_KEY))
    key = f"panel:{panel_id}:{range_name}" if panel_id is not None else range_name
    if service_name:
        mapping[key] = service_name
    else:
        mapping.pop(key, None)

    async with atomic(session):
        updated = await number_repo.set_service_for_range(
            session,
            range_name=range_name,
            service_name=service_name,
            panel_id=panel_id,
        )
        await settings_repo.upsert(
            session,
            RANGE_SERVICE_MAP_KEY,
            json.dumps(mapping, ensure_ascii=False),
        )
    return updated, mapping


async def delete_range_completely(
    session: AsyncSession,
    *,
    range_id: str | None,
    range_name: str,
    panel_id: int | None = None,
) -> int:
    """Delete a whole range locally and forget its label/service mapping.

    One :func:`atomic` transaction removes every ``numbers`` row of the range
    (available, inactive and used) and prunes ``range_display_labels`` /
    ``range_service_map``. No Lamix API call is made; a later sync re-creates
    the range if Lamix still returns it.
    """
    raw = await settings_repo.get_all(session)
    labels = parse_range_display_labels(raw.get(RANGE_LABELS_KEY))
    mapping = parse_range_service_map(raw.get(RANGE_SERVICE_MAP_KEY))
    rates = parse_range_otp_rates(raw.get(RANGE_RATES_KEY))
    key = f"panel:{panel_id}:{range_name}" if panel_id is not None else range_name
    labels.pop(key, None)
    mapping.pop(key, None)
    rates.pop(key, None)

    async with atomic(session):
        deleted = await number_repo.delete_all_numbers_in_range(
            session,
            range_id=range_id,
            range_name=range_name,
            panel_id=panel_id,
        )
        await settings_repo.upsert(
            session,
            RANGE_LABELS_KEY,
            json.dumps(labels, ensure_ascii=False),
        )
        await settings_repo.upsert(
            session,
            RANGE_SERVICE_MAP_KEY,
            json.dumps(mapping, ensure_ascii=False),
        )
        await settings_repo.upsert(
            session,
            RANGE_RATES_KEY,
            json.dumps(
                {name: f"{value:.2f}" for name, value in rates.items()},
                ensure_ascii=False,
            ),
        )
    return deleted


async def unassign_service_everywhere(
    session: AsyncSession, service_name: str
) -> list[str]:
    """Detach every range mapped to a service that was just removed."""
    raw = await settings_repo.get_all(session)
    mapping = parse_range_service_map(raw.get(RANGE_SERVICE_MAP_KEY))
    removed_ranges = [
        range_name
        for range_name, assigned in mapping.items()
        if assigned == service_name
    ]
    if not removed_ranges:
        return []
    for range_name in removed_ranges:
        mapping.pop(range_name, None)

    async with atomic(session):
        for range_name in removed_ranges:
            await number_repo.set_service_for_range(
                session, range_name=range_name, service_name=None
            )
        await settings_repo.upsert(
            session,
            RANGE_SERVICE_MAP_KEY,
            json.dumps(mapping, ensure_ascii=False),
        )
    return removed_ranges
