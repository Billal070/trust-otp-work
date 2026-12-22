"""HadiSMS web-panel provider (pure HTTP + automatic math captcha)."""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import re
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
from app.utils import normalize_msisdn, now_utc

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "http://smshadi.net"
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_TAG_RE = re.compile(r"<[^>]+>")
_MATH_RE = re.compile(r"(\d+)\s*([+\-*x/])\s*(\d+)")
_SESSKEY_RE = re.compile(
    r"sesskey[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9_-]+)"
)

_LOCKS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_SESSIONS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def normalize_hadisms_base(base_url: str | None) -> str:
    raw = (base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    if "/agent" in raw:
        raw = raw.split("/agent", 1)[0]
    for suffix in ("/login", "/signin"):
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)]
    return raw.rstrip("/") or DEFAULT_BASE_URL


def _strip_html(value: Any) -> str:
    text = html.unescape(str(value or ""))
    return html.unescape(_TAG_RE.sub("", text)).strip()


def parse_hadisms_credentials(api_key: str) -> tuple[str, str]:
    raw = (api_key or "").strip()
    username = password = ""
    if raw.startswith("{"):
        try:
            payload = json.loads(raw)
            if isinstance(payload, dict):
                username = str(payload.get("username") or "").strip()
                password = str(payload.get("password") or "")
        except json.JSONDecodeError:
            pass
    elif ":" in raw and "\n" not in raw:
        username, password = raw.split(":", 1)
        username, password = username.strip(), password.strip()
    elif "\n" in raw:
        first, _, rest = raw.partition("\n")
        username, password = first.strip(), rest.strip()
    if not username or not password:
        raise ValueError(
            "Invalid HadiSMS credentials format; expected username:password"
        )
    return username, password


def solve_math_captcha(page_html: str) -> str:
    match = _MATH_RE.search(_strip_html(page_html))
    if match is None:
        raise ValueError("Captcha math question not found")
    left, operator, right = int(match.group(1)), match.group(2), int(match.group(3))
    if operator == "+":
        answer = left + right
    elif operator == "-":
        answer = left - right
    elif operator in {"*", "x"}:
        answer = left * right
    else:
        if right == 0:
            raise ValueError("Invalid captcha division")
        answer = left // right
    return str(answer)


def _loop_state():
    loop = asyncio.get_running_loop()
    locks = _LOCKS.setdefault(loop, {})
    sessions = _SESSIONS.setdefault(loop, {})
    return locks, sessions


def reset_hadisms_state() -> None:
    loop = asyncio.get_running_loop()
    _LOCKS.pop(loop, None)
    _SESSIONS.pop(loop, None)


@register_provider("hadisms")
class HadiSmsProvider(BasePanelProvider):
    display_name = "HadiSMS"
    default_base_url = DEFAULT_BASE_URL
    panel_category = "auto_captcha"

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._base_url = normalize_hadisms_base(self.base_url)
        self._username, self._password = parse_hadisms_credentials(self._api_key)
        self._agent_hash = hashlib.sha256(
            f"{self._base_url}|{self._username}|{self._password}".encode()
        ).hexdigest()
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            follow_redirects=True,
            headers={"User-Agent": _BROWSER_UA},
            transport=self.extra_config.get("transport"),
            timeout=httpx.Timeout(20.0, connect=10.0),
        )

    # ── login/session ────────────────────────────────────────────────────
    @staticmethod
    def _login_form_present(page: str) -> bool:
        lowered = (page or "").lower()
        return 'name="capt"' in lowered or 'action="signin"' in lowered

    async def _login_once(self) -> None:
        login_page = await self._client.get("/login")
        captcha = solve_math_captcha(login_page.text)
        response = await self._client.post(
            "/signin",
            data={
                "username": self._username,
                "password": self._password,
                "capt": captcha,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        final_url = str(response.url)
        if ("/login" in final_url or "/signin" in final_url) or self._login_form_present(
            response.text
        ):
            raise RuntimeError("HadiSMS login failed (invalid credentials or captcha)")
        reports = await self._client.get("/agent/SMSCDRReports")
        match = _SESSKEY_RE.search(reports.text)
        if match is None:
            raise RuntimeError("HadiSMS sesskey not found after login")
        locks, sessions = _loop_state()
        sessions[self._agent_hash] = {
            "cookies": dict(self._client.cookies),
            "sesskey": match.group(1),
            "logged_in_at": time.monotonic(),
        }

    async def _ensure_session(self, *, force: bool = False) -> str:
        locks, sessions = _loop_state()
        lock = locks.setdefault(self._agent_hash, asyncio.Lock())
        async with lock:
            cached = None if force else sessions.get(self._agent_hash)
            if cached is not None:
                self._client.cookies.update(cached["cookies"])
                return cached["sesskey"]
            last_error: Exception | None = None
            for _ in range(2):  # one captcha retry
                try:
                    await self._login_once()
                    return sessions[self._agent_hash]["sesskey"]
                except Exception as exc:  # noqa: BLE001 - sanitized retry
                    last_error = exc
                    self._client.cookies.clear()
            raise RuntimeError(
                f"HadiSMS authentication failed: {type(last_error).__name__}"
            )

    async def _datatable(
        self, path: str, params: dict[str, Any], *, referer: str
    ) -> dict[str, Any]:
        await self._ensure_session()
        headers = {
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": f"{self._base_url}{referer}",
        }

        async def request() -> dict[str, Any]:
            response = await self._client.get(path, params=params, headers=headers)
            try:
                payload = response.json()
            except ValueError:
                payload = None
            if (
                not isinstance(payload, dict)
                or "/login" in str(response.url)
                or self._login_form_present(response.text)
            ):
                raise RuntimeError("HadiSMS session expired")
            return payload

        try:
            return await request()
        except RuntimeError:
            await self._ensure_session(force=True)
            return await request()

    # ── provider interface ───────────────────────────────────────────────
    async def test_connection(self) -> ConnectionTestResult:
        started = time.monotonic()
        try:
            payload = await self._datatable(
                "/agent/res/data_smsnumbers.php",
                {
                    "iDisplayStart": 0,
                    "iDisplayLength": 1,
                    "sEcho": 1,
                    "iColumns": 8,
                },
                referer="/agent/MySMSNumbers",
            )
            latency = int((time.monotonic() - started) * 1000)
            if not isinstance(payload.get("aaData"), list):
                return ConnectionTestResult(
                    ok=False, message="Invalid numbers response", latency_ms=latency
                )
            total = int(
                payload.get("iTotalDisplayRecords")
                or payload.get("iTotalRecords")
                or 0
            )
            return ConnectionTestResult(
                ok=True,
                message=f"Connected ({total} numbers)",
                latency_ms=latency,
            )
        except Exception as exc:  # noqa: BLE001 - sanitized
            latency = int((time.monotonic() - started) * 1000)
            return ConnectionTestResult(
                ok=False, message=f"HadiSMS error: {str(exc)[:120]}", latency_ms=latency
            )

    @staticmethod
    def _numbers_params(offset: int, page_size: int = 100) -> dict[str, Any]:
        params: dict[str, Any] = {
            "frange": "",
            "fclient": "",
            "sEcho": offset // page_size + 1,
            "iColumns": 8,
            "sColumns": ",,,,,,,",
            "iDisplayStart": offset,
            "iDisplayLength": page_size,
            "iSortCol_0": 0,
            "sSortDir_0": "asc",
            "iSortingCols": 1,
        }
        for index in range(8):
            params[f"mDataProp_{index}"] = index
            params[f"bSearchable_{index}"] = "true"
            params[f"bSortable_{index}"] = "true"
        return params

    async def fetch_numbers(self) -> list[ProviderNumber]:
        result: list[ProviderNumber] = []
        offset = 0
        page_size = 100
        for _ in range(200):
            payload = await self._datatable(
                "/agent/res/data_smsnumbers.php",
                self._numbers_params(offset, page_size),
                referer="/agent/MySMSNumbers",
            )
            rows = payload.get("aaData") or []
            total = int(
                payload.get("iTotalDisplayRecords")
                or payload.get("iTotalRecords")
                or 0
            )
            for row in rows:
                if not isinstance(row, list) or len(row) < 4:
                    continue
                phone = normalize_msisdn(_strip_html(row[3]))
                if not phone:
                    continue
                range_name = _strip_html(row[1]) or "HadiSMS"
                result.append(
                    ProviderNumber(
                        phone_number=phone,
                        range_name=range_name,
                    )
                )
            if not rows or offset + len(rows) >= total:
                break
            offset += len(rows)
        return result

    @staticmethod
    def _parse_cursor(cursor: str | None) -> tuple[datetime | None, set[str]]:
        if not cursor or "|" not in cursor:
            return None, set()
        raw_date, _, hashes = cursor.partition("|")
        parsed = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(raw_date, fmt).replace(
                    tzinfo=timezone.utc
                )
                break
            except ValueError:
                continue
        if parsed is None:
            try:
                parsed = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
            except ValueError:
                parsed = None
        return parsed, {item for item in hashes.split(",") if item}

    async def poll_otps(self, cursor: str | None) -> PollResult:
        sesskey = await self._ensure_session()
        now = now_utc()
        params = {
            "fdate1": (now - timedelta(days=1)).strftime(
                "%Y-%m-%d 00:00:00"
            ),
            "fdate2": (now + timedelta(days=1)).strftime(
                "%Y-%m-%d 23:59:59"
            ),
            "frange": "",
            "fclient": "",
            "fnum": "",
            "fcli": "",
            "fgdate": "",
            "fgmonth": "",
            "fgrange": "",
            "fgclient": "",
            "fgnumber": "",
            "fgcli": "",
            "fg": 0,
            "sesskey": sesskey,
            "sEcho": 1,
            "iColumns": 9,
            "sColumns": ",,,,,,,,",
            "iDisplayStart": 0,
            "iDisplayLength": 100,
            "iSortCol_0": 0,
            "sSortDir_0": "desc",
            "iSortingCols": 1,
        }
        payload = await self._datatable(
            "/agent/res/data_smscdr.php",
            params,
            referer="/agent/SMSCDRReports",
        )
        total = int(payload.get("iTotalDisplayRecords") or payload.get("iTotalRecords") or 0)
        if total == 0:
            return PollResult(
                otps=[],
                next_cursor=(
                    cursor
                    if cursor
                    else f"{now.strftime('%Y-%m-%d %H:%M:%S')}|"
                ),
            )

        last_date, seen_hashes = self._parse_cursor(cursor)
        parsed_rows = []
        drop_reasons: dict[tuple[int, str], int] = {}
        for row in payload.get("aaData") or []:
            row_len = len(row) if isinstance(row, list) else 0
            if not isinstance(row, list) or len(row) < 6:
                key = (row_len, "short_row")
                drop_reasons[key] = drop_reasons.get(key, 0) + 1
                continue
            date_str = _strip_html(row[0])
            if date_str.startswith("0,0,") or "Total SMS" in date_str:
                continue
            phone = normalize_msisdn(_strip_html(row[2]))
            cli = _strip_html(row[3])
            sms_text = _strip_html(row[5])
            if not phone:
                key = (row_len, "invalid_phone")
                drop_reasons[key] = drop_reasons.get(key, 0) + 1
                continue
            if not sms_text or sms_text == "0":
                key = (row_len, "empty_sms")
                drop_reasons[key] = drop_reasons.get(key, 0) + 1
                continue
            external_id = hashlib.sha256(
                f"{date_str}|{phone}|{cli}|{sms_text}".encode()
            ).hexdigest()[:16]
            parsed_at = None
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                try:
                    parsed_at = datetime.strptime(date_str, fmt).replace(
                        tzinfo=timezone.utc
                    )
                    break
                except ValueError:
                    continue
            parsed_rows.append(
                (parsed_at, date_str, external_id, phone, cli, sms_text)
            )

        for (row_len, reason), count in list(drop_reasons.items())[:3]:
            logger.warning(
                "HadiSMS CDR row dropped row_len=%s reason=%s count=%s",
                row_len,
                reason,
                count,
            )

        if cursor is None:
            # First poll: never flood old CDR history.
            latest = max(
                (row[1] for row in parsed_rows), default=now.strftime("%Y-%m-%d %H:%M:%S")
            )
            recent = [row[2] for row in parsed_rows[:10]]
            return PollResult(
                otps=[], next_cursor=f"{latest}|{','.join(recent)}"
            )

        eligible = []
        for parsed_at, date_str, external_id, phone, cli, sms_text in parsed_rows:
            if external_id in seen_hashes:
                continue
            if (
                last_date is not None
                and parsed_at is not None
                and parsed_at < last_date
            ):
                continue
            eligible.append(
                (parsed_at or datetime.min.replace(tzinfo=timezone.utc),
                 date_str, external_id, phone, cli, sms_text)
            )
        eligible.sort(key=lambda item: (item[0], item[2]))
        otps = [
            ProviderOTP(
                phone_number=phone,
                sms_text=sms_text,
                otp_code=extract_otp(sms_text),
                sender=cli,
                received_at=parsed_at,
                external_id=external_id,
            )
            for parsed_at, _, external_id, phone, cli, sms_text in eligible
        ]
        latest_date = max(
            (row[1] for row in parsed_rows),
            default=(cursor.partition("|")[0] if cursor else now.strftime("%Y-%m-%d %H:%M:%S")),
        )
        recent_hashes = [row[2] for row in parsed_rows[:10]]
        next_cursor = f"{latest_date}|{','.join(recent_hashes)}"[:255]
        return PollResult(otps=otps, next_cursor=next_cursor)

    async def close(self) -> None:
        await self._client.aclose()
