"""Periodic synchronisation of Lamix ranges/numbers into the local table.

When the Extended API is not enabled on the panel/account the service logs a
single clean warning, pauses itself for a cooldown and lets the bot continue
using the existing ``numbers`` rows (local fallback) without interruption.

The Lamix number source (``cdrs`` or ``generated``) is read dynamically from
``bot_settings.lamix_number_source`` on every sync. The last attempt result
and error are tracked in memory so the Phase 2 admin panel can display the
live sync state and trigger an immediate forced sync.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import utcnow
from app.db.repositories import number_repo, settings_repo
from app.db.transaction import atomic
from app.services.lamix_client import (
    LamixAuthError,
    LamixClient,
    LamixError,
    LamixExtendedAPIDisabledError,
    LamixRateLimitError,
)
from app.services.settings_service import (
    DEFAULT_NUMBER_SOURCE,
    parse_number_source,
    parse_range_service_map,
)
from app.utils import normalize_msisdn

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SyncStatus:
    """In-memory snapshot of the number sync worker state."""

    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    last_result: str | None = None
    last_error: str | None = None
    last_source: str | None = None
    synced_count: int | None = None
    paused_seconds_remaining: int = 0
    in_progress: bool = False

    @property
    def last_attempt_ok(self) -> bool | None:
        """``True``/``False`` for the last finished attempt, else ``None``."""
        if self.last_attempt_at is None:
            return None
        return self.last_error is None

    @property
    def paused(self) -> bool:
        return self.paused_seconds_remaining > 0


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
        self._lock = asyncio.Lock()
        self._last_attempt_at: datetime | None = None
        self._last_success_at: datetime | None = None
        self._last_result: str | None = None
        self._last_error: str | None = None
        self._last_source: str | None = None
        self._synced_count: int | None = None
        self._in_progress = False

    # ─────────────────────────────────────────────────────────────────────
    # Status
    # ─────────────────────────────────────────────────────────────────────
    @property
    def status(self) -> SyncStatus:
        remaining = 0
        now = self._clock()
        if now < self._extended_disabled_until:
            remaining = max(1, int(self._extended_disabled_until - now))
        return SyncStatus(
            last_attempt_at=self._last_attempt_at,
            last_success_at=self._last_success_at,
            last_result=self._last_result,
            last_error=self._last_error,
            last_source=self._last_source,
            synced_count=self._synced_count,
            paused_seconds_remaining=remaining,
            in_progress=self._in_progress,
        )

    @staticmethod
    def _status_code(exc: LamixError, default: int) -> int:
        code = getattr(exc, "status_code", None)
        return int(code) if code else default

    @staticmethod
    def _error_code(exc: LamixError, default: str) -> str:
        code = getattr(exc, "error_code", None)
        return str(code) if code else default

    @staticmethod
    def _build_records(
        numbers: list[dict[str, Any]],
        ranges: list[dict[str, Any]],
        range_service_map: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        service_map = range_service_map or {}
        range_map: dict[str, dict[str, Any]] = {}
        for item in ranges:
            range_id = str(item.get("id") or "").strip()
            if range_id:
                range_map[range_id] = item

        records: list[dict[str, Any]] = []
        for item in numbers:
            # Canonical digits-only form: +213..., 213 ... and 213... must all
            # resolve to the same row (never duplicate stock).
            msisdn = normalize_msisdn(item.get("number"))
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
            clean_range_name = str(range_name).strip() or "Unknown Range"
            records.append(
                {
                    "msisdn": msisdn,
                    "range_name": clean_range_name,
                    "range_id": range_id,
                    "service_name": service_map.get(clean_range_name),
                    "active": is_active,
                }
            )
        return records

    async def _resolve_runtime_config(self) -> tuple[str, dict[str, str]]:
        """Read the dynamic number source and range→service map."""
        try:
            async with self._session_factory() as session:
                raw = await settings_repo.get_all(session)
            return (
                parse_number_source(raw.get("lamix_number_source")),
                parse_range_service_map(raw.get("range_service_map")),
            )
        except Exception:  # noqa: BLE001 - fall back to the safe defaults
            logger.warning(
                "Could not read number sync settings from bot_settings; "
                "using %r and no service assignments for this sync",
                DEFAULT_NUMBER_SOURCE,
                exc_info=True,
            )
            return DEFAULT_NUMBER_SOURCE, {}

    async def _resolve_source(self) -> str:
        """Backwards-compatible helper returning just the number source."""
        source, _ = await self._resolve_runtime_config()
        return source

    # ─────────────────────────────────────────────────────────────────────
    # Sync
    # ─────────────────────────────────────────────────────────────────────
    async def sync_once(self, *, force: bool = False) -> bool:
        """Fetch from Lamix and upsert locally. Never raises for normal errors.

        ``force=True`` bypasses the Extended API cooldown (used by the admin
        panel's "Sync Now" button). Synchronisation is serialized with a lock
        so a manual trigger cannot overlap the periodic worker.
        """
        async with self._lock:
            now = self._clock()
            if not force and now < self._extended_disabled_until:
                logger.debug("Lamix number sync paused (Extended API unavailable)")
                return False

            self._in_progress = True
            attempt_at = utcnow()
            self._last_attempt_at = attempt_at
            self._last_error = None
            self._last_result = None
            self._synced_count = None
            try:
                source, range_service_map = await self._resolve_runtime_config()
                self._last_source = source

                try:
                    ranges = await self._client.get_ranges()
                    numbers = await self._client.get_all_numbers(
                        limit=500, source=source
                    )
                except LamixExtendedAPIDisabledError as exc:
                    self._extended_disabled_until = (
                        self._clock() + self._disabled_cooldown
                    )
                    status_code = self._status_code(exc, 403)
                    error_code = self._error_code(exc, "extended_api_disabled")
                    self._last_result = f"{status_code} {error_code}"
                    self._last_error = (
                        f"{status_code} {error_code} — Lamix Extended API is disabled. "
                        f"Sync paused for {self._disabled_cooldown // 60} minutes; "
                        "using local numbers."
                    )
                    logger.warning(
                        "Lamix Extended API is disabled (%s). Number sync is paused for "
                        "%d minutes and the bot will use numbers stored in the local "
                        "database instead.",
                        exc.error_code,
                        self._disabled_cooldown // 60,
                    )
                    return False
                except LamixAuthError as exc:
                    status_code = self._status_code(exc, 401)
                    error_code = self._error_code(exc, "unauthorized")
                    self._last_result = f"{status_code} {error_code}"
                    self._last_error = (
                        f"{status_code} {error_code} — Lamix rejected the API token"
                    )
                    logger.error(
                        "Lamix rejected the API token during number sync (%s). "
                        "Check LAMIX_API_TOKEN; using local numbers for now.",
                        exc.error_code,
                    )
                    return False
                except LamixRateLimitError as exc:
                    retry_after = float(exc.retry_after or 5.0)
                    self._last_result = f"429 rate_limited (retry in {retry_after:.1f}s)"
                    self._last_error = (
                        f"429 rate_limited — retry in {retry_after:.1f}s"
                    )
                    logger.warning(
                        "Lamix rate-limited number sync; retrying in %.1fs. "
                        "Using local numbers meanwhile.",
                        retry_after,
                    )
                    return False
                except LamixError as exc:
                    self._last_result = str(exc)
                    self._last_error = str(exc)
                    logger.warning(
                        "Lamix number sync failed (%s); using local numbers.", exc
                    )
                    return False
                except Exception as exc:  # noqa: BLE001 - background task must survive
                    self._last_result = f"Unexpected error: {exc}"
                    self._last_error = f"Unexpected error: {exc}"
                    logger.exception("Unexpected error while fetching Lamix numbers")
                    return False

                # A successful API call means the Extended API is reachable
                # again, regardless of whether this run was forced.
                self._extended_disabled_until = 0.0

                records = self._build_records(
                    numbers, ranges, range_service_map
                )
                if not records:
                    self._last_result = "Lamix returned no numbers to sync"
                    self._last_error = None
                    self._synced_count = 0
                    self._last_success_at = utcnow()
                    logger.info("Lamix returned no numbers to sync")
                    return True

                try:
                    async with self._session_factory() as session:
                        async with atomic(session):
                            synced = await number_repo.upsert_synced_numbers(
                                session, records, panel_id=None
                            )
                except Exception as exc:  # noqa: BLE001 - keep local data untouched
                    self._last_result = f"Failed to persist synced numbers: {exc}"
                    self._last_error = f"Failed to persist synced numbers: {exc}"
                    logger.exception("Failed to persist synced Lamix numbers")
                    return False

                range_count = len(
                    {
                        record["range_id"] or record["range_name"]
                        for record in records
                    }
                )
                self._synced_count = synced
                self._last_result = (
                    f"Synced {synced} Lamix numbers across {range_count} ranges"
                )
                self._last_error = None
                self._last_success_at = utcnow()
                logger.info(
                    "Synced %d Lamix numbers across %d ranges",
                    synced,
                    range_count,
                )
                return True
            finally:
                self._in_progress = False

    async def run(self) -> None:
        """Background loop: sync on start, then every configured interval."""
        while True:
            await self.sync_once()
            await asyncio.sleep(self._interval)
