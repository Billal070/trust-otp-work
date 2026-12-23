"""Background multi-panel OTP polling and number-sync loops."""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.repositories import panel_repo
from app.services.multi_panel import poll_all_active_panels
from app.services.otp_poller import OTPPoller
from app.services.panel_sync import sync_panel_numbers
from app.services.settings_service import load_settings
from app.utils import iso_utc

logger = logging.getLogger(__name__)


class MultiPanelWorker:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        bot: Bot,
        app_settings: Settings,
        otp_poller: OTPPoller,
        otp_interval_seconds: float,
        sync_interval_seconds: int,
        alert_bot=None,
        admin_ids: tuple[int, ...] = (),
    ) -> None:
        self._session_factory = session_factory
        self._bot = bot
        self._app_settings = app_settings
        self._otp_poller = otp_poller
        self._otp_interval = max(1.0, float(otp_interval_seconds))
        self._sync_interval = max(60, int(sync_interval_seconds))
        self._alert_bot = alert_bot or bot
        self._admin_ids = admin_ids

    async def poll_once(self) -> bool:
        """Poll every active panel once. Returns False when no panels exist."""
        async with self._session_factory() as session:
            if await panel_repo.count_panels(session) == 0:
                return False
            current = await load_settings(session, self._app_settings)

            async def on_otp(panel, otp) -> None:
                record = {
                    "time": iso_utc(otp.received_at),
                    "cli": otp.sender,
                    "number": otp.phone_number,
                    "content": otp.sms_text,
                    "range": getattr(otp, "range_name", "") or "",
                    "status": "cleared",
                }
                try:
                    await self._otp_poller._handle_record(
                        record, current, panel_id=panel.id
                    )
                except Exception:  # noqa: BLE001 - one bad OTP is isolated
                    logger.exception(
                        "OTP delivery failed panel_id=%s panel=%s",
                        panel.id,
                        panel.name,
                    )

            from app.services.admin_rbac import resolve_alert_recipients

            await poll_all_active_panels(
                session,
                on_otp,
                alert_bot=self._alert_bot,
                admin_ids=resolve_alert_recipients(
                    self._app_settings, current, "numbers"
                ),
            )
        return True

    async def sync_once(self) -> list[tuple[int, int, str | None]]:
        results: list[tuple[int, int, str | None]] = []
        async with self._session_factory() as session:
            panels = [
                panel
                for panel in await panel_repo.list_active(session)
                if (panel.api_key_encrypted or "").strip()
            ]
            for panel in panels:
                result = await sync_panel_numbers(panel, session)
                results.append((panel.id, result.fetched, result.error))
        return results

    async def run_otp_loop(self) -> None:
        while True:
            started = asyncio.get_running_loop().time()
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the worker alive
                logger.exception("Multi-panel OTP loop failed")
            elapsed = asyncio.get_running_loop().time() - started
            await asyncio.sleep(max(0.0, self._otp_interval - elapsed))

    async def run_sync_loop(self) -> None:
        while True:
            try:
                await self.sync_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the worker alive
                logger.exception("Multi-panel number sync loop failed")
            await asyncio.sleep(self._sync_interval)
