"""Lamix client tests using httpx.MockTransport (no network)."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest

from app.services.lamix_client import (
    EndpointRateLimiter,
    LamixAPIError,
    LamixAuthError,
    LamixClient,
    LamixExtendedAPIDisabledError,
    LamixInvalidResponseError,
    LamixRateLimitError,
    LamixTransportError,
    parse_retry_after,
)
from app.utils import iso_utc


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.sleeps.append(delay)
        self.now += delay


def _make_client(handler, *, max_retries: int = 3, clock: FakeClock | None = None):
    clock = clock or FakeClock()
    limiter = EndpointRateLimiter(clock=clock, sleep=clock.sleep)
    client = LamixClient(
        base_url="https://panel.lamix.org/",
        token="secret-token",
        max_429_retries=max_retries,
        rate_limiter=limiter,
        transport=httpx.MockTransport(handler),
        sleep=clock.sleep,
    )
    return client, clock


@pytest.mark.asyncio
async def test_get_messages_uses_bearer_header_and_query_params() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "records": [
                    {"time": "2026-08-27T09:14:03.117Z", "number": "4477", "cli": "WhatsApp"}
                ],
                "count": 1,
            },
        )

    client, _ = _make_client(handler)
    try:
        records = await client.get_messages(
            from_time="2026-08-27T09:00:00Z",
            to_time="2026-08-27T09:05:00Z",
            limit=5000,
        )
    finally:
        await client.aclose()

    assert len(records) == 1
    req = captured[0]
    assert req.headers["Authorization"] == "Bearer secret-token"
    assert "secret-token" not in str(req.url)
    query = parse_qs(req.url.query.decode())
    assert query["from"] == ["2026-08-27T09:00:00Z"]
    assert query["to"] == ["2026-08-27T09:05:00Z"]
    assert query["limit"] == ["1000"]
    assert "number" not in query
    assert "cli" not in query


@pytest.mark.asyncio
async def test_get_messages_formats_datetime_params_and_filters() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"records": []})

    client, _ = _make_client(handler)
    from datetime import datetime, timezone

    start = datetime(2026, 8, 27, 9, 0, tzinfo=timezone.utc)
    try:
        await client.get_messages(
            from_time=start, number="447700900123", cli="WhatsApp", limit=0
        )
    finally:
        await client.aclose()

    query = parse_qs(captured[0].url.query.decode())
    assert query["from"] == [iso_utc(start)]
    assert query["number"] == ["447700900123"]
    assert query["cli"] == ["WhatsApp"]
    assert query["limit"] == ["1"]


def test_parse_retry_after_sources() -> None:
    req = httpx.Request("GET", "https://example.test")
    assert parse_retry_after(httpx.Response(429, headers={"Retry-After": "12"}, request=req)) == 12.0
    assert parse_retry_after(httpx.Response(429, headers={"Retry-After": "0"}, request=req)) == 1.0
    assert parse_retry_after(httpx.Response(429, request=req), {"retryAfterSeconds": 30}) == 30.0
    assert parse_retry_after(httpx.Response(429, request=req), {}, default=5.0) == 5.0
    assert (
        parse_retry_after(httpx.Response(429, headers={"Retry-After": "999999"}, request=req))
        == 3600.0
    )
    assert (
        parse_retry_after(
            httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}, request=req)
        )
        == 1.0
    )


@pytest.mark.asyncio
async def test_429_retries_with_json_retry_after_then_succeeds() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                429, json={"error": "rate_limited", "retryAfterSeconds": 7}
            )
        return httpx.Response(200, json={"records": [{"ok": True}]})

    client, clock = _make_client(handler)
    try:
        records = await client.get_messages()
    finally:
        await client.aclose()

    assert records == [{"ok": True}]
    assert calls == 2
    # First acquire at t=0; 429 sleep is 7s; limiter cooldown prevents extra sleep.
    assert clock.sleeps == [7.0]


@pytest.mark.asyncio
async def test_429_exhausted_raises_rate_limit_error() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            429,
            headers={"Retry-After": "3"},
            json={"error": "rate_limited", "retryAfterSeconds": 3},
        )

    client, clock = _make_client(handler, max_retries=2)
    try:
        with pytest.raises(LamixRateLimitError) as excinfo:
            await client.get_messages()
    finally:
        await client.aclose()

    assert calls == 3  # initial + 2 retries
    assert excinfo.value.status_code == 429
    assert excinfo.value.error_code == "rate_limited"
    assert excinfo.value.retry_after == 3.0
    assert clock.sleeps == [3.0, 3.0]


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["module_disabled", "extended_api_disabled"])
async def test_403_extended_api_disabled_maps_to_specific_error(code: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": code})

    client, _ = _make_client(handler)
    try:
        with pytest.raises(LamixExtendedAPIDisabledError) as excinfo:
            await client.get_ranges()
        with pytest.raises(LamixExtendedAPIDisabledError):
            await client.get_numbers()
    finally:
        await client.aclose()

    assert excinfo.value.status_code == 403
    assert excinfo.value.error_code == code


@pytest.mark.asyncio
async def test_403_other_error_is_not_treated_as_disabled() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "forbidden"})

    client, _ = _make_client(handler)
    try:
        with pytest.raises(LamixAPIError) as excinfo:
            await client.get_ranges()
    finally:
        await client.aclose()
    assert not isinstance(excinfo.value, LamixExtendedAPIDisabledError)
    assert excinfo.value.error_code == "forbidden"


@pytest.mark.asyncio
async def test_401_maps_to_auth_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "invalid_token"})

    client, _ = _make_client(handler)
    try:
        with pytest.raises(LamixAuthError) as excinfo:
            await client.get_messages()
    finally:
        await client.aclose()
    assert excinfo.value.error_code == "invalid_token"


@pytest.mark.asyncio
async def test_numbers_pagination_uses_next_cursor_as_after() -> None:
    pages = {
        None: {
            "records": [{"number": "447700900001"}, {"number": "447700900002"}],
            "count": 2,
            "limit": 2,
            "nextCursor": "447700900002",
        },
        "447700900002": {
            "records": [{"number": "447700900003"}],
            "count": 1,
            "limit": 2,
            "nextCursor": None,
        },
    }
    seen_after: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        after = query.get("after", [None])[0]
        seen_after.append(after)
        return httpx.Response(200, json=pages[after])

    client, _ = _make_client(handler)
    try:
        numbers = await client.get_all_numbers(limit=500)
    finally:
        await client.aclose()

    assert [n["number"] for n in numbers] == [
        "447700900001",
        "447700900002",
        "447700900003",
    ]
    assert seen_after == [None, "447700900002"]


@pytest.mark.asyncio
async def test_numbers_pagination_deduplicates_records_across_pages() -> None:
    pages = {
        None: {
            "records": [
                {"number": "+447700900001"},
                {"number": "447700900002"},
            ],
            "nextCursor": "page-2",
        },
        "page-2": {
            "records": [
                {"number": "447700900001"},
                {"number": "447700900003"},
            ],
            "nextCursor": None,
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        after = query.get("after", [None])[0]
        return httpx.Response(200, json=pages[after])

    client, _ = _make_client(handler)
    try:
        numbers = await client.get_all_numbers(limit=500)
    finally:
        await client.aclose()

    assert [n["number"] for n in numbers] == [
        "+447700900001",
        "447700900002",
        "447700900003",
    ]


@pytest.mark.asyncio
async def test_messages_pagination_uses_cursor_and_deduplicates() -> None:
    pages = {
        None: {
            "records": [
                {
                    "time": "2026-08-27T09:00:00Z",
                    "number": "+2135550101",
                    "cli": "Facebook",
                    "content": "111111 is your code",
                }
            ],
            "nextCursor": "msg-2",
        },
        "msg-2": {
            "records": [
                {
                    "time": "2026-08-27T09:00:00Z",
                    "number": "2135550101",
                    "cli": "Facebook",
                    "content": "111111 is your code",
                },
                {
                    "time": "2026-08-27T09:05:00Z",
                    "number": "2135550102",
                    "cli": "WhatsApp",
                    "content": "222222 is your code",
                },
            ],
            "nextCursor": None,
        },
    }
    seen_after: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        after = query.get("after", [None])[0]
        seen_after.append(after)
        return httpx.Response(200, json=pages[after])

    client, _ = _make_client(handler)
    try:
        records = await client.get_messages()
    finally:
        await client.aclose()

    assert seen_after == [None, "msg-2"]
    assert len(records) == 2
    assert [record["number"] for record in records] == [
        "+2135550101",
        "2135550102",
    ]


@pytest.mark.asyncio
async def test_numbers_pagination_guards_against_repeating_cursor() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "records": [{"number": f"44770090000{calls}"}],
                "nextCursor": "same-cursor",
            },
        )

    client, _ = _make_client(handler)
    try:
        numbers = await client.get_all_numbers(limit=1)
    finally:
        await client.aclose()

    assert len(numbers) == 2
    assert calls == 2


@pytest.mark.asyncio
async def test_get_numbers_rejects_invalid_source() -> None:
    client, _ = _make_client(lambda request: httpx.Response(200, json={"records": []}))
    try:
        with pytest.raises(ValueError):
            await client.get_numbers(source="bogus")
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path_method", "payload"),
    [
        ("messages", {"records": "nope"}),
        ("ranges", {"ranges": {}}),
        ("numbers", {"records": "nope"}),
    ],
)
async def test_malformed_payloads_raise_invalid_response(path_method: str, payload: dict) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    client, _ = _make_client(handler)
    try:
        with pytest.raises(LamixInvalidResponseError):
            if path_method == "messages":
                await client.get_messages()
            elif path_method == "ranges":
                await client.get_ranges()
            else:
                await client.get_numbers()
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_non_json_success_raises_invalid_response() -> None:
    client, _ = _make_client(lambda request: httpx.Response(200, text="<html>oops</html>"))
    try:
        with pytest.raises(LamixInvalidResponseError):
            await client.get_messages()
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_network_error_maps_to_transport_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    client, _ = _make_client(handler)
    try:
        with pytest.raises(LamixTransportError):
            await client.get_messages()
    finally:
        await client.aclose()


def test_client_requires_token() -> None:
    with pytest.raises(ValueError):
        LamixClient(base_url="https://panel.lamix.org", token="   ")


# ─────────────────────────────────────────────────────────────────────────────
# EndpointRateLimiter
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_rate_limiter_enforces_one_per_second_per_endpoint() -> None:
    clock = FakeClock()
    limiter = EndpointRateLimiter(clock=clock, sleep=clock.sleep)

    await limiter.acquire("/api/v1/messages")
    await limiter.acquire("/api/v1/messages")
    assert len(clock.sleeps) == 1
    assert clock.sleeps[0] == pytest.approx(1.001, abs=0.002)
    assert clock.now == pytest.approx(1.001, abs=0.002)

    # A different endpoint has its own independent window.
    await limiter.acquire("/api/v1/ranges")
    assert len(clock.sleeps) == 1


@pytest.mark.asyncio
async def test_rate_limiter_enforces_per_minute_window() -> None:
    clock = FakeClock()
    limiter = EndpointRateLimiter(
        requests_per_second=100.0, requests_per_minute=3, clock=clock, sleep=clock.sleep
    )
    for _ in range(3):
        await limiter.acquire("/api/v1/numbers")
    # Only sub-second spacing sleeps happen before the minute window fills.
    assert clock.now < 0.1
    assert len(clock.sleeps) == 2
    assert all(delay < 0.02 for delay in clock.sleeps)

    await limiter.acquire("/api/v1/numbers")
    assert clock.now >= 60.0
    assert sum(clock.sleeps) >= 59.9


@pytest.mark.asyncio
async def test_rate_limiter_cooldown_blocks_endpoint() -> None:
    clock = FakeClock()
    limiter = EndpointRateLimiter(clock=clock, sleep=clock.sleep)
    await limiter.acquire("/api/v1/messages")
    await limiter.cooldown("/api/v1/messages", 5.0)
    clock.now += 1.0
    await limiter.acquire("/api/v1/messages")
    # Remaining cooldown is 4s; the 1s gap is already satisfied.
    assert clock.now == pytest.approx(5.0, abs=0.01)
