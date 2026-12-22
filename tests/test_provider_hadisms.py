"""HadiSMS provider adapter with mocked HTTP transport."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest

from app.admin_bot.handlers import panels as panels_handler
from app.admin_bot.keyboards.inline import bangladesh_panels_keyboard
from app.db.models import Panel
from app.providers.hadisms import (
    HadiSmsProvider,
    normalize_hadisms_base,
    parse_hadisms_credentials,
    solve_math_captcha,
)
from app.providers.registry import list_registered_providers
from app.security.crypto import encrypt_secret

CREDS = "alice:secret-pass"


def _provider(handler):
    return HadiSmsProvider(
        panel_id=1,
        name="HadiSMS",
        base_url="http://smshadi.net/login",
        api_key=CREDS,
        extra_config={"transport": httpx.MockTransport(handler)},
    )


def _login_page() -> str:
    return (
        '<form action="signin"><input name="username">'
        '<input name="password"><input name="capt">'
        "What is 8 + 1 = ? :</form>"
    )


def _numbers_payload(offset: int) -> dict:
    rows = [
        [
            "<input type=checkbox>",
            "Afghanistan 1807 MIX",
            "client",
            "93786750488",
            "<b>0.01</b>",
            "action",
            "",
            "limits",
        ],
        [
            "<input type=checkbox>",
            "Egypt-Orange",
            "client",
            "201234567890",
            "<b>0.02</b>",
            "action",
            "",
            "limits",
        ],
        [
            "<input type=checkbox>",
            "Egypt-Orange",
            "client",
            "201234567891",
            "<b>0.02</b>",
            "action",
            "",
            "limits",
        ],
    ]
    window = rows[offset : offset + 2]
    return {
        "sEcho": 1,
        "iTotalRecords": "3",
        "iTotalDisplayRecords": "3",
        "aaData": window,
    }


def _cdr_payload(include_new: bool) -> dict:
    old = [
        "2026-12-23 10:00:00",
        "Egypt",
        "201234567890",
        "Facebook",
        "client",
        "Your code is 123456",
        "USD",
        "0.01",
        "0.02",
    ]
    new = [
        "2026-12-23 10:05:00",
        "Egypt",
        "201234567899",
        "WhatsApp",
        "client",
        "Your code is 999888",
        "USD",
        "0.01",
        "0.02",
    ]
    rows = [old, new] if include_new else [old]
    return {
        "iTotalRecords": str(len(rows)),
        "iTotalDisplayRecords": str(len(rows)),
        "aaData": rows,
    }


def test_registration_ui_discovery_and_normalization() -> None:
    assert ("hadisms", "HadiSMS", "http://smshadi.net") in list_registered_providers()
    assert normalize_hadisms_base("http://smshadi.net/login") == "http://smshadi.net"
    assert normalize_hadisms_base("https://smshadi.net/agent/SMSCDRReports/") == "https://smshadi.net"
    labels = [
        button.text
        for row in bangladesh_panels_keyboard(
            [
                ("lamix", "Lamix", "", None),
                ("unixsms", "UnixSMS", "", None),
                ("pscall", "PS Call", "", None),
                ("hadisms", "HadiSMS", "http://smshadi.net", None),
            ]
        ).inline_keyboard
        for button in row
    ]
    assert "HadiSMS Control" in labels


def test_credentials_formats_and_math_captcha() -> None:
    assert parse_hadisms_credentials("alice:secret") == ("alice", "secret")
    assert parse_hadisms_credentials("alice\nsecret") == ("alice", "secret")
    assert parse_hadisms_credentials('{"username":"alice","password":"secret"}') == (
        "alice",
        "secret",
    )
    with pytest.raises(ValueError):
        parse_hadisms_credentials("missing-separator")
    assert solve_math_captcha("What is 8 + 1 = ? :") == "9"
    assert solve_math_captcha("What is 9 - 4 = ? :") == "5"
    assert solve_math_captcha("What is 6 * 7 = ? :") == "42"


@pytest.mark.asyncio
async def test_login_captcha_sesskey_and_session_reuse() -> None:
    state = {"login": 0, "signin": 0, "logged_in": False, "data": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/login":
            state["login"] += 1
            return httpx.Response(
                200,
                text=_login_page(),
                headers={"set-cookie": "PHPSESSID=session-1; Path=/"},
            )
        if path == "/signin":
            state["signin"] += 1
            form = parse_qs(request.content.decode())
            assert form["username"] == ["alice"]
            assert form["password"] == ["secret-pass"]
            assert form["capt"][0].isdigit()
            state["logged_in"] = True
            return httpx.Response(
                302, headers={"location": "/agent/MySMSNumbers"}
            )
        if path == "/agent/MySMSNumbers":
            return httpx.Response(200, text="dashboard")
        if path == "/agent/SMSCDRReports":
            return httpx.Response(200, text='var sesskey="sess-123";')
        if path == "/agent/res/data_smsnumbers.php":
            state["data"] += 1
            if not state["logged_in"]:
                return httpx.Response(
                    302, headers={"location": "/login"}
                )
            offset = int(parse_qs(request.url.query.decode())["iDisplayStart"][0])
            return httpx.Response(200, json=_numbers_payload(offset))
        return httpx.Response(404)

    provider = _provider(handler)
    first = await provider.test_connection()
    assert first.ok is True
    assert first.latency_ms is not None
    assert state["login"] == 1
    numbers = await provider.fetch_numbers()
    assert [item.phone_number for item in numbers] == [
        "93786750488",
        "201234567890",
        "201234567891",
    ]
    assert numbers[0].range_name == "Afghanistan 1807 MIX"
    # Cached session: no second captcha/login.
    assert state["login"] == 1
    await provider.close()


@pytest.mark.asyncio
async def test_session_expiry_triggers_one_relogin() -> None:
    state = {"login": 0, "signin": 0, "expired": True}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/login":
            state["login"] += 1
            return httpx.Response(200, text=_login_page())
        if path == "/signin":
            state["signin"] += 1
            return httpx.Response(
                302, headers={"location": "/agent/MySMSNumbers"}
            )
        if path == "/agent/MySMSNumbers":
            return httpx.Response(200, text="dashboard")
        if path == "/agent/SMSCDRReports":
            return httpx.Response(200, text="sesskey=abc_123")
        if path == "/agent/res/data_smsnumbers.php":
            if state["expired"]:
                state["expired"] = False
                return httpx.Response(302, headers={"location": "/login"})
            return httpx.Response(200, json=_numbers_payload(0))
        return httpx.Response(404)

    provider = _provider(handler)
    result = await provider.test_connection()
    assert result.ok is True
    assert state["signin"] == 2  # initial login + one forced re-login
    await provider.close()


@pytest.mark.asyncio
async def test_wrong_password_is_sanitized() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/login":
            return httpx.Response(200, text=_login_page())
        if request.url.path == "/signin":
            return httpx.Response(200, text=_login_page())
        return httpx.Response(404)

    provider = _provider(handler)
    result = await provider.test_connection()
    assert result.ok is False
    assert "secret-pass" not in result.message
    assert "alice" not in result.message
    await provider.close()


@pytest.mark.asyncio
async def test_poll_otps_empty_first_poll_and_incremental_dedup() -> None:
    state = {"cdr_calls": 0, "logged_in": True}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/login":
            return httpx.Response(200, text=_login_page())
        if path == "/signin":
            return httpx.Response(
                302, headers={"location": "/agent/MySMSNumbers"}
            )
        if path == "/agent/MySMSNumbers":
            return httpx.Response(200, text="dashboard")
        if path == "/agent/SMSCDRReports":
            return httpx.Response(200, text='sesskey="poll-key";')
        if path == "/agent/res/data_smscdr.php":
            state["cdr_calls"] += 1
            return httpx.Response(200, json=_cdr_payload(state["cdr_calls"] >= 2))
        return httpx.Response(404)

    provider = _provider(handler)

    # Empty live payload with the dummy footer row.
    def empty_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/login":
            return httpx.Response(200, text=_login_page())
        if path == "/signin":
            return httpx.Response(
                302, headers={"location": "/agent/MySMSNumbers"}
            )
        if path == "/agent/MySMSNumbers":
            return httpx.Response(200, text="dashboard")
        if path == "/agent/SMSCDRReports":
            return httpx.Response(200, text='sesskey="k";')
        return httpx.Response(
            200,
            json={
                "iTotalRecords": "0",
                "iTotalDisplayRecords": "0",
                "aaData": [
                    ["0,0,0,0,0,0,0,0,0,0,0,0,0", 0, 0, 0, 0, 0, 0, 0, 0]
                ],
            },
        )

    empty_provider = _provider(empty_handler)
    empty = await empty_provider.poll_otps(None)
    assert empty.otps == []
    assert len(empty.next_cursor or "") <= 255
    await empty_provider.close()

    first = await provider.poll_otps(None)
    assert first.otps == []  # zero historical flood on first poll
    assert first.next_cursor and len(first.next_cursor) <= 255

    second = await provider.poll_otps(first.next_cursor)
    assert [otp.phone_number for otp in second.otps] == ["201234567899"]
    assert second.otps[0].otp_code == "999888"
    assert second.otps[0].sender == "WhatsApp"
    assert len(second.next_cursor or "") <= 255
    await provider.close()


@pytest.mark.asyncio
async def test_admin_masks_hadisms_credentials() -> None:
    panel = Panel(
        id=1,
        name="HadiSMS",
        provider_type="hadisms",
        base_url="http://smshadi.net",
        api_key_encrypted=encrypt_secret("alice:super-secret"),
        is_active=True,
    )
    masked = panels_handler._masked_key(panel, "hadisms")
    assert masked == "User: ali*** | Pass: ****"
    assert "super-secret" not in masked
