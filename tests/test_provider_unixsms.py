"""UnixSMS provider adapter with mocked HTTP transport."""

from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from app.providers.registry import get_provider_for_panel, list_supported_provider_types
from app.providers.unixsms import UnixSmsProvider, normalize_api_base
from app.security.crypto import encrypt_secret

API_KEY = "unix-secret-key"


def _provider(handler, *, base_url="https://agent-api.unixsms.com/v1", config=None):
    transport = httpx.MockTransport(handler)
    return UnixSmsProvider(
        panel_id=1,
        name="Unix",
        base_url=base_url,
        api_key=API_KEY,
        extra_config={"transport": transport, **(config or {})},
    )


@pytest.mark.asyncio
async def test_registration_and_normalized_base_url() -> None:
    assert "unixsms" in list_supported_provider_types()
    for base in (
        "https://agent-api.unixsms.com",
        "https://agent-api.unixsms.com/v1",
        "https://agent-api.unixsms.com/v1/",
    ):
        assert normalize_api_base(base) == "https://agent-api.unixsms.com/v1"

    panel = SimpleNamespace(
        id=3,
        name="Unix",
        provider_type="unixsms",
        base_url="https://agent-api.unixsms.com",
        api_key_encrypted=encrypt_secret(API_KEY),
        extra_config=None,
    )
    provider = get_provider_for_panel(panel)
    assert isinstance(provider, UnixSmsProvider)
    assert provider._api_key == API_KEY
    await provider.close()


@pytest.mark.asyncio
async def test_connection_test_success_and_sanitized_error() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"success": True, "data": []})

    provider = _provider(handler)
    result = await provider.test_connection()
    assert result.ok is True
    assert result.latency_ms is not None
    assert str(seen[0].url).startswith(
        "https://agent-api.unixsms.com/v1/ranges?"
    )
    assert seen[0].headers["Authorization"] == f"Bearer {API_KEY}"
    await provider.close()

    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={
                "success": False,
                "error": {"code": "UNAUTHORIZED", "message": "Invalid key"},
                "request_id": "req-1",
            },
        )

    provider = _provider(unauthorized)
    result = await provider.test_connection()
    assert result.ok is False
    assert "UNAUTHORIZED" in result.message
    assert "Invalid key" in result.message
    assert API_KEY not in result.message
    await provider.close()


@pytest.mark.asyncio
async def test_fetch_numbers_paginates_and_respects_allocation_filter() -> None:
    requested: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        requested.append(query)
        page = int(query["page"][0])
        items = (
            [
                {
                    "id": 1,
                    "number": "201234567890",
                    "range_id": 14,
                    "range_name": "Egypt-Orange",
                    "status": "available",
                }
            ]
            if page == 1
            else [
                {
                    "id": 2,
                    "number": "201234567891",
                    "range_id": 15,
                    "range_name": "",
                    "status": "available",
                }
            ]
        )
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "items": items,
                    "pagination": {
                        "page": page,
                        "page_size": 100,
                        "total_items": 2,
                        "total_pages": 2,
                    },
                },
            },
        )

    provider = _provider(handler)
    numbers = await provider.fetch_numbers()
    assert [item.phone_number for item in numbers] == [
        "201234567890",
        "201234567891",
    ]
    assert numbers[0].range_name == "Egypt-Orange"
    assert numbers[1].range_name == "Range-15"
    assert all(query["allocation"] == ["available"] for query in requested)
    assert [query["page"][0] for query in requested] == ["1", "2"]
    await provider.close()

    requested.clear()
    provider = _provider(handler, config={"allocation_filter": "all"})
    await provider.fetch_numbers()
    assert all("allocation" not in query for query in requested)
    await provider.close()


@pytest.mark.asyncio
async def test_poll_otps_incremental_cursor_dedup_and_close() -> None:
    calls: list[dict] = []
    second_poll = {"value": False}

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        calls.append(query)
        if not second_poll["value"]:
            items = [
                {
                    "id": 10,
                    "number": "201234567890",
                    "cli": "Facebook",
                    "message_text": "Your code is 123456",
                    "message_at": "2026-07-30T01:30:00+00:00",
                },
                {
                    "id": 11,
                    "number": "201234567891",
                    "cli": "WhatsApp",
                    "message_text": "Your code is 654321",
                    "message_at": "2026-07-30T01:31:00+00:00",
                },
            ]
        else:
            items = [
                {
                    "id": 10,
                    "number": "201234567890",
                    "cli": "Facebook",
                    "message_text": "Your code is 123456",
                    "message_at": "2026-07-30T01:30:00+00:00",
                },
                {
                    "id": 12,
                    "number": "201234567892",
                    "cli": "Telegram",
                    "message_text": "Your code is 999888",
                    "message_at": "2026-07-30T01:32:00+00:00",
                },
            ]
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "items": items,
                    "pagination": {
                        "page": 1,
                        "page_size": 100,
                        "total_items": len(items),
                        "total_pages": 1,
                    },
                },
            },
        )

    provider = _provider(handler)
    first = await provider.poll_otps(None)
    assert [otp.external_id for otp in first.otps] == ["10", "11"]
    assert first.otps[0].phone_number == "201234567890"
    assert first.otps[0].sender == "Facebook"
    assert first.otps[0].sms_text == "Your code is 123456"
    assert first.otps[0].otp_code == "123456"
    assert first.otps[0].received_at.isoformat().startswith("2026-07-30")
    assert first.next_cursor.endswith("|11")
    assert "date_from" in calls[0]

    second_poll["value"] = True
    second = await provider.poll_otps(first.next_cursor)
    assert [otp.external_id for otp in second.otps] == ["12"]
    assert second.next_cursor.endswith("|12")
    from datetime import datetime

    second_from = datetime.fromisoformat(
        calls[1]["date_from"][0].replace("Z", "+00:00")
    )
    assert second_from < datetime.fromisoformat("2026-07-30T01:31:00+00:00")

    await provider.close()
    assert provider._client.is_closed is True
