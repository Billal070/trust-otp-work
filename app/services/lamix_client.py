"""Async Lamix SMS panel REST API client.

Follows the API reference strictly:

* ``Authorization: Bearer <token>`` header on every request (never the query
  parameter form, which leaks the token into logs).
* Per-endpoint rate limits of 1 request/second and 40 requests/minute.
* HTTP 429 responses wait for ``Retry-After`` / ``retryAfterSeconds`` before
  retrying; failures never turn into tight loops.
* Extended API endpoints surface ``module_disabled`` /
  ``extended_api_disabled`` as :class:`LamixExtendedAPIDisabledError` so the
  caller can cleanly fall back to local data.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from app.utils import iso_utc, normalize_msisdn

logger = logging.getLogger(__name__)

EXTENDED_API_DISABLED_CODES = frozenset({"module_disabled", "extended_api_disabled"})
DEFAULT_TIMEOUT_SECONDS = 30.0


# ─────────────────────────────────────────────────────────────────────────────
# Exceptions
# ─────────────────────────────────────────────────────────────────────────────
class LamixError(Exception):
    """Base error for all Lamix client failures."""


class LamixTransportError(LamixError):
    """Network error / timeout while contacting Lamix."""


class LamixAPIError(LamixError):
    """Non-success HTTP response from Lamix."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
        retry_after: float | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.retry_after = retry_after
        self.payload = payload or {}


class LamixAuthError(LamixAPIError):
    """401 missing_token / invalid_token."""


class LamixExtendedAPIDisabledError(LamixAPIError):
    """403 module_disabled / extended_api_disabled (fallback to local data)."""


class LamixRateLimitError(LamixAPIError):
    """429 rate_limited after bounded in-client retries were exhausted."""


class LamixInvalidResponseError(LamixAPIError):
    """2xx response whose JSON shape did not match the API reference."""


# ─────────────────────────────────────────────────────────────────────────────
# Per-endpoint rate limiter
# ─────────────────────────────────────────────────────────────────────────────
class _EndpointWindow:
    __slots__ = ("timestamps", "cooldown_until")

    def __init__(self) -> None:
        self.timestamps: deque[float] = deque()
        self.cooldown_until: float = 0.0


class EndpointRateLimiter:
    """Sliding-window limiter applied independently to each API endpoint."""

    def __init__(
        self,
        *,
        requests_per_second: float = 1.0,
        requests_per_minute: int = 40,
        clock=time.monotonic,
        sleep=asyncio.sleep,
    ) -> None:
        self._rps = max(0.1, float(requests_per_second))
        self._rpm = max(1, int(requests_per_minute))
        self._clock = clock
        self._sleep = sleep
        self._windows: dict[str, _EndpointWindow] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, endpoint: str) -> asyncio.Lock:
        lock = self._locks.get(endpoint)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[endpoint] = lock
        return lock

    def _window_for(self, endpoint: str) -> _EndpointWindow:
        window = self._windows.get(endpoint)
        if window is None:
            window = _EndpointWindow()
            self._windows[endpoint] = window
        return window

    async def acquire(self, endpoint: str) -> None:
        """Wait until a request to ``endpoint`` is allowed, then reserve a slot."""
        lock = self._lock_for(endpoint)
        async with lock:
            window = self._window_for(endpoint)
            min_gap = 1.0 / self._rps
            while True:
                now = self._clock()
                stamps = window.timestamps
                while stamps and (now - stamps[0]) >= 60.0:
                    stamps.popleft()

                wait = 0.0
                if window.cooldown_until > now:
                    wait = max(wait, window.cooldown_until - now)
                if len(stamps) >= self._rpm:
                    # The oldest request must leave the 60-second window.
                    wait = max(wait, 60.0 - (now - stamps[0]) + 0.01)
                if stamps and (now - stamps[-1]) < min_gap:
                    wait = max(wait, min_gap - (now - stamps[-1]) + 0.001)

                if wait > 0:
                    await self._sleep(wait)
                    continue

                stamps.append(now)
                return

    async def cooldown(self, endpoint: str, seconds: float) -> None:
        """Block an endpoint for ``seconds`` (used after HTTP 429)."""
        lock = self._lock_for(endpoint)
        async with lock:
            window = self._window_for(endpoint)
            until = self._clock() + max(0.0, seconds)
            if until > window.cooldown_until:
                window.cooldown_until = until


# ─────────────────────────────────────────────────────────────────────────────
# Response helpers
# ─────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True, slots=True)
class NumbersPage:
    records: list[dict[str, Any]]
    next_cursor: str | None
    count: int
    limit: int


def _safe_json(response: httpx.Response) -> dict[str, Any] | None:
    try:
        data = response.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def parse_retry_after(
    response: httpx.Response, payload: dict[str, Any] | None = None, default: float = 5.0
) -> float:
    """Read ``Retry-After`` header and/or JSON ``retryAfterSeconds``."""
    candidates: list[float] = []

    header = response.headers.get("Retry-After")
    if header:
        raw = header.strip()
        try:
            seconds = float(raw)
            if seconds >= 0:
                candidates.append(seconds)
        except ValueError:
            try:
                dt = parsedate_to_datetime(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                delta = (dt - datetime.now(timezone.utc)).total_seconds()
                candidates.append(max(0.0, delta))
            except (TypeError, ValueError, OverflowError):
                pass

    if payload:
        raw_json = payload.get("retryAfterSeconds")
        if raw_json is not None:
            try:
                seconds = float(raw_json)
                if seconds >= 0:
                    candidates.append(seconds)
            except (TypeError, ValueError):
                pass

    wait = max(candidates) if candidates else default
    # Never busy-loop on a zero/missing value; keep sleeps bounded for sanity.
    return min(max(wait, 1.0), 3600.0)


def _format_time_param(value: datetime | str) -> str:
    if isinstance(value, datetime):
        return iso_utc(value)
    return value


def _clean_params(params: dict[str, Any] | None) -> dict[str, Any]:
    if not params:
        return {}
    return {key: value for key, value in params.items() if value is not None}


# ─────────────────────────────────────────────────────────────────────────────
# Client
# ─────────────────────────────────────────────────────────────────────────────
class LamixClient:
    """Typed async client for the Lamix REST API."""

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_429_retries: int = 3,
        rate_limiter: EndpointRateLimiter | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        if not token or not token.strip():
            raise ValueError("Lamix API token must not be empty")
        self._base_url = (base_url or "https://panel.lamix.org").rstrip("/")
        self._token = token.strip()
        self._sleep = sleep or asyncio.sleep
        self._max_429_retries = max(0, int(max_429_retries))
        self._limiter = rate_limiter or EndpointRateLimiter(
            requests_per_second=1.0, requests_per_minute=40
        )
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=min(10.0, timeout)),
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/json",
                "User-Agent": "TrustOtpBot/1.0 (+https://panel.lamix.org)",
            },
            transport=transport,
            follow_redirects=False,
        )

    async def __aenter__(self) -> "LamixClient":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    @property
    def base_url(self) -> str:
        return self._base_url

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        endpoint = path
        retries_used = 0

        while True:
            await self._limiter.acquire(endpoint)
            try:
                response = await self._http.request(
                    method,
                    url,
                    params=_clean_params(params),
                    json=json_body,
                )
            except httpx.TimeoutException as exc:
                raise LamixTransportError(
                    f"Lamix request timed out: {method} {path}"
                ) from exc
            except httpx.HTTPError as exc:
                raise LamixTransportError(
                    f"Lamix request failed: {method} {path}: {exc}"
                ) from exc

            payload = _safe_json(response)
            status = response.status_code

            if status == 429:
                wait_seconds = parse_retry_after(response, payload)
                error_code = (
                    payload.get("error") if isinstance(payload, dict) else None
                ) or "rate_limited"
                retries_used += 1
                if retries_used > self._max_429_retries:
                    raise LamixRateLimitError(
                        f"Lamix rate limit on {path}; retry after {wait_seconds:.1f}s",
                        status_code=429,
                        error_code=str(error_code),
                        retry_after=wait_seconds,
                        payload=payload,
                    )
                logger.warning(
                    "Lamix 429 on %s; sleeping %.1fs before retry %d/%d",
                    path,
                    wait_seconds,
                    retries_used,
                    self._max_429_retries,
                )
                await self._limiter.cooldown(endpoint, wait_seconds)
                await self._sleep(wait_seconds)
                continue

            if status >= 400:
                code = (
                    payload.get("error") if isinstance(payload, dict) else None
                ) or "http_error"
                code_str = str(code)
                message = f"Lamix API error on {path}: HTTP {status} {code_str}"
                if status == 401:
                    raise LamixAuthError(
                        message,
                        status_code=status,
                        error_code=code_str,
                        payload=payload,
                    )
                if status == 403 and code_str in EXTENDED_API_DISABLED_CODES:
                    raise LamixExtendedAPIDisabledError(
                        message,
                        status_code=status,
                        error_code=code_str,
                        payload=payload,
                    )
                raise LamixAPIError(
                    message,
                    status_code=status,
                    error_code=code_str,
                    payload=payload,
                )

            if payload is None:
                raise LamixInvalidResponseError(
                    f"Lamix returned non-object JSON on {path}",
                    status_code=status,
                    error_code="invalid_response",
                )
            return payload

    async def get_messages(
        self,
        *,
        from_time: datetime | str | None = None,
        to_time: datetime | str | None = None,
        number: str | None = None,
        cli: str | None = None,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        """GET /api/v1/messages — received messages, newest first."""
        params: dict[str, Any] = {"limit": max(1, min(int(limit), 1000))}
        if from_time is not None:
            params["from"] = _format_time_param(from_time)
        if to_time is not None:
            params["to"] = _format_time_param(to_time)
        if number:
            params["number"] = number
        if cli:
            params["cli"] = cli

        base_params = dict(params)
        results: list[dict[str, Any]] = []
        seen: set[tuple] = set()
        seen_cursors: set[str] = set()
        after: str | None = None
        for _ in range(200):
            page_params = dict(base_params)
            if after:
                page_params["after"] = after
            payload = await self._request(
                "GET", "/api/v1/messages", params=page_params
            )
            records = payload.get("records")
            if not isinstance(records, list):
                raise LamixInvalidResponseError(
                    "Malformed /api/v1/messages response: 'records' is not a list",
                    error_code="invalid_response",
                    payload=payload,
                )
            for record in records:
                if not isinstance(record, dict):
                    continue
                key = (
                    record.get("time"),
                    normalize_msisdn(record.get("number")),
                    record.get("cli"),
                    record.get("content"),
                )
                if key in seen:
                    continue
                seen.add(key)
                results.append(record)
            cursor = payload.get("nextCursor")
            if (
                not isinstance(cursor, str)
                or not cursor
                or cursor in seen_cursors
            ):
                break
            seen_cursors.add(cursor)
            after = cursor
        else:
            logger.warning(
                "Stopped fetching Lamix messages after 200 pages (safety cap)"
            )
        return results

    async def get_ranges(self) -> list[dict[str, Any]]:
        """GET /api/v1/ranges — held ranges (requires Extended API)."""
        payload = await self._request("GET", "/api/v1/ranges")
        ranges = payload.get("ranges")
        if not isinstance(ranges, list):
            raise LamixInvalidResponseError(
                "Malformed /api/v1/ranges response: 'ranges' is not a list",
                error_code="invalid_response",
                payload=payload,
            )
        return [item for item in ranges if isinstance(item, dict)]

    async def get_numbers(
        self,
        *,
        range_id: str | None = None,
        assigned: bool | None = None,
        client_id: str | None = None,
        search: str | None = None,
        after: str | None = None,
        limit: int = 500,
        source: str = "cdrs",
    ) -> NumbersPage:
        """GET /api/v1/numbers — one keyset-paginated page (Extended API)."""
        if source not in ("cdrs", "generated"):
            raise ValueError("source must be 'cdrs' or 'generated'")
        params: dict[str, Any] = {
            "limit": max(1, min(int(limit), 500)),
            "source": source,
        }
        if range_id:
            params["rangeId"] = range_id
        if assigned is not None:
            params["assigned"] = "true" if assigned else "false"
        if client_id:
            params["clientId"] = client_id
        if search:
            params["search"] = search
        if after:
            params["after"] = after

        payload = await self._request("GET", "/api/v1/numbers", params=params)
        raw_records = payload.get("records")
        if not isinstance(raw_records, list):
            raise LamixInvalidResponseError(
                "Malformed /api/v1/numbers response: 'records' is not a list",
                error_code="invalid_response",
                payload=payload,
            )
        records = [item for item in raw_records if isinstance(item, dict)]
        next_cursor = payload.get("nextCursor")
        if not isinstance(next_cursor, str) or not next_cursor:
            next_cursor = None
        try:
            count = int(payload.get("count", len(records)))
        except (TypeError, ValueError):
            count = len(records)
        try:
            echoed_limit = int(payload.get("limit", params["limit"]))
        except (TypeError, ValueError):
            echoed_limit = int(params["limit"])
        return NumbersPage(
            records=records,
            next_cursor=next_cursor,
            count=count,
            limit=echoed_limit,
        )

    async def get_all_numbers(
        self,
        *,
        limit: int = 500,
        max_pages: int = 200,
        source: str = "cdrs",
    ) -> list[dict[str, Any]]:
        """Collect every page of GET /api/v1/numbers using ``nextCursor``."""
        if source not in ("cdrs", "generated"):
            raise ValueError("source must be 'cdrs' or 'generated'")
        results: list[dict[str, Any]] = []
        after: str | None = None
        seen_cursors: set[str] = set()

        for _ in range(max(1, max_pages)):
            page = await self.get_numbers(after=after, limit=limit, source=source)
            results.extend(page.records)
            cursor = page.next_cursor
            if not cursor or cursor in seen_cursors:
                break
            seen_cursors.add(cursor)
            after = cursor
        else:
            logger.warning(
                "Stopped fetching Lamix numbers after %d pages (safety cap)",
                max_pages,
            )

        # Lamix may repeat a record across pages; dedupe so sync never sees
        # the same number twice.
        deduped: list[dict[str, Any]] = []
        seen_numbers: set[str] = set()
        for record in results:
            key = normalize_msisdn(record.get("number"))
            if key:
                if key in seen_numbers:
                    continue
                seen_numbers.add(key)
            deduped.append(record)
        return deduped
