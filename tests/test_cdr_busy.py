"""UnixSMS CDR_BUSY transient throttle must not spam panel alerts."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.providers.base import PollResult
from app.providers.unixsms import UnixSmsBusyError
from app.services import multi_panel


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _panel() -> SimpleNamespace:
    return SimpleNamespace(
        id=1,
        name="Unix",
        provider_type="unixsms",
        poll_cursor="cursor",
        consecutive_failures=0,
        last_error=None,
        last_alerted_at=None,
        last_success_at=None,
    )


class _BusyProvider:
    async def poll_otps(self, cursor):
        raise UnixSmsBusyError(
            "CDR_BUSY: CDR requests are busy; retry shortly."
        )


class _SuccessProvider:
    async def poll_otps(self, cursor):
        return PollResult(otps=[], next_cursor="next")


class _RealErrorProvider:
    async def poll_otps(self, cursor):
        raise RuntimeError("invalid token")


class _AlertBot:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append(text)


async def _noop(panel, otp):
    return None


@pytest.mark.asyncio
async def test_three_cdr_busy_hits_backoff_without_alert(monkeypatch) -> None:
    clock = Clock()
    monkeypatch.setattr(multi_panel, "_clock", clock)
    multi_panel.reset_busy_state()
    panel = _panel()
    bot = _AlertBot()
    provider = _BusyProvider()

    for _ in range(3):
        await multi_panel.poll_panels_isolated(
            [panel],
            {1: provider},
            _noop,
            session=object(),
            alert_bot=bot,
            admin_ids=[111],
        )
        clock.now += 20

    assert bot.sent == []
    assert panel.consecutive_failures == 0
    assert panel.last_error is None


@pytest.mark.asyncio
async def test_persistent_cdr_busy_escalates_alert_then_recovers(
    monkeypatch,
) -> None:
    clock = Clock()
    monkeypatch.setattr(multi_panel, "_clock", clock)
    multi_panel.reset_busy_state()
    panel = _panel()
    bot = _AlertBot()
    busy = _BusyProvider()

    for _ in range(multi_panel.BUSY_ALERT_STREAK):
        await multi_panel.poll_panels_isolated(
            [panel],
            {1: busy},
            _noop,
            session=object(),
            alert_bot=bot,
            admin_ids=[111],
        )
        clock.now += 70

    assert len(bot.sent) == 1
    assert "Panel Alert" in bot.sent[0]
    assert "CDR busy persisted" in bot.sent[0]
    assert panel.consecutive_failures >= 3

    await multi_panel.poll_panels_isolated(
        [panel],
        {1: _SuccessProvider()},
        _noop,
        session=object(),
        alert_bot=bot,
        admin_ids=[111],
    )
    assert len(bot.sent) == 2
    assert "Panel Recovered" in bot.sent[1]
    assert panel.consecutive_failures == 0
    assert panel.last_error is None


@pytest.mark.asyncio
async def test_real_errors_still_alert_at_three_failures(monkeypatch) -> None:
    clock = Clock()
    monkeypatch.setattr(multi_panel, "_clock", clock)
    multi_panel.reset_busy_state()
    panel = _panel()
    bot = _AlertBot()
    provider = _RealErrorProvider()

    for _ in range(3):
        await multi_panel.poll_panels_isolated(
            [panel],
            {1: provider},
            _noop,
            session=object(),
            alert_bot=bot,
            admin_ids=[111],
        )

    assert len(bot.sent) == 1
    assert "Panel Alert" in bot.sent[0]
    assert panel.consecutive_failures == 3
