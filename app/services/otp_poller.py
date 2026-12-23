"""Background OTP polling worker.

Runs as an ``asyncio`` task alongside the user bot. Every few seconds it
fetches ``GET /api/v1/messages`` for an overlapping UTC window, ignores
non-earning statuses, deduplicates records in PostgreSQL, forwards new OTPs to
the Telegram group and the number's current holder, and credits rewards
atomically.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import OTPStatus
from app.db.repositories import otp_repo, settings_repo
from app.db.transaction import atomic
from app.services.lamix_client import (
    LamixAuthError,
    LamixClient,
    LamixError,
    LamixRateLimitError,
)
from app.services.otp_formatting import (
    build_credit_notification,
    build_group_forward_card,
    build_user_inbox_card,
    extract_otp,
)
from app.services.referrals import (
    build_verify_bonus_notification,
    maybe_pay_verify_bonus,
)
from app.services.settings_service import BotSettings, load_settings
from app.utils import iso_utc, normalize_msisdn, now_utc, parse_api_time

logger = logging.getLogger(__name__)

_MAX_POLL_RECORDS = 1000
# Persisted poll cursor so a Railway redeploy resumes where it stopped.
_CURSOR_SETTING_KEY = "otp_poll_cursor"


class OTPPoller:
    def __init__(
        self,
        *,
        client: LamixClient,
        bot: Bot,
        session_factory: async_sessionmaker[AsyncSession],
        app_settings: Settings,
        interval_seconds: float | None = None,
        initial_lookback_seconds: int | None = None,
        overlap_seconds: int | None = None,
    ) -> None:
        self._client = client
        self._bot = bot
        self._session_factory = session_factory
        self._app_settings = app_settings
        self._interval = float(
            interval_seconds
            if interval_seconds is not None
            else app_settings.otp_poll_interval_seconds
        )
        self._initial_lookback = int(
            initial_lookback_seconds
            if initial_lookback_seconds is not None
            else app_settings.otp_poll_initial_lookback_seconds
        )
        self._overlap = int(
            overlap_seconds
            if overlap_seconds is not None
            else app_settings.otp_poll_overlap_seconds
        )
        self._last_window_end: datetime | None = None

    @property
    def last_window_end(self) -> datetime | None:
        return self._last_window_end

    async def _load_settings(self) -> BotSettings:
        async with self._session_factory() as session:
            return await load_settings(session, self._app_settings)

    async def _maybe_verify_referral(self, user_id: int) -> None:
        """Pay the 10-OTP referral bonus (once) and notify the referrer."""
        try:
            async with self._session_factory() as session:
                bonus = await maybe_pay_verify_bonus(session, user_id)
            if bonus is not None:
                await self._send_safe(
                    bonus.referrer.telegram_id,
                    build_verify_bonus_notification(bonus),
                    label="referral verification bonus",
                )
        except Exception:  # noqa: BLE001 - referral must never break polling
            logger.exception("Referral verification failed for user %s", user_id)

    async def _load_saved_cursor(self) -> datetime | None:
        """Restore the last completed poll window from bot_settings."""
        try:
            async with self._session_factory() as session:
                raw = await settings_repo.get_all(session)
            value = (raw.get(_CURSOR_SETTING_KEY) or "").strip()
            return parse_api_time(value) if value else None
        except Exception:  # noqa: BLE001 - cursor persistence is best effort
            logger.debug("Could not load OTP poll cursor", exc_info=True)
            return None

    async def _save_cursor(self, window_end: datetime) -> None:
        try:
            async with self._session_factory() as session:
                async with atomic(session):
                    await settings_repo.upsert(
                        session, _CURSOR_SETTING_KEY, iso_utc(window_end)
                    )
        except Exception:  # noqa: BLE001 - never fail polling over a cursor write
            logger.debug("Could not persist OTP poll cursor", exc_info=True)

    async def _send_safe(
        self,
        chat_id: int,
        text: str,
        *,
        label: str,
        reply_markup: Any = None,
    ) -> bool:
        """Send an HTML message, handling flood-wait and blocked-chat errors."""
        try:
            await self._bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode="HTML",
                reply_markup=reply_markup,
            )
            return True
        except TelegramRetryAfter as exc:
            wait_seconds = max(1.0, float(getattr(exc, "retry_after", 1.0)))
            logger.warning(
                "Telegram flood limit while sending %s to %s; waiting %.1fs",
                label,
                chat_id,
                wait_seconds,
            )
            await asyncio.sleep(wait_seconds + 0.5)
            try:
                await self._bot.send_message(
                    chat_id=chat_id,
                    text=text,
                    parse_mode="HTML",
                    reply_markup=reply_markup,
                )
                return True
            except Exception as retry_exc:  # noqa: BLE001
                logger.warning(
                    "Retry failed for %s to %s: %s", label, chat_id, retry_exc
                )
                return False
        except TelegramForbiddenError:
            logger.info(
                "Cannot deliver %s to chat %s: bot blocked or chat not found",
                label,
                chat_id,
            )
            return False
        except TelegramAPIError as exc:
            logger.warning(
                "Telegram API error delivering %s to %s: %s", label, chat_id, exc
            )
            return False
        except Exception:  # noqa: BLE001 - delivery must never abort polling
            logger.exception("Unexpected error delivering %s to %s", label, chat_id)
            return False

    async def _handle_record(
        self,
        record: dict[str, Any],
        current: BotSettings,
        panel_id: int | None = None,
    ) -> bool:
        """Process one API record. Returns True when a brand-new log was stored."""
        status = str(record.get("status") or "").strip().lower()
        if status not in (OTPStatus.PENDING, OTPStatus.CLEARED):
            # inactive, cli_blocked, cli_limit, range_limit, number_daily,
            # number_weekly (and any unknown future non-earning status).
            logger.debug("Ignoring non-earning OTP status %r", status)
            return False

        msisdn = normalize_msisdn(record.get("number"))
        if not msisdn:
            logger.warning("Ignoring Lamix message without a number")
            return False
        try:
            api_time = parse_api_time(str(record.get("time") or ""))
        except ValueError:
            logger.warning("Ignoring Lamix message with invalid time %r", record.get("time"))
            return False

        cli = str(record.get("cli") or "").strip()[:128]
        content = str(record.get("content") or "")
        range_name = str(record.get("range") or "").strip()[:128]
        otp_code = extract_otp(content)
        effective_range_name = (range_name or "").strip()

        async with self._session_factory() as session:
            if not effective_range_name:
                holder_range = await otp_repo.resolve_holder_range_name(
                    session, msisdn, panel_id
                )
                if holder_range:
                    effective_range_name = holder_range
            effective_range_name = effective_range_name or "Unknown Range"
            range_name = effective_range_name
            rate_bdt = current.range_otp_rate(range_name)
            result = await otp_repo.process_otp(
                session,
                msisdn=msisdn,
                cli=cli,
                content=content,
                otp_code=otp_code,
                range_name=range_name,
                api_time=api_time,
                api_status=status,
                # Live per-range rate (global fallback only when no override).
                reward_bdt=rate_bdt,
                credit_on_pending=current.credit_on_pending,
                panel_id=panel_id,
            )

        if result.is_new and result.user_id is not None:
            await self._maybe_verify_referral(result.user_id)

        if result.is_new:
            range_label = current.range_label(range_name)
            worker_stats = None
            if result.user_id is not None:
                try:
                    async with self._session_factory() as stats_session:
                        worker_stats = await otp_repo.get_worker_stats(
                            stats_session,
                            result.user_id,
                            rate_bdt=rate_bdt,
                        )
                except Exception:  # noqa: BLE001 - stats are best effort
                    logger.debug(
                        "Could not load worker stats for %s",
                        result.user_id,
                        exc_info=True,
                    )
            card_common = dict(
                msisdn=msisdn,
                cli=cli,
                range_label=range_label,
                otp_code=otp_code,
                content=content,
            )
            group_common = {**card_common, "rate_bdt": rate_bdt}
            if worker_stats is not None:
                group_common.update(
                    worker_name=worker_stats.user_name,
                    today_income_bdt=worker_stats.today_income_bdt,
                    total_balance_bdt=worker_stats.total_balance_bdt,
                )

            # 1) Forward to the Telegram group/channel.
            group_ok = False
            if current.otp_group_id is not None:
                group_card = build_group_forward_card(**group_common)
                group_ok = await self._send_safe(
                    current.otp_group_id,
                    group_card.text,
                    label="group OTP card",
                    reply_markup=group_card.reply_markup,
                )
            else:
                logger.debug("otp_group_id is not configured; skipping group forward")

            # 2) Forward to the user's inbox if the number is locked by a user.
            user_ok = False
            if result.user_id is not None:
                user_card = build_user_inbox_card(
                    **card_common, reward_bdt=result.reward_bdt
                )
                user_ok = await self._send_safe(
                    result.user_id,
                    user_card.text,
                    label="user OTP card",
                    reply_markup=user_card.reply_markup,
                )

            # 3) Persist delivery flags (credit itself was already committed).
            try:
                async with self._session_factory() as session:
                    await otp_repo.update_forward_flags(
                        session,
                        result.log_id,
                        forwarded_to_group=group_ok,
                        forwarded_to_user=user_ok,
                    )
            except Exception:  # noqa: BLE001
                logger.exception(
                    "Failed to persist forward flags for OTP log %s", result.log_id
                )
            return True

        # Existing record: only a pending -> cleared transition can produce a
        # fresh credit (when credit_on_pending is disabled).
        if result.credited_now and result.user_id is not None:
            notification = build_credit_notification(
                msisdn=msisdn,
                cli=cli,
                otp_code=otp_code,
                content=content,
                reward_bdt=result.reward_bdt,
            )
            await self._send_safe(
                result.user_id, notification, label="cleared OTP credit alert"
            )
        return False

    async def poll_once(self, *, now: datetime | None = None) -> int:
        """Fetch one sliding window and process records oldest-first.

        Returns the number of newly inserted OTP logs.
        """
        window_end = now or now_utc()
        if window_end.tzinfo is None:
            window_end = window_end.replace(tzinfo=timezone.utc)
        window_end = window_end.astimezone(timezone.utc)
        if self._last_window_end is None:
            # Resume from the persisted cursor after a restart/redeploy so
            # OTPs are not silently skipped; dedup makes overlap safe.
            saved = await self._load_saved_cursor()
            if saved is not None and saved < window_end:
                self._last_window_end = saved
        if self._last_window_end is None:
            window_start = window_end - timedelta(seconds=self._initial_lookback)
        else:
            window_start = self._last_window_end - timedelta(seconds=self._overlap)
        if window_end <= window_start:  # pragma: no cover - defensive
            window_end = window_start + timedelta(seconds=1)

        records = await self._client.get_messages(
            from_time=window_start,
            to_time=window_end,
            limit=_MAX_POLL_RECORDS,
        )
        if not records:
            self._last_window_end = window_end
            await self._save_cursor(window_end)
            return 0

        current = await self._load_settings()

        parsed: list[tuple[datetime, int, dict[str, Any]]] = []
        for index, record in enumerate(records):
            try:
                record_time = parse_api_time(str(record.get("time") or ""))
            except ValueError:
                logger.warning(
                    "Skipping Lamix message with invalid time %r", record.get("time")
                )
                continue
            parsed.append((record_time, index, record))
        parsed.sort(key=lambda item: (item[0], item[1]))

        new_count = 0
        for _, _, record in parsed:
            if await self._handle_record(record, current):
                new_count += 1

        # Only advance the window after the whole batch succeeded; any DB
        # failure retries the same overlapping window and dedup prevents
        # double credits.
        self._last_window_end = window_end
        await self._save_cursor(window_end)
        return new_count

    async def run(self) -> None:
        """Poll forever; transient API/DB errors use bounded backoff."""
        consecutive_failures = 0
        while True:
            cycle_started = time.monotonic()
            try:
                new_count = await self.poll_once()
                consecutive_failures = 0
                if new_count:
                    logger.info("OTP poller stored %d new OTP(s)", new_count)
            except asyncio.CancelledError:
                raise
            except LamixRateLimitError as exc:
                wait_seconds = min(max(float(exc.retry_after or 5.0), 1.0), 3600.0)
                logger.warning(
                    "Lamix rate limit persisted for /messages; waiting %.1fs",
                    wait_seconds,
                )
                await asyncio.sleep(wait_seconds)
                continue
            except LamixAuthError as exc:
                consecutive_failures += 1
                logger.error(
                    "Lamix authentication failed while polling (%s). "
                    "Check LAMIX_API_TOKEN; retrying in 60s.",
                    exc.error_code,
                )
                await asyncio.sleep(60.0)
                continue
            except LamixError as exc:
                consecutive_failures += 1
                logger.warning("OTP poll failed: %s", exc)
            except Exception:  # noqa: BLE001 - keep the background worker alive
                consecutive_failures += 1
                logger.exception("Unexpected error in OTP poller")

            if consecutive_failures:
                backoff = self._interval * (2 ** min(consecutive_failures - 1, 4))
                delay = max(0.0, min(backoff, 60.0) - (time.monotonic() - cycle_started))
            else:
                delay = max(0.0, self._interval - (time.monotonic() - cycle_started))
            await asyncio.sleep(delay)
