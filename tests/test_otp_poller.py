"""OTP poller tests with stubbed Lamix, Telegram and persistence layers."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage

from app.config import Settings
from app.db.models import OTPStatus
from app.db.repositories.otp_repo import OTPProcessResult
from app.services import otp_poller as poller_module
from app.services.lamix_client import LamixError, LamixRateLimitError
from app.services.otp_poller import OTPPoller

CREDIT_LINE = "💰 আপনার অ্যাকাউন্টে 2.00 BDT অ্যাড করা হয়েছে!"


class FakeClient:
    def __init__(self, records=None, error: Exception | None = None):
        self.records = records or []
        self.error = error
        self.calls: list[dict] = []

    async def get_messages(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return list(self.records)


class FakeBot:
    def __init__(self, forbidden_chats: set[int] | None = None):
        self.sent: list[dict] = []
        self.forbidden_chats = forbidden_chats or set()

    async def send_message(
        self,
        chat_id: int,
        text: str,
        parse_mode: str | None = None,
        reply_markup=None,
    ):
        if chat_id in self.forbidden_chats:
            raise TelegramForbiddenError(
                method=SendMessage(chat_id=chat_id, text=text),
                message="Forbidden: bot was blocked by the user",
            )
        self.sent.append(
            {
                "chat_id": chat_id,
                "text": text,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
            }
        )
        return None


class FakeSession:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


class FakeSessionFactory:
    def __init__(self) -> None:
        self.created = 0

    def __call__(self) -> FakeSession:
        self.created += 1
        return FakeSession()


def _record(
    *,
    status: str = "cleared",
    number: str = "447700900123",
    cli: str = "WhatsApp",
    content: str = "Your code is 481920",
    time: str = "2026-08-27T09:14:03.117Z",
    range_name: str = "UK Mobile 4477",
) -> dict:
    return {
        "time": time,
        "cli": cli,
        "number": number,
        "content": content,
        "range": range_name,
        "payout": "0.0125",
        "status": status,
    }


class PollerHarness:
    def __init__(
        self,
        *,
        settings,
        records=None,
        next_result: OTPProcessResult | None = None,
        forbidden_chats: set[int] | None = None,
    ):
        self.settings = settings
        self.result = next_result
        self.client = FakeClient(records)
        self.bot = FakeBot(forbidden_chats)
        self.factory = FakeSessionFactory()
        self.poller = OTPPoller(
            client=self.client,
            bot=self.bot,
            session_factory=self.factory,
            app_settings=Settings(
                _env_file=None,
                user_bot_token="123456789:AAHtest-token-value",
                database_url="postgresql://postgres:postgres@localhost:5432/test",
                lamix_api_token="test-lamix-token",
                otp_poll_interval_seconds=4.0,
                otp_poll_initial_lookback_seconds=60,
                otp_poll_overlap_seconds=15,
            ),
            interval_seconds=4.0,
            initial_lookback_seconds=60,
            overlap_seconds=15,
        )
        self.processed: list[dict] = []
        self.flag_updates: list[dict] = []
        self.loaded_settings = 0

    async def install(self, monkeypatch) -> None:
        harness = self

        async def fake_load_settings(session, app_settings):
            harness.loaded_settings += 1
            return harness.settings

        async def fake_process_otp(session, **kwargs):
            harness.processed.append(kwargs)
            assert harness.result is not None
            return harness.result

        async def fake_update_flags(session, log_id, **kwargs):
            harness.flag_updates.append({"log_id": log_id, **kwargs})

        monkeypatch.setattr(poller_module, "load_settings", fake_load_settings)
        monkeypatch.setattr(poller_module.otp_repo, "process_otp", fake_process_otp)
        monkeypatch.setattr(
            poller_module.otp_repo, "update_forward_flags", fake_update_flags
        )


@pytest.fixture
def wire_settings(bot_settings):
    """Standard BotSettings used by the poller tests."""
    return bot_settings


# ─────────────────────────────────────────────────────────────────────────────
# Window handling / ordering
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_poll_once_uses_lookback_then_overlapping_window(
    wire_settings, monkeypatch
) -> None:
    harness = PollerHarness(
        settings=wire_settings,
        records=[_record(status="inactive")],
    )
    await harness.install(monkeypatch)
    start = datetime(2026, 8, 27, 12, 0, 0, tzinfo=timezone.utc)

    assert await harness.poller.poll_once(now=start) == 0
    first = harness.client.calls[0]
    assert first["to_time"] == start
    assert first["from_time"] == start - timedelta(seconds=60)
    assert first["limit"] == 1000
    assert harness.poller.last_window_end == start

    second_now = start + timedelta(seconds=4)
    await harness.poller.poll_once(now=second_now)
    second = harness.client.calls[1]
    assert second["to_time"] == second_now
    assert second["from_time"] == start - timedelta(seconds=15)


@pytest.mark.asyncio
async def test_poll_once_processes_records_oldest_first(wire_settings, monkeypatch) -> None:
    records = [
        _record(time="2026-08-27T09:14:05.000Z", content="Your code is 222222"),
        _record(time="2026-08-27T09:14:01.000Z", content="Your code is 111111"),
        _record(time="2026-08-27T09:14:03.000Z", content="Your code is 333333"),
    ]
    harness = PollerHarness(
        settings=wire_settings,
        records=records,
        next_result=OTPProcessResult(
            log_id=1, is_new=True, credited_now=False, user_id=None, reward_bdt=Decimal("0")
        ),
    )
    await harness.install(monkeypatch)

    assert await harness.poller.poll_once(now=datetime(2026, 8, 27, 9, 15, tzinfo=timezone.utc)) == 3
    assert [p["content"] for p in harness.processed] == [
        "Your code is 111111",
        "Your code is 333333",
        "Your code is 222222",
    ]
    assert [p["otp_code"] for p in harness.processed] == ["111111", "333333", "222222"]
    assert all(p["reward_bdt"] == Decimal("2.0000") for p in harness.processed)
    assert all(p["credit_on_pending"] is True for p in harness.processed)


@pytest.mark.asyncio
async def test_poll_once_does_not_advance_window_when_processing_fails(
    wire_settings, monkeypatch
) -> None:
    harness = PollerHarness(settings=wire_settings, records=[_record()])
    await harness.install(monkeypatch)

    async def boom(session, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(poller_module.otp_repo, "process_otp", boom)
    start = datetime(2026, 8, 27, 12, 0, 0, tzinfo=timezone.utc)

    with pytest.raises(RuntimeError):
        await harness.poller.poll_once(now=start)
    assert harness.poller.last_window_end is None

    # Simulate the database recovering, then retry.
    await harness.install(monkeypatch)
    harness.result = OTPProcessResult(
        log_id=1, is_new=True, credited_now=False, user_id=None, reward_bdt=Decimal("0")
    )
    await harness.poller.poll_once(now=start + timedelta(seconds=4))
    assert harness.client.calls[1]["from_time"] == start + timedelta(seconds=4) - timedelta(seconds=60)


# ─────────────────────────────────────────────────────────────────────────────
# Non-earning statuses and malformed records
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [
        "inactive",
        "cli_blocked",
        "cli_limit",
        "range_limit",
        "number_daily",
        "number_weekly",
        "some_future_status",
        "",
    ],
)
async def test_non_earning_statuses_are_ignored(wire_settings, monkeypatch, status) -> None:
    harness = PollerHarness(
        settings=wire_settings,
        records=[_record(status=status)],
        next_result=OTPProcessResult(
            log_id=1, is_new=True, credited_now=False, user_id=None, reward_bdt=Decimal("0")
        ),
    )
    await harness.install(monkeypatch)

    assert await harness.poller.poll_once(now=datetime(2026, 8, 27, 9, 15, tzinfo=timezone.utc)) == 0
    assert harness.processed == []
    assert harness.bot.sent == []
    assert harness.flag_updates == []


def test_non_earning_constant_matches_reference() -> None:
    assert OTPStatus.NON_EARNING == frozenset(
        {
            "inactive",
            "cli_blocked",
            "cli_limit",
            "range_limit",
            "number_daily",
            "number_weekly",
        }
    )


@pytest.mark.asyncio
async def test_records_without_number_or_with_bad_time_are_skipped(
    wire_settings, monkeypatch
) -> None:
    records = [
        _record(number=""),
        _record(time="not-a-timestamp"),
        _record(time=""),
    ]
    harness = PollerHarness(
        settings=wire_settings,
        records=records,
        next_result=OTPProcessResult(
            log_id=1, is_new=True, credited_now=False, user_id=None, reward_bdt=Decimal("0")
        ),
    )
    await harness.install(monkeypatch)
    assert await harness.poller.poll_once(now=datetime(2026, 8, 27, 9, 15, tzinfo=timezone.utc)) == 0
    assert harness.processed == []


# ─────────────────────────────────────────────────────────────────────────────
# Forwarding + crediting
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_new_credited_otp_forwards_to_group_and_user_with_exact_credit_line(
    wire_settings, monkeypatch
) -> None:
    harness = PollerHarness(
        settings=wire_settings,
        records=[_record()],
        next_result=OTPProcessResult(
            log_id=42,
            is_new=True,
            credited_now=True,
            user_id=555,
            reward_bdt=Decimal("2.0000"),
        ),
    )
    await harness.install(monkeypatch)

    new_count = await harness.poller.poll_once(
        now=datetime(2026, 8, 27, 9, 15, tzinfo=timezone.utc)
    )
    assert new_count == 1

    assert len(harness.bot.sent) == 2
    group_msg, user_msg = harness.bot.sent
    assert group_msg["chat_id"] == -1001234567890
    assert group_msg["parse_mode"] == "HTML"
    assert "<b>GB</b>" in group_msg["text"]
    assert "<b>+44770</b>" in group_msg["text"]
    assert "5424972470023104089" in group_msg["text"]
    assert "<b>123</b>" in group_msg["text"]
    assert group_msg["text"].count("<blockquote>") == 2
    assert "Your code is 481920" in group_msg["text"]
    assert group_msg["reply_markup"] is not None

    assert user_msg["chat_id"] == 555
    assert user_msg["parse_mode"] == "HTML"
    assert (
        "🇬🇧UK Mobile 4477-"
        '<tg-emoji emoji-id="5334998226636390258">🔹</tg-emoji>WhatsApp'
        in user_msg["text"]
    )
    assert (
        "+<code>447700900123</code>-<code>481920</code>"
        in user_msg["text"]
    )
    assert "💰 <b>Earned: +2.00৳</b> 💵" in user_msg["text"]
    copy_button = user_msg["reply_markup"].inline_keyboard[0][0]
    assert copy_button.text == "481920"
    assert copy_button.copy_text.text == "481920"
    assert copy_button.style == "success"

    assert harness.flag_updates == [
        {"log_id": 42, "forwarded_to_group": True, "forwarded_to_user": True}
    ]


@pytest.mark.asyncio
async def test_empty_range_uses_holder_range_for_custom_rate_and_cards(
    wire_settings, monkeypatch
) -> None:
    settings = replace(
        wire_settings,
        range_otp_rates={"Italy v1": Decimal("2.25")},
    )
    harness = PollerHarness(
        settings=settings,
        records=[_record(range_name="")],
        next_result=OTPProcessResult(
            log_id=55,
            is_new=True,
            credited_now=True,
            user_id=555,
            reward_bdt=Decimal("2.25"),
        ),
    )
    await harness.install(monkeypatch)

    async def fake_holder_range(session, msisdn, panel_id=None):
        return "Italy v1"

    monkeypatch.setattr(
        poller_module.otp_repo,
        "resolve_holder_range_name",
        fake_holder_range,
    )
    await harness.poller.poll_once(
        now=datetime(2026, 8, 27, 9, 15, tzinfo=timezone.utc)
    )
    assert harness.processed[0]["range_name"] == "Italy v1"
    assert harness.processed[0]["reward_bdt"] == Decimal("2.25")

    group_msg, user_msg = harness.bot.sent
    assert "Unknown Range" not in group_msg["text"]
    assert "Italy v1" in user_msg["text"]
    assert "Unknown Range" not in user_msg["text"]


@pytest.mark.asyncio
async def test_pending_otp_credited_when_credit_on_pending_true(
    wire_settings, monkeypatch
) -> None:
    settings = replace(wire_settings, credit_on_pending=True)
    harness = PollerHarness(
        settings=settings,
        records=[_record(status="pending")],
        next_result=OTPProcessResult(
            log_id=7,
            is_new=True,
            credited_now=True,
            user_id=555,
            reward_bdt=Decimal("2.0000"),
        ),
    )
    await harness.install(monkeypatch)
    await harness.poller.poll_once(now=datetime(2026, 8, 27, 9, 15, tzinfo=timezone.utc))

    assert harness.processed[0]["credit_on_pending"] is True
    assert harness.processed[0]["api_status"] == "pending"
    user_msg = harness.bot.sent[1]
    assert "481920" in user_msg["text"]
    assert "Earned: +2.00৳" in user_msg["text"]


@pytest.mark.asyncio
async def test_pending_otp_not_credited_when_credit_on_pending_false(
    wire_settings, monkeypatch
) -> None:
    settings = replace(wire_settings, credit_on_pending=False)
    harness = PollerHarness(
        settings=settings,
        records=[_record(status="pending")],
        next_result=OTPProcessResult(
            log_id=8,
            is_new=True,
            credited_now=False,
            user_id=555,
            reward_bdt=Decimal("0"),
        ),
    )
    await harness.install(monkeypatch)
    await harness.poller.poll_once(now=datetime(2026, 8, 27, 9, 15, tzinfo=timezone.utc))

    assert harness.processed[0]["credit_on_pending"] is False
    user_msg = harness.bot.sent[1]
    assert "Earned: 0.00৳" in user_msg["text"]
    assert "অ্যাড করা" not in user_msg["text"]
    assert len(harness.bot.sent) == 2


@pytest.mark.asyncio
async def test_cleared_transition_credits_and_notifies_user_only(
    wire_settings, monkeypatch
) -> None:
    harness = PollerHarness(
        settings=wire_settings,
        records=[_record(status="cleared")],
        next_result=OTPProcessResult(
            log_id=9,
            is_new=False,
            credited_now=True,
            user_id=555,
            reward_bdt=Decimal("2.0000"),
        ),
    )
    await harness.install(monkeypatch)

    new_count = await harness.poller.poll_once(
        now=datetime(2026, 8, 27, 9, 15, tzinfo=timezone.utc)
    )
    assert new_count == 0
    assert len(harness.bot.sent) == 1
    msg = harness.bot.sent[0]
    assert msg["chat_id"] == 555
    assert msg["text"].splitlines()[0] == CREDIT_LINE
    assert "<code>481920</code>" in msg["text"]
    assert harness.flag_updates == []


@pytest.mark.asyncio
async def test_duplicate_otp_sends_nothing(wire_settings, monkeypatch) -> None:
    harness = PollerHarness(
        settings=wire_settings,
        records=[_record()],
        next_result=OTPProcessResult(
            log_id=10,
            is_new=False,
            credited_now=False,
            user_id=555,
            reward_bdt=Decimal("0"),
        ),
    )
    await harness.install(monkeypatch)
    assert await harness.poller.poll_once(now=datetime(2026, 8, 27, 9, 15, tzinfo=timezone.utc)) == 0
    assert harness.bot.sent == []
    assert harness.flag_updates == []


@pytest.mark.asyncio
async def test_no_group_configured_and_blocked_user_are_handled(
    wire_settings, monkeypatch
) -> None:
    settings = replace(wire_settings, otp_group_id=None)
    harness = PollerHarness(
        settings=settings,
        records=[_record()],
        next_result=OTPProcessResult(
            log_id=11,
            is_new=True,
            credited_now=True,
            user_id=555,
            reward_bdt=Decimal("2.0000"),
        ),
        forbidden_chats={555},
    )
    await harness.install(monkeypatch)
    assert await harness.poller.poll_once(now=datetime(2026, 8, 27, 9, 15, tzinfo=timezone.utc)) == 1

    assert harness.bot.sent == []
    assert harness.flag_updates == [
        {"log_id": 11, "forwarded_to_group": False, "forwarded_to_user": False}
    ]


@pytest.mark.asyncio
async def test_unlocked_number_otp_goes_to_group_only(wire_settings, monkeypatch) -> None:
    harness = PollerHarness(
        settings=wire_settings,
        records=[_record()],
        next_result=OTPProcessResult(
            log_id=12,
            is_new=True,
            credited_now=False,
            user_id=None,
            reward_bdt=Decimal("0"),
        ),
    )
    await harness.install(monkeypatch)
    await harness.poller.poll_once(now=datetime(2026, 8, 27, 9, 15, tzinfo=timezone.utc))

    assert len(harness.bot.sent) == 1
    assert harness.bot.sent[0]["chat_id"] == -1001234567890
    assert harness.flag_updates == [
        {"log_id": 12, "forwarded_to_group": True, "forwarded_to_user": False}
    ]


@pytest.mark.asyncio
async def test_poll_once_propagates_lamix_error(wire_settings, monkeypatch) -> None:
    harness = PollerHarness(settings=wire_settings)
    harness.client.error = LamixError("api down")
    await harness.install(monkeypatch)
    with pytest.raises(LamixError):
        await harness.poller.poll_once(now=datetime(2026, 8, 27, 9, 15, tzinfo=timezone.utc))
    assert harness.poller.last_window_end is None


@pytest.mark.asyncio
async def test_run_backs_off_on_failure_and_rate_limit(wire_settings, monkeypatch) -> None:
    harness = PollerHarness(settings=wire_settings)
    await harness.install(monkeypatch)
    sleeps: list[float] = []

    async def fake_sleep(delay: float):
        sleeps.append(delay)

    outcomes = iter(
        [
            LamixError("transient"),
            LamixRateLimitError("slow", status_code=429, retry_after=9.0),
            None,
            asyncio.CancelledError(),
        ]
    )

    async def fake_poll_once():
        outcome = next(outcomes)
        if outcome is None:
            return 0
        if isinstance(outcome, BaseException):
            raise outcome
        raise outcome

    monkeypatch.setattr(harness.poller, "poll_once", fake_poll_once)
    monkeypatch.setattr(poller_module.asyncio, "sleep", fake_sleep)

    with pytest.raises(asyncio.CancelledError):
        await harness.poller.run()

    assert len(sleeps) == 3
    # Failure backoff starts at the poll interval (4s) minus elapsed time.
    assert 0.0 <= sleeps[0] <= 4.0
    assert sleeps[1] == 9.0
    assert 0.0 <= sleeps[2] <= 4.0
