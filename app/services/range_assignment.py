"""Per-range service assignment shared by the admin panel and sync."""

from __future__ import annotations

import json

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories import number_repo, settings_repo
from app.db.transaction import atomic
from app.services.settings_service import parse_range_service_map

RANGE_SERVICE_MAP_KEY = "range_service_map"


async def assign_range_service(
    session: AsyncSession, *, range_name: str, service_name: str | None
) -> tuple[int, dict[str, str]]:
    """Assign (or unassign) one range in the map and on its unused rows.

    The ``range_service_map`` setting and ``numbers.service_name`` update
    commit together inside one :func:`atomic` transaction. Already-used rows
    are never modified.
    """
    raw = await settings_repo.get_all(session)
    mapping = parse_range_service_map(raw.get(RANGE_SERVICE_MAP_KEY))
    if service_name:
        mapping[range_name] = service_name
    else:
        mapping.pop(range_name, None)

    async with atomic(session):
        updated = await number_repo.set_service_for_range(
            session, range_name=range_name, service_name=service_name
        )
        await settings_repo.upsert(
            session,
            RANGE_SERVICE_MAP_KEY,
            json.dumps(mapping, ensure_ascii=False),
        )
    return updated, mapping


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
