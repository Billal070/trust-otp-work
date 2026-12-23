"""Lamix adapter wrapping the existing LamixClient."""

from __future__ import annotations

import time
from datetime import timedelta

from app.providers.base import (
    BasePanelProvider,
    ConnectionTestResult,
    PollResult,
    ProviderNumber,
    ProviderOTP,
)
from app.providers.registry import register_provider
from app.services.lamix_client import LamixClient
from app.services.otp_formatting import extract_otp
from app.utils import iso_utc, now_utc, parse_api_time


@register_provider("lamix")
class LamixProvider(BasePanelProvider):
    display_name = "Lamix"

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._client = LamixClient(
            base_url=self.base_url, token=self._api_key
        )

    async def test_connection(self) -> ConnectionTestResult:
        started = time.monotonic()
        try:
            await self._client.get_ranges()
        except Exception as exc:  # noqa: BLE001 - report, never leak key
            return ConnectionTestResult(ok=False, message=str(exc))
        latency = int((time.monotonic() - started) * 1000)
        return ConnectionTestResult(
            ok=True, message="Lamix connection OK", latency_ms=latency
        )

    async def fetch_numbers(self) -> list[ProviderNumber]:
        ranges = await self._client.get_ranges()
        range_names = {
            str(item.get("id") or ""): str(item.get("name") or "Unknown Range")
            for item in ranges
        }
        source = str(self.extra_config.get("number_source") or "cdrs")
        numbers = await self._client.get_all_numbers(source=source)
        result: list[ProviderNumber] = []
        for item in numbers:
            phone = str(item.get("number") or "").strip()
            if not phone:
                continue
            range_id = str(item.get("rangeId") or "")
            result.append(
                ProviderNumber(
                    phone_number=phone,
                    range_name=range_names.get(
                        range_id,
                        str(item.get("range") or "Unknown Range"),
                    ),
                    metadata={"range_id": range_id or None},
                )
            )
        return result

    async def poll_otps(self, cursor: str | None) -> PollResult:
        to_time = now_utc()
        if cursor:
            try:
                from_time = parse_api_time(cursor)
            except ValueError:
                from_time = to_time - timedelta(seconds=60)
        else:
            from_time = to_time - timedelta(seconds=60)
        messages = await self._client.get_messages(
            from_time=from_time, to_time=to_time
        )
        otps: list[ProviderOTP] = []
        for record in messages:
            raw_time = str(record.get("time") or "")
            phone = str(record.get("number") or "").strip()
            if not phone:
                continue
            try:
                received_at = parse_api_time(raw_time)
            except ValueError:
                continue
            content = str(record.get("content") or "")
            cli = str(record.get("cli") or "")
            otps.append(
                ProviderOTP(
                    phone_number=phone,
                    sms_text=content,
                    otp_code=extract_otp(content),
                    sender=cli,
                    received_at=received_at,
                    external_id=f"{raw_time}:{phone}:{cli}:{content}",
                    range_name=str(record.get("range") or ""),
                )
            )
        return PollResult(otps=otps, next_cursor=iso_utc(to_time))

    async def close(self) -> None:
        await self._client.aclose()
