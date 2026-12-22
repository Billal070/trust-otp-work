"""UnixSMS provider adapter with mocked HTTP transport."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import select

from app.db.models import Number, Panel
from app.providers import unixsms as unixsms_module
from app.services import panel_sync as panel_sync_module
from tests.admin_helpers import seed_rows, sqlite_factory
from app.providers.registry import get_provider_for_panel, list_supported_provider_types
from app.providers.unixsms import (
    UnixSmsProvider,
    normalize_api_base,
    reset_throttle_state,
)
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
async def test_fetch_numbers_coerces_integer_number_and_missing_total_pages() -> None:
    pages: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        page = int(query["page"][0])
        pages.append(page)
        items = {
            1: [
                {"id": 1, "number": 201234567890, "range_name": "Egypt"},
                {"id": 2, "number": "201234567891", "range": ""},
            ],
            2: [{"id": 3, "number": 201234567892, "range_name": "Egypt"}],
        }[page]
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "items": items,
                    # total_pages intentionally missing/0
                    "pagination": {"page": page, "page_size": 2},
                },
            },
        )

    provider = _provider(handler)
    numbers = await provider.fetch_numbers()
    assert [item.phone_number for item in numbers] == [
        "201234567890",
        "201234567891",
        "201234567892",
    ]
    assert numbers[1].range_name == "UnixSMS"
    assert pages == [1, 2]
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


@pytest.mark.asyncio
async def test_live_287_assigned_items_are_parsed_and_persisted(monkeypatch) -> None:
    """Regression: 100+100+87 assigned items must never become 0."""

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        page = int(query["page"][0])
        start = (page - 1) * 100
        count = 100 if page < 3 else 87
        items = []
        for index in range(start, start + count):
            item = {
                "id": index,
                "status": "assigned",
                "assignment_id": 7101,
                "range_id": 14,
            }
            # Exercise all supported phone keys and int/str coercion.
            raw = f"2012{index:08d}"
            if index % 3 == 0:
                item["number"] = int(raw)
            elif index % 3 == 1:
                item["phone_number"] = raw
            else:
                item["msisdn"] = raw
            if index % 2 == 0:
                item["range_name"] = "Egypt-Orange"
            items.append(item)
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "items": items,
                    "pagination": {
                        "page": page,
                        "page_size": 100,
                        "total_items": 287,
                        "total_pages": 3,
                    },
                },
            },
        )

    provider = _provider(handler)
    parsed = await provider.fetch_numbers()
    await provider.close()
    assert len(parsed) == 287
    assert all(item.phone_number for item in parsed)
    assert parsed[0].metadata["status"] == "assigned"

    class FakeProvider:
        async def fetch_numbers(self):
            return parsed

        async def close(self):
            self.closed = True

    fake = FakeProvider()
    monkeypatch.setattr(
        panel_sync_module, "get_provider_for_panel", lambda panel: fake
    )
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            Panel(
                id=1,
                name="Unix",
                provider_type="unixsms",
                base_url="https://agent-api.unixsms.com",
                api_key_encrypted=encrypt_secret("dummy-key"),
                is_active=True,
            ),
        )
        async with factory() as session:
            panel = await session.get(Panel, 1)
            result = await panel_sync_module.sync_panel_numbers(panel, session)
            assert result.error is None
            assert result.fetched == 287
            assert result.added == 287
            stored = (
                await session.scalars(select(Number))
            ).all()
            assert len(stored) == 287
            assert all(row.panel_id == 1 for row in stored)
    assert fake.closed is True


def _paced(handler, *, key=API_KEY):
    return UnixSmsProvider(
        panel_id=1,
        name="Unix",
        base_url="https://agent-api.unixsms.com",
        api_key=key,
        extra_config={
            "transport": httpx.MockTransport(handler),
            "min_request_interval_sec": 2.2,
        },
    )


@pytest.mark.asyncio
async def test_multi_page_fetch_is_paced(monkeypatch) -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    reset_throttle_state()
    monkeypatch.setattr(unixsms_module, "_sleep", fake_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        page = int(query["page"][0])
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "items": [{"id": page, "number": f"20123456789{page}"}],
                    "pagination": {"page": page, "total_pages": 3},
                },
            },
        )

    provider = _paced(handler)
    numbers = await provider.fetch_numbers()
    assert len(numbers) == 3
    assert any(seconds > 2.0 for seconds in sleeps)
    await provider.close()


@pytest.mark.asyncio
async def test_cross_instance_same_agent_is_throttled(monkeypatch) -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    reset_throttle_state()
    monkeypatch.setattr(unixsms_module, "_sleep", fake_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/ranges"):
            return httpx.Response(200, json={"success": True})
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {"items": [], "pagination": {"total_pages": 1}},
            },
        )

    first = _paced(handler)
    second = _paced(handler)
    await first.test_connection()
    await second.fetch_numbers()
    assert any(seconds > 2.0 for seconds in sleeps)
    await first.close()
    await second.close()


@pytest.mark.asyncio
async def test_different_agents_are_independent(monkeypatch) -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    reset_throttle_state()
    monkeypatch.setattr(unixsms_module, "_sleep", fake_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True})

    first = _paced(handler, key="agent-a")
    second = _paced(handler, key="agent-b")
    await first.test_connection()
    await second.test_connection()
    assert sleeps == []
    await first.close()
    await second.close()


@pytest.mark.asyncio
async def test_rate_limit_retry_then_success(monkeypatch) -> None:
    sleeps: list[float] = []
    calls = {"count": 0}

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    reset_throttle_state()
    monkeypatch.setattr(unixsms_module, "_sleep", fake_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "0.5"},
                json={
                    "success": False,
                    "error": {
                        "code": "RATE_LIMIT_EXCEEDED",
                        "message": "Wait at least two seconds",
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {"items": [], "pagination": {"total_pages": 1}},
            },
        )

    provider = _paced(handler)
    numbers = await provider.fetch_numbers()
    assert numbers == []
    assert 0.5 in sleeps
    await provider.close()


@pytest.mark.asyncio
async def test_rate_limit_retry_exhaustion_is_sanitized(monkeypatch) -> None:
    async def fake_sleep(seconds):
        return None

    reset_throttle_state()
    monkeypatch.setattr(unixsms_module, "_sleep", fake_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={
                "success": False,
                "error": {
                    "code": "RATE_LIMIT_EXCEEDED",
                    "message": "Wait at least two seconds",
                },
            },
        )

    provider = _paced(handler)
    with pytest.raises(RuntimeError) as excinfo:
        await provider.fetch_numbers()
    text = str(excinfo.value)
    assert "RATE_LIMIT_EXCEEDED" in text
    assert API_KEY not in text
    await provider.close()


def test_throttle_locks_are_event_loop_safe() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True})

    async def one_run():
        provider = _paced(handler)
        result = await provider.test_connection()
        assert result.ok is True
        await provider.close()

    asyncio.run(one_run())
    asyncio.run(one_run())
