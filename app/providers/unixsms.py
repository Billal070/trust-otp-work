"""UnixSMS Agent API provider adapter."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import weakref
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


class UnixSmsBusyError(RuntimeError):
    """Transient CDR_BUSY throttle, not a panel outage."""

    transient_busy = True
PAGE_SIZE = 100
MAX_PAGES = 200
MAX_CDR_PAGES = 5
DEFAULT_MIN_REQUEST_INTERVAL_SEC = 2.2
MAX_RATE_LIMIT_RETRIES = 3
_RETRY_BACKOFFS = (2.5, 3.5, 4.5)
_sleep = asyncio.sleep

# Per running event loop so pytest loops never share a bound asyncio.Lock.
_LOCKS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_LAST_REQUEST: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _loop_state() -> tuple[dict[str, asyncio.Lock], dict[str, float]]:
    loop = asyncio.get_running_loop()
    locks = _LOCKS.setdefault(loop, {})
    last = _LAST_REQUEST.setdefault(loop, {})
    return locks, last


def reset_throttle_state() -> None:
    """Test helper: clear pacing state for the current event loop."""
    loop = asyncio.get_running_loop()
    _LOCKS.pop(loop, None)
    _LAST_REQUEST.pop(loop, None)


def normalize_api_base(base_url: str) -> str:
    """Return ``https://host/v1`` exactly once (no /v1/v1, no //)."""
    root = (base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3].rstrip("/")
    return f"{root}/v1"


def _mask_phone(value: object) -> str:
    digits = normalize_msisdn(str(value or ""))
    if len(digits) > 7:
        return f"{digits[:4]}****{digits[-3:]}"
    return "****" if digits else ""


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
        self._agent_hash = hashlib.sha256(
            self._api_key.encode("utf-8")
        ).hexdigest()
        try:
            interval = float(
                self.extra_config.get(
                    "min_request_interval_sec",
                    DEFAULT_MIN_REQUEST_INTERVAL_SEC,
                )
            )
        except (TypeError, ValueError):
            interval = DEFAULT_MIN_REQUEST_INTERVAL_SEC
        self._min_interval = max(0.0, min(interval, 60.0))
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

    @staticmethod
    def _is_rate_limited(status: int, payload: dict[str, Any]) -> bool:
        if status == 429:
            return True
        error = payload.get("error")
        code = (
            str(error.get("code") or "").upper()
            if isinstance(error, dict)
            else ""
        )
        return code == "RATE_LIMIT_EXCEEDED"

    async def _request_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        request_timeout: float = 20.0,
    ) -> tuple[int, dict[str, Any]]:
        locks, last_request = _loop_state()
        lock = locks.setdefault(self._agent_hash, asyncio.Lock())
        async with lock:
            for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
                elapsed = time.monotonic() - last_request.get(
                    self._agent_hash, 0.0
                )
                if elapsed < self._min_interval:
                    await _sleep(self._min_interval - elapsed)
                try:
                    response = await self._client.get(
                        f"{self._api_base}{path}",
                        params=params,
                        timeout=request_timeout,
                    )
                finally:
                    # Measure the server cooldown from completion.
                    last_request[self._agent_hash] = time.monotonic()
                try:
                    payload = response.json()
                except ValueError:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                if not self._is_rate_limited(
                    response.status_code, payload
                ):
                    return response.status_code, payload
                if attempt >= MAX_RATE_LIMIT_RETRIES:
                    return response.status_code, payload
                retry_after = None
                header = response.headers.get("Retry-After")
                if header:
                    try:
                        retry_after = min(max(float(header), 0.0), 10.0)
                    except ValueError:
                        retry_after = None
                wait = (
                    retry_after
                    if retry_after is not None
                    else _RETRY_BACKOFFS[
                        min(attempt, len(_RETRY_BACKOFFS) - 1)
                    ]
                )
                logger.warning(
                    "UnixSMS rate limit on %s; retrying in %.1fs (%d/%d)",
                    path,
                    wait,
                    attempt + 1,
                    MAX_RATE_LIMIT_RETRIES,
                )
                await _sleep(wait)
        return 429, {}

    async def _get(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        request_timeout: float = 20.0,
    ) -> tuple[int, dict[str, Any]]:
        return await self._request_json(
            path, params=params, request_timeout=request_timeout
        )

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
        total_pages: int | None = None
        effective_page_size = PAGE_SIZE
        raw_count = 0
        dropped_count = 0
        first_drop_reason: str | None = None
        first_sample_keys: list[str] | None = None
        first_item: dict[str, Any] | None = None
        while page <= MAX_PAGES:
            status, payload = await self._request_json(
                "/numbers", params={**base_params, "page": page}
            )
            if status != 200 or payload.get("success") is not True:
                raise RuntimeError(self._error_message(status, payload))

            data = payload.get("data")
            if isinstance(data, list):
                items = data
                pagination: dict[str, Any] = {}
                data_keys = ["<list>"]
            else:
                data = data if isinstance(data, dict) else {}
                items = data.get("items") or []
                pagination = data.get("pagination") or {}
                data_keys = sorted(data.keys())

            page_statuses = {
                str(item.get("status"))
                for item in items
                if isinstance(item, dict) and item.get("status") is not None
            }
            if page == 1 or not numbers:
                logger.info(
                    "UnixSMS numbers panel_id=%s allocation=%s status=%s "
                    "total_items=%s page=%s items=%s data_keys=%s statuses=%s",
                    self.panel_id,
                    allocation,
                    status,
                    pagination.get("total_items"),
                    page,
                    len(items),
                    data_keys,
                    sorted(page_statuses),
                )

            for item in items:
                raw_count += 1
                if not isinstance(item, dict):
                    dropped_count += 1
                    first_drop_reason = first_drop_reason or "not_a_dict"
                    continue
                if first_sample_keys is None:
                    first_sample_keys = sorted(item.keys())
                    first_item = item
                raw_number = next(
                    (
                        item.get(key)
                        for key in (
                            "number",
                            "phone_number",
                            "phone",
                            "msisdn",
                            "did",
                        )
                        if item.get(key) not in (None, "")
                    ),
                    None,
                )
                if raw_number is None:
                    dropped_count += 1
                    first_drop_reason = first_drop_reason or "missing_phone_key"
                    continue
                phone = normalize_msisdn(str(raw_number).strip())
                if not phone:
                    dropped_count += 1
                    first_drop_reason = first_drop_reason or "invalid_phone"
                    continue
                range_name = str(
                    item.get("range_name")
                    or item.get("range")
                    or item.get("country_name")
                    or item.get("country")
                    or (
                        f"Range-{item.get('range_id')}"
                        if item.get("range_id") is not None
                        else "UnixSMS"
                    )
                ).strip()
                numbers.append(
                    ProviderNumber(
                        phone_number=phone,
                        range_name=range_name or "UnixSMS",
                        metadata={
                            "range_id": item.get("range_id"),
                            "status": item.get("status"),
                            "assignment_id": item.get("assignment_id"),
                        },
                    )
                )

            if not items:
                break
            try:
                reported_pages = int(pagination.get("total_pages"))
            except (TypeError, ValueError):
                reported_pages = 0
            total_pages = reported_pages if reported_pages >= 1 else None
            try:
                reported_size = int(pagination.get("page_size"))
            except (TypeError, ValueError):
                reported_size = 0
            if reported_size > 0:
                effective_page_size = reported_size

            if total_pages is not None and page >= total_pages:
                break
            if total_pages is None and len(items) < effective_page_size:
                break
            page += 1
        logger.info(
            "UnixSMS fetch summary panel_id=%s raw_items=%s parsed=%s dropped=%s",
            self.panel_id,
            raw_count,
            len(numbers),
            dropped_count,
        )
        if raw_count > 0 and not numbers:
            sample_phone = (
                _mask_phone(
                    next(
                        (
                            first_item.get(key)
                            for key in (
                                "number",
                                "phone_number",
                                "phone",
                                "msisdn",
                                "did",
                            )
                            if first_item.get(key) not in (None, "")
                        ),
                        "",
                    )
                )
                if first_item
                else ""
            )
            logger.warning(
                "UnixSMS parsed zero numbers panel_id=%s "
                "sample_item_keys=%s sample_drop_reason=%s sample_phone=%s",
                self.panel_id,
                first_sample_keys,
                first_drop_reason,
                sample_phone,
            )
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
                message = self._error_message(status, payload)
                upper = message.upper()
                if (
                    status == 429
                    or "CDR_BUSY" in upper
                    or "CDR REQUESTS ARE BUSY" in upper
                ):
                    raise UnixSmsBusyError(message)
                raise RuntimeError(message)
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
                range_name=str(
                    item.get("range_name") or item.get("range") or "UnixSMS"
                ),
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
