"""UnixSMS Agent API provider adapter."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.providers.base import (
    BasePanelProvider,
    ConnectionTestResult,
    PollResult,
    ProviderNumber,
    ProviderOTP,
)
from app.providers.registry import register_provider
from app.services.otp_formatting import extract_otp
from app.utils import iso_utc, normalize_msisdn, now_utc

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://agent-api.unixsms.com/v1"
PAGE_SIZE = 100
MAX_PAGES = 200
MAX_CDR_PAGES = 10


def normalize_api_base(base_url: str) -> str:
    """Return ``https://host/v1`` exactly once (no /v1/v1, no //)."""
    root = (base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3].rstrip("/")
    return f"{root}/v1"


def _parse_iso(value: str) -> datetime:
    raw = (value or "").strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@register_provider("unixsms")
class UnixSmsProvider(BasePanelProvider):
    display_name = "UnixSMS"
    default_base_url = DEFAULT_BASE_URL

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._api_base = normalize_api_base(self.base_url)
        transport = self.extra_config.get("transport")
        self._client = httpx.AsyncClient(
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Accept": "application/json",
            },
            transport=transport,
            timeout=httpx.Timeout(15.0, connect=10.0),
        )

    @property
    def api_base(self) -> str:
        return self._api_base

    async def _get(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        request_timeout: float = 10.0,
    ) -> tuple[int, dict[str, Any]]:
        response = await self._client.get(
            f"{self._api_base}{path}", params=params, timeout=request_timeout
        )
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        return response.status_code, payload if isinstance(payload, dict) else {}

    @staticmethod
    def _error_message(status: int, payload: dict[str, Any]) -> str:
        error = payload.get("error")
        if isinstance(error, dict):
            code = str(error.get("code") or "")
            message = str(error.get("message") or "")
            text = " ".join(part for part in (code, message) if part)
            if text:
                return text[:300]
        return f"HTTP {status}"

    async def test_connection(self) -> ConnectionTestResult:
        started = time.monotonic()
        try:
            status, payload = await self._get(
                "/ranges",
                params={"page": 1, "page_size": 1},
                request_timeout=10.0,
            )
        except Exception as exc:  # noqa: BLE001 - sanitized, no key
            latency = int((time.monotonic() - started) * 1000)
            return ConnectionTestResult(
                ok=False,
                message=f"Connection failed: {type(exc).__name__}",
                latency_ms=latency,
            )
        latency = int((time.monotonic() - started) * 1000)
        ok = status == 200 and payload.get("success") is True
        message = (
            "UnixSMS connection OK"
            if ok
            else self._error_message(status, payload)
        )
        return ConnectionTestResult(ok=ok, message=message, latency_ms=latency)

    async def fetch_numbers(self) -> list[ProviderNumber]:
        allocation = self.extra_config.get("allocation_filter", "available")
        base_params: dict[str, Any] = {"page_size": PAGE_SIZE}
        if allocation not in (None, "all"):
            base_params["allocation"] = allocation

        numbers: list[ProviderNumber] = []
        page = 1
        total_pages = 1
        while page <= min(total_pages, MAX_PAGES):
            status, payload = await self._get(
                "/numbers", params={**base_params, "page": page}
            )
            if status != 200 or payload.get("success") is not True:
                raise RuntimeError(self._error_message(status, payload))
            data = payload.get("data") or {}
            items = data.get("items") or []
            for item in items:
                phone = normalize_msisdn(item.get("number"))
                if not phone:
                    continue
                range_name = str(
                    item.get("range_name")
                    or f"Range-{item.get('range_id') or 'Unknown'}"
                )
                numbers.append(
                    ProviderNumber(
                        phone_number=phone,
                        range_name=range_name,
                        metadata={
                            "range_id": item.get("range_id"),
                            "status": item.get("status"),
                        },
                    )
                )
            pagination = data.get("pagination") or {}
            total_pages = int(pagination.get("total_pages") or 1)
            if not items:
                break
            page += 1
        return numbers

    async def poll_otps(self, cursor: str | None) -> PollResult:
        now = now_utc()
        last_ts: datetime | None = None
        last_id: int | None = None
        if cursor:
            raw_ts, _, raw_id = cursor.partition("|")
            try:
                last_ts = _parse_iso(raw_ts)
                last_id = int(raw_id) if raw_id else None
            except (ValueError, TypeError):
                last_ts = None
                last_id = None

        date_from = (
            (last_ts - timedelta(seconds=5))
            if last_ts is not None
            else (now - timedelta(minutes=5))
        )
        collected: list[dict[str, Any]] = []
        page = 1
        next_cursor_param: str | None = None
        while page <= MAX_CDR_PAGES:
            params: dict[str, Any] = {
                "date_from": iso_utc(date_from),
                "page": page,
                "page_size": PAGE_SIZE,
            }
            if next_cursor_param:
                params["cursor"] = next_cursor_param
            status, payload = await self._get("/cdr", params=params)
            if status != 200 or payload.get("success") is not True:
                raise RuntimeError(self._error_message(status, payload))
            data = payload.get("data") or {}
            items = data.get("items") or []
            collected.extend(item for item in items if isinstance(item, dict))
            pagination = data.get("pagination") or {}
            next_cursor_param = pagination.get("next_cursor")
            total_pages = int(pagination.get("total_pages") or 1)
            if not items:
                break
            if next_cursor_param:
                page += 1
                continue
            if page >= total_pages:
                break
            page += 1

        observed: list[tuple[datetime, int, dict[str, Any]]] = []
        for item in collected:
            try:
                received = _parse_iso(str(item.get("message_at") or ""))
                item_id = int(item.get("id"))
            except (TypeError, ValueError):
                continue
            if last_id is not None and item_id <= last_id:
                continue
            observed.append((received, item_id, item))
        observed.sort(key=lambda row: (row[0], row[1]))

        otps = [
            ProviderOTP(
                phone_number=normalize_msisdn(item.get("number")),
                sms_text=str(item.get("message_text") or ""),
                otp_code=extract_otp(str(item.get("message_text") or "")),
                sender=str(item.get("cli") or ""),
                received_at=received,
                external_id=str(item_id),
            )
            for received, item_id, item in observed
        ]

        if observed:
            newest = observed[-1]
            next_cursor = f"{iso_utc(newest[0])}|{newest[1]}"
        elif cursor:
            next_cursor = cursor
        else:
            next_cursor = f"{iso_utc(now)}|0"
        return PollResult(otps=otps, next_cursor=next_cursor)

    async def close(self) -> None:
        await self._client.aclose()
