"""Seed the default Lamix panel and backfill existing rows."""

from __future__ import annotations

import json
import logging

from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.config import Settings
from app.db.models import Number, NumberStatus, OTPLog, Panel
from app.db.repositories import settings_repo
from app.db.transaction import atomic
from app.security.crypto import encrypt_secret

logger = logging.getLogger(__name__)


async def ensure_default_panel(
    session: AsyncSession, app_settings: Settings
) -> Panel:
    """Create/return the Lamix panel and backfill NULL panel_id rows."""
    panel = (
        await session.scalars(
            select(Panel).where(func.lower(Panel.name) == "lamix")
        )
    ).first()
    if panel is None:
        raw = await settings_repo.get_all(session)
        extra = {
            "number_source": raw.get("lamix_number_source") or "cdrs"
        }
        async with atomic(session):
            panel = Panel(
                name="Lamix",
                provider_type="lamix",
                base_url=app_settings.lamix_api_base_url,
                api_key_encrypted=encrypt_secret(
                    app_settings.lamix_api_token
                ),
                is_active=True,
                poll_cursor=raw.get("otp_poll_cursor") or None,
                extra_config=json.dumps(extra),
            )
            session.add(panel)
            await session.flush()
        logger.info("Seeded default Lamix panel id=%s", panel.id)

    # Zero-downtime backfill: existing stock and OTP rows belong to Lamix.
    # Guard the numbers update against uq_numbers_panel_msisdn: a legacy NULL
    # row may share its msisdn with a row already owned by this panel, and
    # inactive rows were deliberately detached on panel deletion (P0-4).
    existing = aliased(Number)
    async with atomic(session):
        await session.execute(
            update(Number)
            .where(
                Number.panel_id.is_(None),
                Number.status != NumberStatus.INACTIVE,
                ~exists(
                    select(existing.id).where(
                        existing.panel_id == panel.id,
                        existing.msisdn == Number.msisdn,
                    )
                ),
            )
            .values(panel_id=panel.id)
            .execution_options(synchronize_session=False)
        )
        await session.execute(
            update(OTPLog)
            .where(OTPLog.panel_id.is_(None))
            .values(panel_id=panel.id)
            .execution_options(synchronize_session=False)
        )
    return panel
