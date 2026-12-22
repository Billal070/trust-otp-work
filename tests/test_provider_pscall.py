"""PS Call provider adapter with mocked HTTP transport."""

from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from app.admin_bot.keyboards.inline import bangladesh_panels_keyboard
from app.providers.pscall import PsCallProvider, normalize_pscall_base
from app.providers.registry import (
    get_provider_for_panel,
    list_registered_providers,
    list_supported_provider_types,
)
from app.security.crypto import encrypt_secret

API_KEY = "pscall-secret-key"


def _provider(handler, *, base_url="https://pscall.net", config=None):
    return PsCallProvider(
        panel_id=1,
        name="PS Call",
        base_url=base_url,
        api_key=API_KEY,
        extra_config={"transport": httpx.MockTransport(handler), **(config or {})},
    )


@pytest.mark.asyncio
async def test_registration_discovery_and_credentials() -> None:
    assert "pscall" in list_supported_provider_types()
    entries = list_registered_providers()
    types = [entry[0] for entry in entries]
    assert types.index("lamix") < types.index("unixsms") < types.index("pscall")
    pscall = next(entry for entry in entries if entry[0] == "pscall")
    assert pscall[1] == "PS Call"
    assert pscall[2] == "https://pscall.net"

    panel = SimpleNamespace(
        id=3,
        name="PS",
        provider_type="pscall",
        base_url="https://pscall.net/api/v1",
        api_key_encrypted=encrypt_secret(API_KEY),
        extra_config=None,
    )
    provider = get_provider_for_panel(panel)
    assert isinstance(provider, PsCallProvider)
    assert provider._api_key == API_KEY
    await provider.close()


@pytest.mark.parametrize(
    "url",
    [
        "https://pscall.net",
        "https://pscall.net/",
        "https://pscall.net/api/v1",
        "https://pscall.net/api/v1/messages",
    ],
)
def test_url_normalization(url: str) -> None:
    assert normalize_pscall_base(url) == "https://pscall.net"


@pytest.mark.asyncio
async def test_connection_test_success_and_sanitized_error() -> None:
    def ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/messages"
        assert request.headers["Authorization"] == f"Bearer {API_KEY}"
        return httpx.Response(200, json={"records": []})

    provider = _provider(ok_handler)
    result = await provider.test_connection()
    assert result.ok is True
    assert result.latency_ms is not None
    await provider.close()

    def bad_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "invalid_token"})

    provider = _provider(bad_handler)
    result = await provider.test_connection()
    assert result.ok is False
    assert "invalid_token" in result.message
    assert API_KEY not in result.message
    await provider.close()


@pytest.mark.asyncio
async def test_fetch_numbers_keyset_pagination_and_extended_api_error() -> None:
    seen_after: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        after = query.get("after", [None])[0]
        seen_after.append(after)
        if after is None:
            return httpx.Response(
                200,
                json={
                    "records": [
                        {"number": "201234567890", "range": "Egypt"},
                        {"number": "+201234567891", "rangeId": 15},
                    ],
                    "nextCursor": "cursor-2",
                },
            )
        return httpx.Response(
            200,
            json={
                "records": [{"number": "201234567892", "range": ""}],
                "nextCursor": None,
            },
        )

    provider = _provider(handler, config={"min_request_interval_sec": 0})
    numbers = await provider.fetch_numbers()
    assert [item.phone_number for item in numbers] == [
        "201234567890",
        "201234567891",
        "201234567892",
    ]
    assert numbers[1].range_name == "Range-15"
    assert numbers[2].range_name == "PS Call"
    assert seen_after == [None, "cursor-2"]
    await provider.close()

    def disabled(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "extended_api_disabled"})

    provider = _provider(disabled)
    with pytest.raises(RuntimeError) as excinfo:
        await provider.fetch_numbers()
    assert "extended_api_disabled" in str(excinfo.value)
    assert "not enabled" in str(excinfo.value)
    await provider.close()


@pytest.mark.asyncio
async def test_rate_limit_429_retries_with_backoff() -> None:
    sleeps: list[float] = []
    calls = {"count": 0}

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "1"},
                json={"error": "rate_limited", "retryAfterSeconds": 1},
            )
        return httpx.Response(
            200, json={"records": [], "nextCursor": None}
        )

    provider = _provider(handler, config={"sleep": fake_sleep})
    numbers = await provider.fetch_numbers()
    assert numbers == []
    assert calls["count"] == 2
    assert sleeps
    await provider.close()


@pytest.mark.asyncio
async def test_poll_otps_maps_sorts_and_advances_cursor() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        assert "from" in query
        return httpx.Response(
            200,
            json={
                "records": [
                    {
                        "time": "2026-07-30T01:31:00+00:00",
                        "cli": "WhatsApp",
                        "number": "+201234567891",
                        "content": "Your code is 654321",
                        "range": "Egypt",
                    },
                    {
                        "time": "2026-07-30T01:30:00+00:00",
                        "cli": "Facebook",
                        "number": "201234567890",
                        "content": "Your code is 123456",
                        "range": "Egypt",
                    },
                ]
            },
        )

    provider = _provider(handler)
    result = await provider.poll_otps(None)
    assert [otp.received_at.isoformat() for otp in result.otps] == [
        "2026-07-30T01:30:00+00:00",
        "2026-07-30T01:31:00+00:00",
    ]
    assert [otp.otp_code for otp in result.otps] == ["123456", "654321"]
    assert [otp.phone_number for otp in result.otps] == [
        "201234567890",
        "201234567891",
    ]
    assert result.next_cursor
    await provider.close()


def test_bangladesh_panels_auto_includes_ps_call() -> None:
    entries = [
        ("lamix", "Lamix", "", None),
        ("unixsms", "UnixSMS", "https://agent-api.unixsms.com/v1", None),
        ("pscall", "PS Call", "https://pscall.net", None),
    ]
    labels = [
        button.text
        for row in bangladesh_panels_keyboard(entries).inline_keyboard
        for button in row
    ]
    assert "Lamix Control" in labels
    assert "UnixSMS Control" in labels
    assert "PS Call Control" in labels
