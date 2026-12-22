"""PS Call provider (same REST schema as Lamix)."""

from __future__ import annotations

import asyncio
import logging
import time
from app.providers.base import (
    BasePanelProvider,
    ConnectionTestResult,
    PollResult,
    ProviderNumber,
)
from app.providers.lamix import LamixProvider
from app.providers.registry import register_provider
from app.services.lamix_client import (
    LamixClient,
    LamixError,
    LamixExtendedAPIDisabledError,
)
from app.utils import normalize_msisdn

logger = logging.getLogger(__name__)
_sleep = asyncio.sleep

DEFAULT_BASE_URL = "https://pscall.net"
DEFAULT_MIN_INTERVAL = 1.05
MAX_PAGES = 200


def normalize_pscall_base(base_url: str | None) -> str:
    """Return the PS Call root URL without /api/v1 or endpoint suffixes."""
    raw = (base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    marker = "/api/v1"
    if marker in raw:
        raw = raw.split(marker, 1)[0]
    return raw.rstrip("/") or DEFAULT_BASE_URL


@register_provider("pscall")
class PsCallProvider(LamixProvider):
    display_name = "PS Call"
    default_base_url = DEFAULT_BASE_URL

    def __init__(self, **kwargs) -> None:
        BasePanelProvider.__init__(self, **kwargs)
        self.base_url = normalize_pscall_base(self.base_url)
        try:
            interval = float(
                self.extra_config.get(
                    "min_request_interval_sec", DEFAULT_MIN_INTERVAL
                )
            )
        except (TypeError, ValueError):
            interval = DEFAULT_MIN_INTERVAL
        self._min_interval = max(0.0, min(interval, 10.0))
        self._client = LamixClient(
            base_url=self.base_url,
            token=self._api_key,
            transport=self.extra_config.get("transport"),
            sleep=self.extra_config.get("sleep"),
        )

    async def test_connection(self) -> ConnectionTestResult:
        started = time.monotonic()
        try:
            await self._client.get_messages(limit=1)
        except LamixError as exc:
            latency = int((time.monotonic() - started) * 1000)
            code = getattr(exc, "error_code", None) or type(exc).__name__
            return ConnectionTestResult(
                ok=False,
                message=f"PS Call error: {str(code)[:120]}",
                latency_ms=latency,
            )
        except Exception as exc:  # noqa: BLE001 - sanitized
            latency = int((time.monotonic() - started) * 1000)
            return ConnectionTestResult(
                ok=False,
                message=f"Connection failed: {type(exc).__name__}",
                latency_ms=latency,
            )
        latency = int((time.monotonic() - started) * 1000)
        return ConnectionTestResult(
            ok=True, message="PS Call connection OK", latency_ms=latency
        )

    async def fetch_numbers(self) -> list[ProviderNumber]:
        source = str(self.extra_config.get("number_source") or "cdrs")
        after: str | None = None
        seen_cursors: set[str] = set()
        result: list[ProviderNumber] = []
        for page in range(MAX_PAGES):
            try:
                data = await self._client.get_numbers(
                    after=after, limit=500, source=source
                )
            except LamixExtendedAPIDisabledError as exc:
                raise RuntimeError(
                    f"{exc.error_code or 'extended_api_disabled'}: Extended API "
                    "or Generated Numbers module is not enabled on this PS Call "
                    "account/panel."
                ) from exc
            for record in data.records:
                phone = normalize_msisdn(record.get("number"))
                if not phone:
                    continue
                range_name = str(
                    record.get("range")
                    or (
                        f"Range-{record.get('rangeId')}"
                        if record.get("rangeId") is not None
                        else "PS Call"
                    )
                ).strip()
                result.append(
                    ProviderNumber(
                        phone_number=phone,
                        range_name=range_name or "PS Call",
                        metadata={"range_id": record.get("rangeId")},
                    )
                )
            cursor = data.next_cursor
            if not cursor or cursor in seen_cursors or not data.records:
                break
            seen_cursors.add(cursor)
            after = cursor
            if page < MAX_PAGES - 1 and self._min_interval > 0:
                await _sleep(self._min_interval)
        return result

    async def poll_otps(self, cursor: str | None) -> PollResult:
        from dataclasses import replace

        result = await super().poll_otps(cursor)
        normalized = [
            replace(otp, phone_number=normalize_msisdn(otp.phone_number))
            for otp in result.otps
            if normalize_msisdn(otp.phone_number)
        ]
        ordered = sorted(
            normalized,
            key=lambda otp: (otp.received_at, otp.external_id),
        )
        return PollResult(otps=ordered, next_cursor=result.next_cursor)
