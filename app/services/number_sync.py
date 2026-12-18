"""Periodic synchronisation of Lamix ranges/numbers into the local table.

When the Extended API is not enabled on the panel/account the service logs a
single clean warning, pauses itself for a cooldown and lets the bot continue
using the existing ``numbers`` rows (local fallback) without interruption.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.repositories import number_repo
from app.db.transaction import atomic
from app.services.lamix_client import (
    LamixAuthError,
    LamixClient,
    LamixError,
    LamixExtendedAPIDisabledError,
    LamixRateLimitError,
)

logger = logging.getLogger(__name__)


class NumberSyncService:
    def __init__(
        self,
        *,
        client: LamixClient,
        session_factory: async_sessionmaker[AsyncSession],
        interval_seconds: int = 900,
        extended_disabled_cooldown_seconds: int = 3600,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._session_factory = session_factory
        self._interval = max(60, int(interval_seconds))
        self._disabled_cooldown = max(60, int(extended_disabled_cooldown_seconds))
        self._clock = clock
        self._extended_disabled_until = 0.0

    @staticmethod
    def _build_records(
        numbers: list[dict[str, Any]], ranges: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        range_map: dict[str, dict[str, Any]] = {}
        for item in ranges:
            range_id = str(item.get("id") or "").strip()
            if range_id:
                range_map[range_id] = item

        records: list[dict[str, Any]] = []
        for item in numbers:
            msisdn = str(item.get("number") or "").strip()
            if not msisdn:
                continue
            range_id = str(item.get("rangeId") or "").strip() or None
            range_info = range_map.get(range_id or "")
            range_name = (
                (range_info or {}).get("name")
                or item.get("range")
                or "Unknown Range"
            )
            is_active = str(item.get("status") or "").lower() == "active"
            if range_info is not None and range_info.get("active") is False:
                is_active = False
            records.append(
                {
                    "msisdn": msisdn,
                    "range_name": str(range_name).strip() or "Unknown Range",
                    "range_id": range_id,
                    "active": is_active,
                }
            )
        return records

    async def sync_once(self) -> bool:
        """Fetch from Lamix and upsert locally. Never raises for normal errors."""
        now = self._clock()
        if now < self._extended_disabled_until:
            logger.debug("Lamix number sync paused (Extended API unavailable)")
            return False

        try:
            ranges = await self._client.get_ranges()
            numbers = await self._client.get_all_numbers(limit=500)
        except LamixExtendedAPIDisabledError as exc:
            self._extended_disabled_until = self._clock() + self._disabled_cooldown
            logger.warning(
                "Lamix Extended API is disabled (%s). Number sync is paused for "
                "%d minutes and the bot will use numbers stored in the local "
                "database instead.",
                exc.error_code,
                self._disabled_cooldown // 60,
            )
            return False
        except LamixAuthError as exc:
            logger.error(
                "Lamix rejected the API token during number sync (%s). "
                "Check LAMIX_API_TOKEN; using local numbers for now.",
                exc.error_code,
            )
            return False
        except LamixRateLimitError as exc:
            logger.warning(
                "Lamix rate-limited number sync; retrying in %.1fs. "
                "Using local numbers meanwhile.",
                exc.retry_after or 5.0,
            )
            return False
        except LamixError as exc:
            logger.warning(
                "Lamix number sync failed (%s); using local numbers.", exc
            )
            return False
        except Exception:  # noqa: BLE001 - background task must survive
            logger.exception("Unexpected error while fetching Lamix numbers")
            return False

        records = self._build_records(numbers, ranges)
        if not records:
            logger.info("Lamix returned no numbers to sync")
            return True

        try:
            async with self._session_factory() as session:
                async with atomic(session):
                    synced = await number_repo.upsert_synced_numbers(session, records)
        except Exception:  # noqa: BLE001 - keep local data untouched
            logger.exception("Failed to persist synced Lamix numbers")
            return False

        logger.info(
            "Synced %d Lamix numbers across %d ranges",
            synced,
            len({record["range_id"] or record["range_name"] for record in records}),
        )
        return True

    async def run(self) -> None:
        """Background loop: sync on start, then every configured interval."""
        while True:
            await self.sync_once()
            await asyncio.sleep(self._interval)
